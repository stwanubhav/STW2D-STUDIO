"""Live server & hardware metrics: accurate CPU, RAM, multi-GPU (PDH + DXGI + NVIDIA), storage, and runtime health."""
import ctypes
import os
import platform
import re
import shutil
import subprocess
import threading
import time

from . import config

_START_TIME = time.time()
_sample_lock = threading.Lock()
_cpu_times_prev = None
_last_cpu_pct = 0.0
_dxgi_cache = None
_nv_cache = {"at": 0.0, "gpus": []}
_sample_cache = {"at": 0.0, "cpu_pct": 0.0, "gpu_util": {}, "gpu_vram": {}}

_LUID_RE = re.compile(r"(luid_0x[0-9a-f]+_0x[0-9a-f]+)_phys_\d+(?:_eng_(\d+)_engtype_(.+))?", re.I)


def _cpu_name() -> str:
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                val, _ = winreg.QueryValueEx(k, "ProcessorNameString")
                if val:
                    return str(val).strip()
        except OSError:
            pass
    elif os.path.exists("/proc/cpuinfo"):
        try:
            for line in open("/proc/cpuinfo", encoding="utf-8", errors="ignore"):
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or platform.machine() or "CPU"


def _win_cpu_times():
    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

    def to_int(ft):
        return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

    idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
    if ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return to_int(idle), to_int(kernel), to_int(user)
    return None


def _linux_cpu_times():
    try:
        parts = open("/proc/stat", encoding="utf-8").readline().split()[1:]
        vals = [int(x) for x in parts]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total = sum(vals)
        return idle, total
    except OSError:
        return None


def _fallback_cpu_pct() -> float:
    global _cpu_times_prev, _last_cpu_pct
    if os.name == "nt":
        cur = _win_cpu_times()
        if not cur:
            return _last_cpu_pct
        if _cpu_times_prev is None:
            _cpu_times_prev = cur
            time.sleep(0.25)
            cur = _win_cpu_times() or cur
        d_idle = cur[0] - _cpu_times_prev[0]
        d_tot = (cur[1] - _cpu_times_prev[1]) + (cur[2] - _cpu_times_prev[2])
        _cpu_times_prev = cur
    else:
        cur = _linux_cpu_times()
        if not cur:
            return _last_cpu_pct
        if _cpu_times_prev is None:
            _cpu_times_prev = cur
            time.sleep(0.25)
            cur = _linux_cpu_times() or cur
        d_idle = cur[0] - _cpu_times_prev[0]
        d_tot = cur[1] - _cpu_times_prev[1]
        _cpu_times_prev = cur
    if d_tot > 0:
        _last_cpu_pct = round(max(0.0, min(100.0, (1.0 - d_idle / d_tot) * 100.0)), 1)
    return _last_cpu_pct


class _WinPDHSampler:
    """In-process Windows PDH reader matching Task Manager's CPU Utility and per-GPU engine load."""

    PDH_FMT_DOUBLE = 0x00000200

    class _VAL(ctypes.Structure):
        _fields_ = [("CStatus", ctypes.c_ulong), ("doubleValue", ctypes.c_double)]

    def __init__(self):
        self._pdh = ctypes.windll.pdh
        self._hq = ctypes.c_void_p()
        self._hc_cpu = ctypes.c_void_p()
        self._hc_gpu_eng = ctypes.c_void_p()
        self._hc_gpu_mem = ctypes.c_void_p()
        self._query_born = 0.0
        self._primed = False
        self._failed = False

    def _close(self):
        if self._hq.value:
            try:
                self._pdh.PdhCloseQuery(self._hq)
            except Exception:  # noqa: BLE001
                pass
        self._hq = ctypes.c_void_p()
        self._hc_cpu = ctypes.c_void_p()
        self._hc_gpu_eng = ctypes.c_void_p()
        self._hc_gpu_mem = ctypes.c_void_p()
        self._primed = False

    def _open(self) -> bool:
        self._close()
        if self._pdh.PdhOpenQueryW(None, 0, ctypes.byref(self._hq)) != 0:
            self._failed = True
            return False
        ok_cpu = self._pdh.PdhAddEnglishCounterW(
            self._hq, r"\Processor Information(_Total)\% Processor Utility", 0, ctypes.byref(self._hc_cpu)
        ) == 0
        if not ok_cpu:
            # Fallback to % Processor Time on older Windows / localized builds
            self._pdh.PdhAddEnglishCounterW(
                self._hq, r"\Processor(_Total)\% Processor Time", 0, ctypes.byref(self._hc_cpu)
            )
        self._pdh.PdhAddEnglishCounterW(
            self._hq, r"\GPU Engine(*)\Utilization Percentage", 0, ctypes.byref(self._hc_gpu_eng)
        )
        self._pdh.PdhAddEnglishCounterW(
            self._hq, r"\GPU Adapter Memory(*)\Dedicated Usage", 0, ctypes.byref(self._hc_gpu_mem)
        )
        self._query_born = time.time()
        if self._pdh.PdhCollectQueryData(self._hq) != 0:
            self._close()
            self._failed = True
            return False
        self._primed = True
        return True

    def _read_scalar(self, hc) -> float | None:
        if not hc.value:
            return None
        v = self._VAL()
        if self._pdh.PdhGetFormattedCounterValue(hc, self.PDH_FMT_DOUBLE, None, ctypes.byref(v)) == 0 and v.CStatus == 0:
            return float(v.doubleValue)
        return None

    def _read_array(self, hc) -> list[tuple[str, float]]:
        if not hc.value:
            return []
        sz = ctypes.c_ulong(0)
        cnt = ctypes.c_ulong(0)

        class ITEM(ctypes.Structure):
            _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", self._VAL)]

        # First call gets required buffer size (returns PDH_MORE_DATA = 0x800007D2)
        self._pdh.PdhGetFormattedCounterArrayW(hc, self.PDH_FMT_DOUBLE, ctypes.byref(sz), ctypes.byref(cnt), None)
        if sz.value <= 0:
            return []
        buf = (ctypes.c_byte * sz.value)()
        if self._pdh.PdhGetFormattedCounterArrayW(hc, self.PDH_FMT_DOUBLE, ctypes.byref(sz), ctypes.byref(cnt), buf) != 0:
            return []
        items = ctypes.cast(buf, ctypes.POINTER(ITEM))
        out = []
        for i in range(cnt.value):
            nm = items[i].szName or ""
            val = items[i].FmtValue
            if nm and val.CStatus == 0:
                out.append((nm, float(val.doubleValue)))
        return out

    def sample(self) -> tuple[float | None, dict[str, float], dict[str, int]]:
        if self._failed:
            return None, {}, {}
        now = time.time()
        # Re-open periodically so GPU Engine(*) wildcard picks up newly launched GPU processes
        if not self._primed or (now - self._query_born > 20.0):
            if not self._open():
                return None, {}, {}
            time.sleep(0.25)
        if self._pdh.PdhCollectQueryData(self._hq) != 0:
            self._close()
            return None, {}, {}

        cpu = self._read_scalar(self._hc_cpu)
        if cpu is not None:
            cpu = round(max(0.0, min(100.0, cpu)), 1)

        # Match Task Manager: sum PIDs per (luid, engine, engtype), then take max engine load per LUID
        eng_totals: dict[tuple[str, str, str], float] = {}
        for nm, val in self._read_array(self._hc_gpu_eng):
            m = _LUID_RE.search(nm)
            if m and m.group(2) is not None:
                key = (m.group(1).lower(), m.group(2), (m.group(3) or "").lower())
                eng_totals[key] = eng_totals.get(key, 0.0) + max(0.0, val)
        gpu_util: dict[str, float] = {}
        for (luid, _eng, _etype), tot in eng_totals.items():
            clamped = round(min(100.0, tot), 1)
            if clamped > gpu_util.get(luid, -1.0):
                gpu_util[luid] = clamped

        gpu_vram: dict[str, int] = {}
        for nm, val in self._read_array(self._hc_gpu_mem):
            m = _LUID_RE.search(nm)
            if m:
                luid = m.group(1).lower()
                gpu_vram[luid] = max(gpu_vram.get(luid, 0), int(max(0.0, val)))

        return cpu, gpu_util, gpu_vram


_pdh_sampler = _WinPDHSampler() if os.name == "nt" else None


def _sample_metrics() -> dict:
    """Return a consistent snapshot of CPU % + Windows GPU PDH counters, refreshed at >= 1.0s intervals."""
    now = time.time()
    if now - _sample_cache["at"] < 1.0 and _sample_cache["at"] > 0:
        return dict(_sample_cache)
    with _sample_lock:
        now = time.time()
        if now - _sample_cache["at"] < 1.0 and _sample_cache["at"] > 0:
            return dict(_sample_cache)
        cpu = None
        gpu_util: dict[str, float] = {}
        gpu_vram: dict[str, int] = {}
        if _pdh_sampler is not None:
            cpu, gpu_util, gpu_vram = _pdh_sampler.sample()
        if cpu is None:
            cpu = _fallback_cpu_pct()
        _sample_cache.update(at=time.time(), cpu_pct=cpu, gpu_util=gpu_util, gpu_vram=gpu_vram)
        return dict(_sample_cache)


def cpu_usage_pct() -> float:
    return float(_sample_metrics()["cpu_pct"])


def ram_info() -> dict:
    if os.name == "nt":
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_uint32),
                ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64),
                ("sullAvailExtendedVirtual", ctypes.c_uint64),
            ]

        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            total = st.ullTotalPhys
            avail = st.ullAvailPhys
            used = max(0, total - avail)
            return {
                "total_gb": round(total / (1024**3), 2),
                "used_gb": round(used / (1024**3), 2),
                "available_gb": round(avail / (1024**3), 2),
                "percent": round((used / total) * 100.0, 1) if total else 0.0,
            }
    elif os.path.exists("/proc/meminfo"):
        try:
            info = {}
            for line in open("/proc/meminfo", encoding="utf-8"):
                k, v = line.split(":", 1)
                info[k.strip()] = int(v.strip().split()[0]) * 1024
            total = info.get("MemTotal", 0)
            avail = info.get("MemAvailable", info.get("MemFree", 0))
            used = max(0, total - avail)
            return {
                "total_gb": round(total / (1024**3), 2),
                "used_gb": round(used / (1024**3), 2),
                "available_gb": round(avail / (1024**3), 2),
                "percent": round((used / total) * 100.0, 1) if total else 0.0,
            }
        except OSError:
            pass
    return {"total_gb": 0.0, "used_gb": 0.0, "available_gb": 0.0, "percent": 0.0}


def _dxgi_adapters() -> list[dict]:
    """Enumerate hardware GPUs and their exact AdapterLuid + DedicatedVideoMemory via DXGI."""
    global _dxgi_cache
    if _dxgi_cache is not None:
        return list(_dxgi_cache)
    if os.name != "nt":
        _dxgi_cache = []
        return []
    out = []
    seen_luids = set()
    try:
        import ctypes.wintypes as wt

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

        class LUID(ctypes.Structure):
            _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]

        class DESC1(ctypes.Structure):
            _fields_ = [
                ("Description", wt.WCHAR * 128),
                ("VendorId", ctypes.c_uint),
                ("DeviceId", ctypes.c_uint),
                ("SubSysId", ctypes.c_uint),
                ("Revision", ctypes.c_uint),
                ("DedicatedVideoMemory", ctypes.c_size_t),
                ("DedicatedSystemMemory", ctypes.c_size_t),
                ("SharedSystemMemory", ctypes.c_size_t),
                ("AdapterLuid", LUID),
                ("Flags", ctypes.c_uint),
            ]

        iid = GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
        fac = ctypes.c_void_p()
        dxgi = ctypes.windll.dxgi
        if dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(fac)) == 0 and fac.value:
            vt = ctypes.cast(ctypes.cast(fac, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
            enum1 = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))(vt[12])
            rel_fac = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])
            idx = 0
            while True:
                ad = ctypes.c_void_p()
                if enum1(fac, idx, ctypes.byref(ad)) != 0 or not ad.value:
                    break
                idx += 1
                avt = ctypes.cast(ctypes.cast(ad, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
                get_desc1 = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(DESC1))(avt[10])
                rel_ad = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(avt[2])
                d = DESC1()
                if get_desc1(ad, ctypes.byref(d)) == 0:
                    name = str(d.Description).strip()
                    luid_str = f"luid_0x{d.AdapterLuid.HighPart & 0xFFFFFFFF:08X}_0x{d.AdapterLuid.LowPart:08X}".lower()
                    # Skip Microsoft Basic Render Driver / software adapters (Flag DXGI_ADAPTER_FLAG_SOFTWARE = 2)
                    if name and not (d.Flags & 2) and "basic render driver" not in name.lower() and luid_str not in seen_luids:
                        seen_luids.add(luid_str)
                        out.append({"luid": luid_str, "name": name, "vram_bytes": int(d.DedicatedVideoMemory)})
                rel_ad(ad)
            rel_fac(fac)
    except Exception:  # noqa: BLE001
        pass

    # Fallback to Windows Registry Display Class if DXGI returned nothing
    if not out:
        try:
            import winreg

            base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root_k:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(root_k, i)
                        i += 1
                    except OSError:
                        break
                    if not sub.isdigit():
                        continue
                    try:
                        with winreg.OpenKey(root_k, sub) as sk:
                            desc, _ = winreg.QueryValueEx(sk, "DriverDesc")
                            try:
                                qmem, _ = winreg.QueryValueEx(sk, "HardwareInformation.qwMemorySize")
                            except OSError:
                                qmem = 0
                            nm = str(desc).strip()
                            if nm and "basic display" not in nm.lower():
                                out.append({"luid": "", "name": nm, "vram_bytes": int(qmem or 0)})
                    except OSError:
                        pass
        except Exception:  # noqa: BLE001
            pass

    _dxgi_cache = out
    return list(out)


def _nvidia_smi_gpus() -> list[dict]:
    now = time.time()
    if now - _nv_cache["at"] < 3.5:
        return list(_nv_cache["gpus"])
    smi = shutil.which("nvidia-smi")
    out = []
    if smi:
        try:
            r = subprocess.run(
                [smi, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3,
            )
            if r.returncode == 0 and r.stdout.strip():
                for line in r.stdout.strip().splitlines():
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) >= 4:
                        mem_used = float(parts[2])
                        mem_tot = float(parts[3])
                        out.append(
                            {
                                "name": parts[0],
                                "utilization_pct": round(float(parts[1]), 1),
                                "vram_used_gb": round(mem_used / 1024.0, 2),
                                "vram_total_gb": round(mem_tot / 1024.0, 2),
                                "vram_pct": round((mem_used / mem_tot) * 100.0, 1) if mem_tot else 0.0,
                                "temp_c": float(parts[4]) if len(parts) > 4 and parts[4].replace(".", "", 1).isdigit() else None,
                                "live_metrics": True,
                            }
                        )
        except Exception:  # noqa: BLE001
            pass
    _nv_cache.update(at=now, gpus=out)
    return list(out)


def gpu_info() -> list[dict]:
    if os.name != "nt":
        return _nvidia_smi_gpus()

    sample = _sample_metrics()
    nv_gpus = _nvidia_smi_gpus()
    pdh_util = sample.get("gpu_util") or {}
    pdh_vram = sample.get("gpu_vram") or {}
    adapters = _dxgi_adapters()
    if not adapters:
        return nv_gpus

    nv_pool = list(nv_gpus)
    out = []
    for ad in adapters:
        luid = ad["luid"]
        nm = ad["name"]
        tot_b = ad["vram_bytes"]
        tot_gb = round(tot_b / (1024**3), 2) if tot_b > 0 else None

        util = pdh_util.get(luid) if luid else None
        used_b = pdh_vram.get(luid) if luid else None
        used_gb = round(used_b / (1024**3), 2) if used_b is not None else None
        vram_pct = round((used_gb / tot_gb) * 100.0, 1) if (used_gb is not None and tot_gb) else None
        temp_c = None

        # Match NVIDIA telemetry if this adapter corresponds to an nvidia-smi GPU
        nm_low = nm.lower()
        nv_match = next((n for n in nv_pool if n["name"].lower() in nm_low or nm_low in n["name"].lower()), None)
        if nv_match:
            nv_pool.remove(nv_match)
            nv_u = nv_match.get("utilization_pct")
            if util is None or (nv_u is not None and nv_u > util):
                util = nv_u
            tot_gb = nv_match.get("vram_total_gb") or tot_gb
            if nv_match.get("vram_used_gb") is not None:
                used_gb = nv_match["vram_used_gb"]
            if tot_gb and used_gb is not None:
                vram_pct = round((used_gb / tot_gb) * 100.0, 1)
            temp_c = nv_match.get("temp_c")

        out.append(
            {
                "name": nm,
                "utilization_pct": util if util is not None else (0.0 if luid else None),
                "vram_used_gb": used_gb,
                "vram_total_gb": tot_gb,
                "vram_pct": vram_pct,
                "temp_c": temp_c,
                "live_metrics": bool(luid or nv_match),
            }
        )

    # Sort discrete GPUs (larger VRAM) after or keep busiest/discrete clear — sort dedicated NVIDIA/larger VRAM first
    out.sort(key=lambda g: (g.get("utilization_pct") or 0.0, g.get("vram_total_gb") or 0.0), reverse=True)
    return out


def _primary_gpu(gpus: list[dict]) -> dict | None:
    if not gpus:
        return None
    live = [g for g in gpus if g.get("utilization_pct") is not None]
    if live:
        return max(live, key=lambda g: (g["utilization_pct"], g.get("vram_total_gb") or 0.0))
    return gpus[0]


def storage_info() -> dict:
    total, used, free = shutil.disk_usage(config.DATA_DIR)
    studio_bytes = 0
    try:
        for f in config.DATA_DIR.rglob("*"):
            if f.is_file():
                studio_bytes += f.stat().st_size
    except OSError:
        pass
    return {
        "path": str(config.DATA_DIR),
        "drive": str(config.DATA_DIR.drive or config.DATA_DIR),
        "total_gb": round(total / (1024**3), 2),
        "used_gb": round(used / (1024**3), 2),
        "free_gb": round(free / (1024**3), 2),
        "percent": round((used / total) * 100.0, 1) if total else 0.0,
        "studio_gb": round(studio_bytes / (1024**3), 3),
    }


def brief() -> dict:
    """Lightweight CPU/RAM/GPU summary for the sidebar card."""
    ram = ram_info()
    gpus = gpu_info()
    g0 = _primary_gpu(gpus)
    return {
        "cpu_pct": cpu_usage_pct(),
        "ram_pct": ram["percent"],
        "ram_used_gb": ram["used_gb"],
        "ram_total_gb": ram["total_gb"],
        "gpu_name": g0["name"] if g0 else "",
        "gpu_pct": g0.get("utilization_pct") if g0 else None,
        "gpu_count": len(gpus),
    }


def snapshot() -> dict:
    from . import ai, tts

    gpus = gpu_info()
    ram = ram_info()
    stor = storage_info()
    return {
        "os": f"{platform.system()} {platform.release()}",
        "hostname": platform.node(),
        "python": platform.python_version(),
        "pid": os.getpid(),
        "uptime_sec": int(time.time() - _START_TIME),
        "ffmpeg": config.has_ffmpeg(),
        "ai_ready": ai.ready(),
        "ai_provider": ai.label(),
        "tts_ready": tts.ready(),
        "tts_voice": tts.settings()["voice"],
        "cpu": {
            "name": _cpu_name(),
            "cores": os.cpu_count() or 1,
            "usage_pct": cpu_usage_pct(),
        },
        "ram": ram,
        "gpus": gpus,
        "storage": stor,
    }
