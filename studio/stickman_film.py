"""Cinematic 2D Stickman Film Renderer powered by the HTML5 Canvas engine + AI Director + Playwright + SciPy Foley."""
import base64
import importlib.util
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from PIL import Image

try:
    from scipy.signal import butter, resample, sosfilt

    HAS_SCIPY = True
except ImportError:  # pragma: no cover - pure NumPy CPU server fallback
    HAS_SCIPY = False

from . import ai, config

SR = 44100
_CPU_BROWSER_ARGS = [
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--use-gl=angle",
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
]
_OGG_CACHE: dict[str, np.ndarray] = {}
_SFX_CACHE: dict[tuple[str, float, float], np.ndarray] = {}


def _lp(x: np.ndarray, freq: float, order: int = 2) -> np.ndarray:
    if not HAS_SCIPY or len(x) < 12:
        return x
    return sosfilt(butter(order, min(freq, SR * 0.45), "low", fs=SR, output="sos"), x)


def _hp(x: np.ndarray, freq: float, order: int = 2) -> np.ndarray:
    if not HAS_SCIPY or len(x) < 12:
        return x
    return sosfilt(butter(order, max(20.0, min(freq, SR * 0.45)), "high", fs=SR, output="sos"), x)


def _bp(x: np.ndarray, lo: float, hi: float, order: int = 2) -> np.ndarray:
    if not HAS_SCIPY or len(x) < 12:
        return x
    lo_c = max(20.0, min(lo, SR * 0.42))
    hi_c = max(lo_c + 40.0, min(hi, SR * 0.46))
    return sosfilt(butter(order, [lo_c, hi_c], "band", fs=SR, output="sos"), x)


def _load_ogg_f32(path: Path, channels: int = 1) -> np.ndarray:
    raw = subprocess.run(
        [config.FFMPEG, "-v", "error", "-i", str(path), "-ar", str(SR), "-ac", str(channels), "-f", "f32le", "-"],
        capture_output=True,
        check=True,
    ).stdout
    if not raw:
        return np.zeros((0, channels) if channels > 1 else 0, dtype=np.float32)
    arr = np.frombuffer(raw, "<f4").copy()
    return arr.reshape(-1, channels) if channels > 1 else arr


def _find_sfx_file(name: str) -> Path | None:
    if not config.SFX_DIR.exists():
        return None
    clean = re.sub(r"\.ogg$", "", str(name).strip(), flags=re.I)
    direct = config.SFX_DIR / f"{clean}.ogg"
    if direct.exists():
        return direct
    prefix = clean.rsplit("-", 1)[0] if "-" in clean else clean
    cands = sorted(config.SFX_DIR.glob(f"{prefix}*.ogg"))
    if cands:
        idx = int(clean[-1]) % len(cands) if clean and clean[-1].isdigit() else 0
        return cands[idx]
    return None


def _sfx_samples(name: str, pitch: float = 1.0, lp_hz: float = 6000.0) -> np.ndarray:
    pitch_r = round(max(0.35, min(2.0, float(pitch))), 2)
    lp_r = round(float(lp_hz), 0)
    ck = (str(name), pitch_r, lp_r)
    if ck in _SFX_CACHE:
        return _SFX_CACHE[ck]
    src = _find_sfx_file(name)
    if not src:
        return np.zeros(0, dtype=np.float32)
    skey = str(src)
    if skey not in _OGG_CACHE:
        arr0 = _load_ogg_f32(src, channels=1)
        peak = float(np.abs(arr0).max()) if len(arr0) else 0.0
        _OGG_CACHE[skey] = (arr0 / peak) if peak > 1e-6 else arr0
    arr = _OGG_CACHE[skey]
    if len(arr) < 16:
        return arr
    if abs(pitch_r - 1.0) > 0.02:
        n_tgt = max(16, int(len(arr) / pitch_r))
        if HAS_SCIPY:
            arr = resample(arr, n_tgt)
        else:
            arr = np.interp(np.linspace(0, len(arr) - 1, n_tgt), np.arange(len(arr)), arr)
    if lp_r < 18000:
        arr = _lp(arr, lp_r)
    out = arr.astype(np.float32)
    _SFX_CACHE[ck] = out
    return out


def _mix_stickman_audio(out_wav: Path, voice_wav: Path, dur: float, events: list, plants: dict,
                        world_mode: str = "cafe", mood: str = "warm", use_music: bool = False):
    """Build Dusk Cinema SFX + ambience + synced footfalls + dark reverb mixed gently under voiceover."""
    n = max(1, int(round(dur * SR)))
    t_arr = np.arange(n, dtype=np.float64) / SR
    rng = np.random.default_rng(17)
    dry_l = np.zeros(n, dtype=np.float64)
    dry_r = np.zeros(n, dtype=np.float64)
    wet = np.zeros(n, dtype=np.float64)
    mus_l = np.zeros(n, dtype=np.float64)
    mus_r = np.zeros(n, dtype=np.float64)

    def put(t0: float, sig: np.ndarray, gain: float = 0.5, pan: float = 0.0, w: float = 0.25):
        if len(sig) == 0:
            return
        i = int(round(t0 * SR))
        if i >= n or i < 0:
            return
        j = min(n, i + len(sig))
        seg = sig[: j - i] * gain
        dry_l[i:j] += seg * math.cos((pan + 1.0) * math.pi / 4.0)
        dry_r[i:j] += seg * math.sin((pan + 1.0) * math.pi / 4.0)
        wet[i:j] += seg * w

    # Ambience bed shaped per Dusk Cinema world
    if world_mode in ("street", "mixed"):
        n1, n2 = rng.standard_normal(n), rng.standard_normal(n)
        dry_l += (_lp(n1, 320) * 0.14 + _hp(_lp(n2, 6000), 900) * 0.08)
        dry_r += (_lp(n2, 320) * 0.14 + _hp(_lp(n1, 6000), 900) * 0.09)
    else:
        n1, n2 = rng.standard_normal(n), rng.standard_normal(n)
        dry_l += _bp(n1, 170, 620) * 0.16 + np.sin(2 * np.pi * 58 * t_arr) * 0.010
        dry_r += _bp(n2, 170, 620) * 0.16 + np.sin(2 * np.pi * 58 * t_arr) * 0.010
        if world_mode == "cafe":
            dry_l += _hp(_lp(n2, 5800), 800) * 0.06
            dry_r += _hp(_lp(n1, 5800), 800) * 0.07

    # Planted footsteps synced directly to FILM walking plant times
    surf = "concrete" if world_mode == "street" else "wood"
    for pid, pt_list in (plants or {}).items():
        if not isinstance(pt_list, list):
            continue
        pan_p = -0.25 if pid in ("hero", "woman") else 0.25
        for idx_f, pt in enumerate(pt_list[:80]):
            t_ft = float(pt) - 0.02
            s_ft = _sfx_samples(f"footstep-{surf}-00{idx_f % 5}", pitch=0.72, lp_hz=2300)
            s_th = _sfx_samples("impactsoft-heavy-002", pitch=0.56, lp_hz=300)
            put(t_ft, s_ft, gain=0.45, pan=pan_p, w=0.35)
            put(t_ft, s_th, gain=0.25, pan=pan_p, w=0.25)

    # Picture-clock sound events emitted by film.js say(...)
    for ev in (events or []):
        if not isinstance(ev, dict):
            continue
        et = float(ev.get("t", 0.0))
        ek = str(ev.get("k", "")).lower()
        epan = float(ev.get("pan", 0.0))
        if ek == "latch":
            put(et, _sfx_samples("metalclick", 0.72, 3200), gain=0.35, pan=epan, w=0.35)
        elif ek == "door":
            put(et, _sfx_samples("dooropen-2", 0.62, 2600), gain=0.48, pan=epan, w=0.4)
            put(et + 0.35, _sfx_samples("creak2", 0.55, 1900), gain=0.32, pan=epan, w=0.45)
        elif ek == "doorstop":
            put(et, _sfx_samples("impactwood-heavy-001", 0.55, 1500), gain=0.38, pan=epan, w=0.5)
            put(et, _sfx_samples("impactsoft-heavy-000", 0.50, 420), gain=0.55, pan=epan * 0.3, w=0.45)
        elif ek == "cupdown":
            put(et, _sfx_samples("impactglass-light-001", 0.64, 2400), gain=0.22, pan=-0.3, w=0.25)
        elif ek in ("cloth", "rustle"):
            put(et, _sfx_samples("cloth1", 0.75, 2400), gain=0.14, pan=epan, w=0.2)
        elif ek in ("impact", "thump"):
            put(et, _sfx_samples("impactsoft-heavy-000", 0.45, 220), gain=0.55, pan=epan, w=0.3)

    # Subtle moody harmonic bed when enabled
    if use_music:
        chords = {
            "warm": [[57, 60, 64], [53, 57, 60], [48, 52, 55], [55, 59, 62]],
            "sad": [[57, 60, 64], [52, 55, 59], [53, 57, 60], [50, 53, 57]],
            "tense": [[45, 48, 52], [44, 48, 51], [45, 48, 52], [46, 49, 53]],
            "hopeful": [[48, 52, 55], [55, 59, 62], [57, 60, 64], [53, 57, 60]],
        }.get(mood, [[57, 60, 64], [53, 57, 60], [48, 52, 55], [55, 59, 62]])
        bar = 60.0 / 72.0 * 4.0
        t_c, ci = 0.0, 0
        while t_c < dur - 0.5:
            i, j = int(t_c * SR), min(n, int((t_c + bar + 0.4) * SR))
            if j > i + 100:
                k = np.arange(j - i, dtype=np.float64) / SR
                env = np.minimum(1.0, k / 0.8) * np.minimum(1.0, (k[-1] - k) / 0.8 + 1e-3)
                chord_s = sum(
                    np.sin(2 * np.pi * (440 * 2 ** ((m - 69) / 12)) * k)
                    + 0.4 * np.sin(2 * np.pi * (440 * 2 ** ((m - 69) / 12)) * 1.003 * k + 1.0)
                    for m in chords[ci % len(chords)]
                )
                chord_s = _lp(chord_s, 1100) * env * 0.016
                mus_l[i:j] += chord_s
                mus_r[i:j] += chord_s
            t_c += bar
            ci += 1

    # Fast 4-tap warm dusk room reflections (zero fftconvolve lag)
    wet_rev = np.zeros(n, dtype=np.float64)
    for d_sec, gain_t in ((0.035, 0.36), (0.085, 0.24), (0.165, 0.15), (0.290, 0.08)):
        sh = int(d_sec * SR)
        if sh < n:
            wet_rev[sh:] += wet[: n - sh] * gain_t
    wet_rev = _lp(wet_rev, 1800) * 0.45

    fi = np.interp(t_arr, [0.0, min(0.45, dur * 0.15), max(0.5, dur - 0.5), dur], [0.0, 1.0, 1.0, 0.0])
    l_bus = np.tanh((dry_l + wet_rev) * fi / 1.15 * 1.9) * 0.55 + mus_l * fi
    r_bus = np.tanh((dry_r + wet_rev) * fi / 1.15 * 1.9) * 0.55 + mus_r * fi

    # Mix voiceover clearly on top
    if voice_wav.exists():
        vo = _load_ogg_f32(voice_wav, channels=1)
        vo_n = min(n, len(vo))
        l_bus = l_bus * 0.30
        r_bus = r_bus * 0.30
        l_bus[:vo_n] += vo[:vo_n] * 0.88
        r_bus[:vo_n] += vo[:vo_n] * 0.88

    stereo = np.clip(np.stack([_lp(l_bus, 14000), _lp(r_bus, 14000)], axis=1), -0.98, 0.98)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes((stereo * 32767).astype("<i2").tobytes())


def _split_timeline(lines: list[str], durations: list[float], fps: int) -> tuple[list[tuple[int, float, float, str]], list[int], float]:
    segs, cuts, cur_t = [], [0], 0.0
    for idx, (ln, dur) in enumerate(zip(lines, durations)):
        t0, t1 = cur_t, cur_t + max(0.8, float(dur))
        segs.append((idx, round(t0, 3), round(t1, 3), ln))
        cuts.append(max(cuts[-1] + 1, int(round(t1 * fps))))
        cur_t = t1
    return segs, cuts, round(cur_t, 3)


THEME_LIBRARY = {
    "cyber_obsidian": {
        "palette_name": "Cyber Obsidian Neon", "lighting": "neon", "atmosphere": "circuit", "motif": "tech_lab",
        "sky_top": "#090D16", "sky_bot": "#0F3460", "wall_top": "#0B1120", "wall_bot": "#172554",
        "floor_top": "#090E1A", "accent": "#22D3EE", "accent2": "#F43F5E", "grade_col": "#22D3EE",
        "hero_cloth": "#38BDF8", "hero_skin": "#F8FAFC", "partner_cloth": "#F43F5E", "partner_skin": "#17141F",
    },
    "ocean_abyss": {
        "palette_name": "Deep Ocean Mystery", "lighting": "oceanic", "atmosphere": "dust", "motif": "ocean",
        "sky_top": "#062033", "sky_bot": "#0E7490", "wall_top": "#082F49", "wall_bot": "#155E75",
        "floor_top": "#051923", "accent": "#38BDF8", "accent2": "#FDE047", "grade_col": "#67E8F9",
        "hero_cloth": "#FB923C", "hero_skin": "#FEF3C7", "partner_cloth": "#2DD4BF", "partner_skin": "#0F172A",
    },
    "emerald_forest": {
        "palette_name": "Sunlit Emerald Forest", "lighting": "emerald", "atmosphere": "dust", "motif": "forest",
        "sky_top": "#064E3B", "sky_bot": "#F59E0B", "wall_top": "#065F46", "wall_bot": "#047857",
        "floor_top": "#052E16", "accent": "#FDE68A", "accent2": "#34D399", "grade_col": "#FDE68A",
        "hero_cloth": "#F59E0B", "hero_skin": "#FEF3C7", "partner_cloth": "#10B981", "partner_skin": "#14261C",
    },
    "golden_retro": {
        "palette_name": "Golden 90s Diner", "lighting": "warm_amber", "atmosphere": "dust", "motif": "study",
        "sky_top": "#451A03", "sky_bot": "#F59E0B", "wall_top": "#78350F", "wall_bot": "#92400E",
        "floor_top": "#2A1205", "accent": "#FDE68A", "accent2": "#FB7185", "grade_col": "#FBBF24",
        "hero_cloth": "#EF4444", "hero_skin": "#FEF3C7", "partner_cloth": "#FBBF24", "partner_skin": "#1C1917",
    },
    "noir_crimson": {
        "palette_name": "Midnight Noir Spotlight", "lighting": "noir", "atmosphere": "rain", "motif": "stage_spotlight",
        "sky_top": "#09090B", "sky_bot": "#7F1D1D", "wall_top": "#18181B", "wall_bot": "#27272A",
        "floor_top": "#09090B", "accent": "#EF4444", "accent2": "#E4E4E7", "grade_col": "#FCA5A5",
        "hero_cloth": "#E4E4E7", "hero_skin": "#F4F4F5", "partner_cloth": "#DC2626", "partner_skin": "#18181B",
    },
    "alpine_dawn": {
        "palette_name": "Alpine Frost Dawn", "lighting": "daylight", "atmosphere": "snow", "motif": "mountains",
        "sky_top": "#1E3A8A", "sky_bot": "#FCA5A5", "wall_top": "#1E40AF", "wall_bot": "#3B82F6",
        "floor_top": "#0F172A", "accent": "#FDE68A", "accent2": "#E0F2FE", "grade_col": "#BAE6FD",
        "hero_cloth": "#F97316", "hero_skin": "#FFFBEB", "partner_cloth": "#38BDF8", "partner_skin": "#1E293B",
    },
    "ember_forge": {
        "palette_name": "Molten Ember Factory", "lighting": "ember", "atmosphere": "embers", "motif": "factory",
        "sky_top": "#2A0A0A", "sky_bot": "#EA580C", "wall_top": "#450A0A", "wall_bot": "#7C2D12",
        "floor_top": "#1A0505", "accent": "#FBBF24", "accent2": "#FB923C", "grade_col": "#FDBA74",
        "hero_cloth": "#F97316", "hero_skin": "#FEF3C7", "partner_cloth": "#FACC15", "partner_skin": "#1C1917",
    },
}


def _clean_hex(val: str, fallback: str) -> str:
    m = re.match(r"^#[0-9a-fA-F]{6}$", str(val or "").strip())
    return m.group(0) if m else fallback


def infer_art_theme(lines: list[str], topic: str = "") -> dict:
    """Pick a story-specific color palette, atmosphere, and background motif from topic + script."""
    txt = (" ".join(lines or []) + " " + (topic or "")).lower()
    if any(k in txt for k in ("ocean", "sea", "water", "deep", "submarine", "shark", "whale", "island", "wave")):
        return dict(THEME_LIBRARY["ocean_abyss"])
    if any(k in txt for k in ("mountain", "peak", "snow", "winter", "cold", "ice", "climb", "everest", "arctic")):
        return dict(THEME_LIBRARY["alpine_dawn"])
    if any(k in txt for k in ("forest", "tree", "jungle", "nature", "plant", "wood", "park", "earth", "leaf")):
        return dict(THEME_LIBRARY["emerald_forest"])
    if any(k in txt for k in ("fire", "forge", "factory", "engine", "steel", "steam", "blast", "heat", "rocket", "spark")):
        return dict(THEME_LIBRARY["ember_forge"])
    if any(k in txt for k in ("secret", "crime", "detective", "fraud", "spy", "steal", "court", "killer", "mystery", "dark")):
        return dict(THEME_LIBRARY["noir_crimson"])
    if any(k in txt for k in ("gpu", "cpu", "chip", "silicon", "cyber", "code", "pixel", "ai", "server", "quantum", "browser", "app")):
        return dict(THEME_LIBRARY["cyber_obsidian"])
    if any(k in txt for k in ("199", "198", "197", "diner", "retro", "coffee", "memory", "childhood", "founder", "school")):
        return dict(THEME_LIBRARY["golden_retro"])
    keys = list(THEME_LIBRARY.keys())
    idx = sum(ord(c) for c in txt[:60]) % len(keys)
    return dict(THEME_LIBRARY[keys[idx]])


def normalize_art_theme(raw: dict | None, lines: list[str], topic: str = "") -> dict:
    base = infer_art_theme(lines, topic)
    if not isinstance(raw, dict):
        return base
    out = dict(base)
    for k in ("sky_top", "sky_bot", "wall_top", "wall_bot", "floor_top", "accent", "accent2", "hero_cloth", "hero_skin", "partner_cloth", "partner_skin"):
        out[k] = _clean_hex(raw.get(k), base[k])
    out["palette_name"] = str(raw.get("palette_name") or base["palette_name"])[:38]
    out["lighting"] = str(raw.get("lighting") or base["lighting"])[:20]
    atmo = str(raw.get("atmosphere") or base["atmosphere"]).lower()
    out["atmosphere"] = atmo if atmo in ("clean", "rain", "embers", "snow", "stars", "dust", "circuit") else base["atmosphere"]
    motif = str(raw.get("motif") or base["motif"]).lower()
    out["motif"] = motif if motif in ("city_neon", "tech_lab", "cafe", "boardroom", "mountains", "forest", "ocean", "study", "stage_spotlight", "factory", "desert", "cosmos", "elevator") else base["motif"]
    out["grade_col"] = out["accent"]
    if raw.get("visual_note"):
        out["visual_note"] = str(raw["visual_note"])[:180]
    return out


_SKIP_WORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "were", "your", "have",
    "has", "had", "was", "are", "but", "not", "just", "even", "only", "when", "what",
    "why", "how", "his", "her", "their", "they", "them", "you", "one", "out", "all",
    "late", "still", "every", "single", "most", "about", "like", "then", "than", "never",
    "first", "next", "instead", "through", "because", "while", "where", "each", "shows",
    "push", "pushes", "stays", "makes", "make", "very", "smooth", "tiny", "around", "down",
}


def _line_keywords(ln: str) -> list[str]:
    clean = re.sub(r"[^A-Za-z0-9$%+\-\s]", " ", ln or "")
    words = [w.strip().upper()[:10] for w in clean.split() if len(w.strip()) >= 3 and w.strip().lower() not in _SKIP_WORDS]
    if len(words) < 3:
        words = (words + [w.strip().upper()[:10] for w in clean.split() if len(w.strip()) >= 2])[:3]
    return (words[:3] or ["STEP", "IDEA", "CORE"])


def _detect_shot_topic(ln: str, topic: str, sb_bg: str, content_mode: str, idx: int, total_shots: int) -> tuple[str, str]:
    """Return (world_set, display_mode) strictly matched to sentence words and topic."""
    l_low = (ln or "").lower()
    t_low = (topic or "").lower()
    both = l_low + " " + t_low

    is_story_place = False
    if any(k in l_low for k in ("elevator", "lift", "close button", "close-door", "ada")):
        return "elevator", "pipeline"
    if any(k in l_low for k in ("space", "orbit", "planet", "satellite", "rocket", "universe", "solar", "moon", "mars", "galaxy")):
        return "cosmos", "orbit"
    if any(k in l_low for k in ("cafe", "diner", "coffee", "napkin", "espresso", "latte", "pancake", "restaurant")):
        is_story_place = True
        w_story = "cafe"
    elif any(k in l_low for k in ("boardroom", "table", "dinner", "apartment", "kitchen", "meeting")):
        is_story_place = True
        w_story = "room"
    elif any(k in l_low for k in ("street", "sidewalk", "walk", "city", "neon", "midnight", "road", "bus", "rain")):
        is_story_place = True
        w_story = "street"

    # Determine topic graphic mode strictly from sentence words first, falling back to topic title
    def pick_mode(s: str) -> str | None:
        if any(k in s for k in ("brain", "neural", "mind", "memory", "smart", "pattern", "think", "signal")):
            return "neural"
        if any(k in s for k in ("stage", "pipeline", "step", "flow", "assembly", "five-stage", "process", "queue", "stream")):
            return "pipeline"
        if any(k in s for k in ("chip", "silicon", "cpu", "core", "vram", "disk", "circuit", "battery", "sensor", "hardware", "cuda")):
            return "chip"
        if any(k in s for k in ("triangle", "vertex", "vertices", "mesh", "polygon", "raster", "tessellat", "3-d", "3d", "shader")):
            return "triangle"
        if any(k in s for k in ("idea", "secret", "aha", "trick", "clever", "invent", "discover", "napkin", "sketch", "light")):
            return "idea"
        if any(k in s for k in ("$", "trillion", "billion", "million", "stock", "profit", "market", "growth", "empire")):
            return "chart"
        if any(k in s for k in ("year", "decade", "hour", "minute", "second", "midnight", "wait", "late", "199", "200", "201", "202")):
            return "clock"
        if any(k in s for k in ("gpu", "render", "pixel")):
            return "triangle"
        return None

    dmode = pick_mode(l_low) or pick_mode(t_low) or "pipeline"

    tech_words = ("gpu", "cpu", "chip", "silicon", "pixel", "triangle", "vertex", "mesh", "tessellat", "shader", "render",
                  "vram", "disk", "data", "code", "software", "screen", "touchscreen", "sensor", "grid", "wire", "electric",
                  "algorithm", "model", "ai", "compute", "frame", "network", "server", "battery", "app", "browser", "3-d", "3d")
    if is_story_place:
        return w_story, dmode
    if any(k in l_low for k in tech_words):
        return "tech", dmode
    if any(k in t_low for k in ("elevator", "lift", "button")):
        return "elevator", "pipeline"
    if any(k in t_low for k in ("space", "planet", "orbit", "cosmos", "star", "universe")):
        return "cosmos", "orbit"
    if any(k in t_low for k in tech_words) or content_mode == "explain":
        if total_shots >= 3 and idx == total_shots - 1 and any(k in l_low for k in ("future", "dream", "world", "spark", "$", "trillion", "billion", "unlock")):
            return "symbolic", dmode
        return "tech", dmode
    if idx >= max(1, total_shots - 1):
        return "symbolic", dmode
    if sb_bg in ("street", "room", "cafe"):
        return sb_bg, dmode
    return "cafe", dmode


def _detect_world_mode(lines: list[str], storyboard: list[dict], topic: str = "") -> str:
    txt = (" ".join(lines) + " " + (topic or "")).lower()
    if any(k in txt for k in ("elevator", "lift", "close button")):
        return "room"
    if any(k in txt for k in ("street", "walk", "city", "rain", "bus", "midnight", "neon", "road")):
        return "street"
    if any(k in txt for k in ("cafe", "diner", "coffee", "espresso", "napkin", "pancake")):
        return "cafe"
    return "room"


def build_story_film_js(lines: list[str], durations: list[float], storyboard: list[dict],
                        content_mode: str = "story", width: int = 720, height: int = 1280,
                        fps: int = 24, topic: str = "", art_theme: dict = None) -> tuple[str, dict]:
    """Generate bespoke multi-set stickman-skill Canvas film.js tailored to AI art theme & story."""
    segs, cuts, total_dur = _split_timeline(lines, durations, fps)
    eff_theme = normalize_art_theme(art_theme, lines, topic)
    custom_motifs = {"mountains", "forest", "ocean", "study", "stage_spotlight", "factory", "desert", "city_neon"}
    theme_motif = str(eff_theme.get("motif") or "")
    world_mode = _detect_world_mode(lines, storyboard, topic=topic)
    is_portrait = width < height
    z_wide = 0.56 if is_portrait else 0.72
    z_med = 0.88 if is_portrait else 1.02
    z_close = 1.38 if is_portrait else 1.85
    t_mid = round(total_dur * 0.42, 2)
    t_payoff = round(segs[-1][1] if len(segs) >= 2 else total_dur * 0.72, 2)
    full_txt = " ".join(lines).lower()

    shot_sets, shot_dmodes, shot_kws = [], [], []
    shot_brow, shot_sad, shot_laugh = [], [], []
    talk_hero, talk_friend = [], []
    n_shots = len(segs)
    has_woman = any(k in full_txt for k in ("she ", " her ", "maya", "sarah", "anna", "elena", "woman", "girl", "daughter", "mom"))
    has_skeptic = any(k in full_txt for k in ("boss", "executive", "ceo", "laugh", "doubt", "rival", "stranger", "skeptic", "banned", "warning"))
    partner_char = "WOMAN" if has_woman else ("STRANGER" if has_skeptic and content_mode == "story" else "FRIEND")
    for idx, t0, t1, ln in segs:
        l_low = ln.lower()
        sb_bg = str(storyboard[idx].get("bg", "")).lower() if idx < len(storyboard) and isinstance(storyboard[idx], dict) else ""
        wset, dmode = _detect_shot_topic(ln, topic, sb_bg, content_mode, idx, n_shots)
        if wset in ("cafe", "room", "street") and theme_motif in custom_motifs and not any(k in l_low for k in ("cafe", "coffee", "diner", "street", "bus")):
            wset = "themed"
        shot_sets.append(wset)
        shot_dmodes.append(dmode)
        shot_kws.append(_line_keywords(ln))
        if any(k in l_low for k in ("laugh", "win", "won", "spark", "dream", "breakthrough", "unlocked", "genius", "trillion", "billion")):
            shot_brow.append(0.55); shot_sad.append(-0.15); shot_laugh.append(1)
        elif any(k in l_low for k in ("doubt", "fail", "crash", "broke", "wrong", "killed", "angry", "warn", "panic", "chaos", "froze")):
            shot_brow.append(-0.45); shot_sad.append(-0.55); shot_laugh.append(0)
        elif any(k in l_low for k in ("wait", "why", "secret", "alone", "rain", "tired", "late", "lost")):
            shot_brow.append(0.25); shot_sad.append(0.65); shot_laugh.append(0)
        else:
            shot_brow.append(0.25 if idx % 2 == 0 else 0.10); shot_sad.append(0.0); shot_laugh.append(0)
        if idx % 2 == 0:
            talk_hero.append((t0 + 0.1, max(t0 + 0.25, t1 - 0.15)))
        else:
            talk_friend.append((t0 + 0.1, max(t0 + 0.25, t1 - 0.15)))

    talk_h_expr = " + ".join(f"talk(t,{a:.2f},{b:.2f})" for a, b in talk_hero) or "0"
    talk_f_expr = " + ".join(f"talk(t,{a:.2f},{b:.2f})" for a, b in talk_friend) or "0"
    b_times = [round(t, 2) for t in np.arange(1.4, total_dur, 2.7)]

    # Dynamic camera tracks tailored to each shot's world and graphic position
    cam_cases = []
    for idx, (idx_s, t0, t1, ln) in enumerate(segs):
        wset = shot_sets[idx]
        l_low = ln.lower()
        if wset == "themed":
            if idx % 2 == 0:
                cam_cases.append(f"{{x:lerp(880,1040,ease(u)),y:515,z:{(0.66 if is_portrait else 0.94):.2f},b:[2,.3,0]}}")
            else:
                cam_cases.append(f"{{x:lerp(1120,920,ease(u)),y:495,z:{(0.74 if is_portrait else 1.02):.2f},b:[3,.4,0]}}")
        elif wset == "tech":
            if idx % 2 == 0:
                cam_cases.append(f"{{x:lerp(900,980,ease(u)),y:515,z:{(0.68 if is_portrait else 0.96):.2f},b:[2,.3,0]}}")
            else:
                cam_cases.append(f"{{x:lerp(1030,930,ease(u)),y:495,z:{(0.76 if is_portrait else 1.04):.2f},b:[3,.4,0]}}")
        elif wset == "elevator":
            if "button" in l_low or "close" in l_low or idx % 2 == 1:
                cam_cases.append(f"{{x:lerp(1320,1410,ease(u)),y:490,z:{(0.95 if is_portrait else 1.25):.2f},b:[3,.5,0]}}")
            else:
                cam_cases.append(f"{{x:lerp(920,1040,ease(u)),y:500,z:{(0.66 if is_portrait else 0.92):.2f},b:[2,.3,0]}}")
        elif wset == "cosmos":
            cam_cases.append(f"{{x:lerp(920,1000,ease(u)),y:480,z:{(0.64 if is_portrait else 0.90):.2f},b:[2,.3,0]}}")
        elif wset == "symbolic":
            cam_cases.append(f"{{x:lerp(980,1140,ease(u)),y:550,z:{(0.66 if is_portrait else 0.92):.2f},b:[2,.3,0]}}")
        elif wset == "street":
            if idx == 0:
                cam_cases.append(f"{{x:lerp(640,920,ease(u)),y:640,z:{(0.60 if is_portrait else 0.78):.2f},b:[3,.5,0]}}")
            else:
                cam_cases.append(f"{{x:lerp(880,1260,ease(u)),y:620,z:{(0.76 if is_portrait else 0.95):.2f},b:[3,.6,0]}}")
        elif wset == "room":
            if any(k in l_low for k in ("laugh", "doubt", "shock", "froze", "whisper", "secret")):
                cam_cases.append(f"{{x:lerp(660,720,ease(u)),y:510,z:{(1.05 if is_portrait else 1.28):.2f},b:[5,1.0,0]}}")
            elif idx % 2 == 1:
                cam_cases.append(f"{{x:lerp(1260,1180,ease(u)),y:510,z:{(1.02 if is_portrait else 1.24):.2f},b:[5,1.0,0]}}")
            else:
                cam_cases.append(f"{{x:960,y:540,z:{(0.56 if is_portrait else 0.94):.2f},b:[2,.4,0]}}")
        else:  # cafe
            if idx == 0:
                cam_cases.append(f"{{x:lerp(500,640,ease(u)),y:545,z:{z_wide:.2f},b:[3,.5,0]}}")
            elif any(k in l_low for k in ("door", "open", "enter", "storm", "stepped", "arrived", "walked", "stranger", "friend", "partner")):
                cam_cases.append(f"{{x:lerp(2220,1780,ease(u)),y:535,z:{(0.84 if is_portrait else 1.05):.2f},b:[4,1.0,0]}}")
            elif any(k in l_low for k in ("laugh", "doubt", "shock", "froze", "bet", "secret", "sip", "coffee")):
                cam_cases.append(f"{{x:450,y:lerp(495,480,u),z:{z_close:.2f},b:[10,6,0]}}")
            else:
                cam_cases.append(f"{{x:lerp(720,1120,ease(u)),y:545,z:{z_wide + 0.08:.2f},b:[3,.5,0]}}")

    door_idx = next((i for i, (_, _, _, s_ln) in enumerate(segs) if shot_sets[i] == "cafe" and any(k in s_ln.lower() for k in ("door", "enter", "stepped", "arrived", "storm", "partner", "friend", "stranger"))), 1 if len(segs) > 1 and shot_sets[1] == "cafe" else 0)
    open0 = round(max(0.4, segs[min(door_idx, len(segs) - 1)][1] - 0.15), 2)
    open1 = round(open0 + 0.75, 2)
    step0 = round(open0 + 0.25, 2)
    arrive = round(min(total_dur - 0.6, step0 + 2.2), 2)
    sip_t = round(max(0.6, total_dur * 0.58), 2)
    safe_topic = re.sub(r"[^A-Za-z0-9\s:,-]", "", topic or lines[0])[:42]

    film_js = f"""// Topic-Driven Multi-World Dusk Cinema Film ({total_dur:.2f}s @ {fps}fps)
const SHOT_SETS = {json.dumps(shot_sets)};
const SHOT_MODES = {json.dumps(shot_dmodes)};
const SHOT_KWS = {json.dumps(shot_kws)};
const SHOT_BROW = {json.dumps(shot_brow)};
const SHOT_SAD = {json.dumps(shot_sad)};
const SHOT_LAUGH = {json.dumps(shot_laugh)};
const PARTNER_BASE = {partner_char};
const FT = Object.assign({{hero_cloth:'#FF6B5E',hero_skin:'#F8E9CC',partner_cloth:'#F6B73C',partner_skin:'#17141F',motif:'cafe'}}, window.FILM_THEME || {{}});
const H_CHAR = Object.assign({{}}, HERO, {{cloth: FT.hero_cloth, hood: FT.hero_cloth, skin: FT.hero_skin, hand: FT.hero_skin}});
const PARTNER = Object.assign({{}}, PARTNER_BASE, {{cloth: FT.partner_cloth, hood: FT.partner_cloth}});
const HERO_ALT = H_CHAR;
const TOPIC_LBL = {json.dumps(safe_topic)};
const SEAT=[440,600],CUP=[596,830],OPEN0={open0:.2f},OPEN1={open1:.2f},STEP={step0:.2f},ARRIVE={arrive:.2f},STOP=[1780,868];
const inW=makeWalk({{pts:[[DOOR.C,642],[DOOR.C-25,735],STOP],t0:STEP,t1:ARRIVE,steps:6,scale:cafeScale}});
const HERO_ST = makeWalk({{pts:[[520,930],[1120,930]],t0:0.3,t1:{max(2.0, total_dur-0.8):.2f},steps:8,s:.68}});
const FR_ST = makeWalk({{pts:[[780,930],[1380,930]],t0:0.4,t1:{max(2.0, total_dur-0.8):.2f},steps:8,s:.68}});
const sip=t=>ease(seg(t,{sip_t:.2f},{sip_t+0.55:.2f}))*(1-ease(seg(t,{sip_t+1.25:.2f},{sip_t+1.75:.2f})));
const cupAt=t=>{{const s=sip(t);return [lerp(CUP[0],SEAT[0]+90,s),lerp(CUP[1],SEAT[1]-26,s)]}};
const SIL_DRIFT=[[silCup,620,410,.68,'#342354',14,.03,.2],[silUmbrella,1440,450,.34,'#2C1D48',-10,-.02,.5]];

function cafeHero(t){{
  const s=sip(t),c=cupAt(t);
  const p={{x:SEAT[0],y:SEAT[1],s:.86,face:1,noLegs:true,breath:t*2.1,look:kf(t,[[0,.5],[OPEN0,.85],[{t_payoff:.2f},.45]]),lookY:kf(t,[[0,.4],[OPEN0,.1]]),brow:kf(t,[[0,.1],[OPEN0,.75],[{t_payoff:.2f},.35]]),mouth:kf(t,[[0,.45],[OPEN0,.15],[{t_payoff:.2f},.65]]),open:{talk_h_expr},tilt:lerp(.03,-.11,s),blink:blinkAt(t,{json.dumps(b_times)}),hands:{{}},tuck:{{r:s>.3}}}};
  p.hands.r=[(c[0]-12-p.x)/p.s,(c[1]-lerp(52,40,s)-p.y)/p.s];
  return p;
}}
function cafeVisitor(t){{
  const w=inW.at(t),p={{x:w.c[0],y:standY(w.c[1],w.s),s:w.s,face:-1,breath:t*2,time:t,brow:kf(t,[[0,.1],[ARRIVE,.4]]),mouth:kf(t,[[0,.1],[ARRIVE,.5]]),open:{talk_f_expr},look:kf(t,[[0,0],[STEP+0.6,-.7]]),lookY:.1,blink:blinkAt(t,{json.dumps([round(x+0.4,2) for x in b_times])})}};
  return walkPose(p,w);
}}
function drawCafe(t,cam){{
  const open=ease(seg(t,OPEN0,OPEN1)),ang=open*2.02+Math.sin(t*3.3)*.018*open,sp=sip(t),cw=cupAt(t);
  let x=layer('out',cam,.6);cafeOutside(x);camT(x,cam,1);cafeRain(x,t);
  x=layer('wall',cam);cafeWall(x);cafeFloor(x);
  const fp=cafeVisitor(t),inside=inW.U(t)>.2;
  const v=layer('vl',cam);actor(v,'visitor',FRIEND,fp,cam,'rgba(255,186,150,1)',-1);
  const a=layer('act',cam);doorLight(a,open,fp);for(const lx of [300,860,1500,1950,2680])pendant(a,lx,t,.1+open*.5);softShadow(a,fp.x,fp.y+(STANDY+28)*fp.s,120*fp.s,14*fp.s);
  const h=layer('hero',cam),hp=actor(h,'hero',HERO,cafeHero(t),cam);
  const f=layer('fg',cam);sideTable(f,340,900,830);saucer(f,CUP[0],CUP[1],.86);drawCup(f,cw[0],cw[1],.86,lerp(0,-.42,sp));cupGrip(f,cw[0]-10+6*sp,cw[1]-lerp(26,28,sp),lerp(0,-.42,sp),HERO,.86);
  contact('hand-cup',h2w(hp,'r'),[cw[0]-12,cw[1]-lerp(52,40,sp)]);
  const d=layer('door',cam);doorLeaf(d,ang,kf(t,[[Math.max(0.1,OPEN0-1.0),0],[Math.max(0.2,OPEN0-0.5),.75],[Math.max(0.3,OPEN0-0.1),.75],[OPEN0+0.05,0]]));
  comp([['out',cam.b[0]]]);if(!inside)blit(ctx,L.vl,0);blit(ctx,L.wall,cam.b[1]);cafeRefl(open,cam);blit(ctx,L.door,cam.b[1]*.7);blit(ctx,L.act,cam.b[1]*.45);if(inside)blit(ctx,L.vl,0);blit(ctx,L.hero,0);blit(ctx,L.fg,cam.b[2]);
}}
function drawStreet(t,cam){{
  const sun=seg(t,0,{total_dur:.2f})*.45;
  let x=layer('sky',cam,.35);streetSky(x,sun);
  x=layer('bld',cam,.65);streetBuildings(x);
  x=layer('gnd',cam);streetGround(x,sun);stopPole(x,1480);
  const bprog=seg(t,{max(0.4,t_mid-1.0):.2f},{min(total_dur,t_mid+2.5):.2f});
  if(bprog>0&&bprog<1)drawBus(x,lerp(-200,2700,easeIO(bprog)),true);
  x=layer('act',cam);
  const hw=HERO_ST.at(t),fw=FR_ST.at(t);
  actor(x,'hero',HERO,walkPose({{x:hw.c[0],y:standY(hw.c[1],hw.s),s:hw.s,face:1,breath:t*2.1,blink:blinkAt(t,{json.dumps(b_times)}),look:.4,brow:.2,mouth:.2,open:{talk_h_expr},hands:{{}}}},hw),cam);
  actor(x,'friend',FRIEND,walkPose({{x:fw.c[0],y:standY(fw.c[1],fw.s),s:fw.s,face:-1,breath:t*2,blink:blinkAt(t,{json.dumps([round(x+0.4,2) for x in b_times])}),look:-.5,brow:-.1,mouth:.2,open:{talk_f_expr},hands:{{}}}},fw),cam,'rgba(255,196,150,1)',-1);
  drawRain(x,t,.75,750);groundHits(x,t,GY-30,GY+140,28);
  comp([['sky',cam.b[0]],['bld',cam.b[1]],['gnd',0],['act',0]]);
}}
function drawTableRoom(t,cam,sh=0){{
  let x=layer('bg',cam,.9);drawRoom(x,{ "true" if "night" in full_txt else "false" },t,t*4);
  let a=layer('act',cam);
  const br=SHOT_BROW[Math.min(sh,SHOT_BROW.length-1)]||.15,sd=SHOT_SAD[Math.min(sh,SHOT_SAD.length-1)]||0,lg=SHOT_LAUGH[Math.min(sh,SHOT_LAUGH.length-1)]||0;
  actor(a,'hero',HERO,{{x:650,y:560,s:1,face:1,noLegs:true,breath:t*2.1,blink:blinkAt(t,{json.dumps(b_times)}),look:kf(t,[[0,.7],[{t_mid:.2f},.9]]),brow:br,sad:sd,laugh:lg,mouth:lg?.6:.15,open:{talk_h_expr},tilt:Math.sin(t*1.2)*.03,hands:{{}}}},cam);
  actor(a,'friend',PARTNER,{{x:1270,y:560,s:1,face:-1,noLegs:true,breath:t*1.9,blink:blinkAt(t,{json.dumps([round(x+0.5,2) for x in b_times])}),look:-.7,brow:br*.7,sad:-sd*.6,laugh:lg,mouth:lg?.5:.1,open:{talk_f_expr},hands:{{}}}},cam,'rgba(255,196,150,1)',-1);
  let f=layer('fg',cam);drawRoomTable(f);
  comp([['bg',cam.b[0]],['act',0],['fg',cam.b[1]]]);
}}
function drawSym(t,cam,sh=0){{
  const g=ease(seg(t,{t_payoff:.2f},{total_dur:.2f}));
  let x=layer('bg',cam,.45);drawVoid(x,g,true);drawSils(x,SIL_DRIFT,t,.52,{t_payoff:.2f});
  const a=layer('act',cam);slab(a,980,790,560,1);
  actor(a,'hero',HERO,{{x:830,y:standY(772,.78),s:.78,face:1,breath:t*2,blink:blinkAt(t,{json.dumps(b_times)}),brow:.5,laugh:g>.35?1:0,open:{talk_h_expr},hands:{{}}}},cam);
  actor(a,'friend',PARTNER,{{x:1130,y:standY(772,.78),s:.78,face:-1,breath:t*2,blink:blinkAt(t,{json.dumps(b_times)}),brow:.45,laugh:g>.35?1:0,open:{talk_f_expr},hands:{{}}}},cam,'rgba(255,196,150,1)',-1);
  comp([['bg',cam.b[0]],['act',0]]);
}}

function drawTech(t,cam,sh,u){{
  const mode=SHOT_MODES[Math.min(sh,SHOT_MODES.length-1)],kws=SHOT_KWS[Math.min(sh,SHOT_KWS.length-1)];
  const br=SHOT_BROW[Math.min(sh,SHOT_BROW.length-1)]||.3,sd=SHOT_SAD[Math.min(sh,SHOT_SAD.length-1)]||0,lg=SHOT_LAUGH[Math.min(sh,SHOT_LAUGH.length-1)]||0;
  let bg=layer('bg',cam,.82);drawTechBackdrop(bg,t,TOPIC_LBL);
  let a=layer('act',cam);
  drawTopicDisplay(a,mode,960,215,620,255,t,kws,u);
  const gWave=Math.sin(t*3.6)*14,hx=600+Math.sin(t*1.2)*10,fx=1320-Math.sin(t*1.2)*10;
  const pointLeft=sh%2===0;
  actor(a,'hero',HERO_ALT,{{x:hx,y:standY(785,.68),s:.68,face:1,breath:t*2.1,blink:blinkAt(t,{json.dumps(b_times)}),look:.4,lookY:-.25,brow:br,sad:sd,laugh:lg,mouth:.35,open:{talk_h_expr},hands:pointLeft?{{r:[175,35+gWave]}}:{{}},tuck:pointLeft?{{r:true}}:{{}},showH:pointLeft?{{r:true}}:{{}}}},cam);
  actor(a,'friend',PARTNER,{{x:fx,y:standY(785,.68),s:.68,face:-1,breath:t*2,blink:blinkAt(t,{json.dumps([round(x+0.5,2) for x in b_times])}),look:-.4,lookY:-.25,brow:br*.7,sad:-sd*.4,laugh:lg,mouth:.35,open:{talk_f_expr},hands:pointLeft?{{}}:{{l:[-175,35-gWave]}},tuck:pointLeft?{{}}:{{l:true}},showH:pointLeft?{{}}:{{l:true}}}},cam,'rgba(255,196,150,1)',-1);
  comp([['bg',cam.b[0]],['act',0]]);
}}
function drawThemed(t,cam,sh,u){{
  const br=SHOT_BROW[Math.min(sh,SHOT_BROW.length-1)]||.25,sd=SHOT_SAD[Math.min(sh,SHOT_SAD.length-1)]||0,lg=SHOT_LAUGH[Math.min(sh,SHOT_LAUGH.length-1)]||0;
  let bg=layer('bg',cam,.82);drawThemedBackdrop(bg,FT,FT.motif,t,TOPIC_LBL);
  let a=layer('act',cam);
  if(sh%2===1){{drawTopicDisplay(a,SHOT_MODES[Math.min(sh,SHOT_MODES.length-1)],960,215,580,245,t,SHOT_KWS[Math.min(sh,SHOT_KWS.length-1)],u);}}
  const stepX=Math.sin(t*1.1)*18,gWave=Math.sin(t*3.2)*12;
  actor(a,'hero',HERO_ALT,{{x:680+stepX,y:standY(785,.72),s:.72,face:1,breath:t*2.1,blink:blinkAt(t,{json.dumps(b_times)}),look:.5,brow:br,sad:sd,laugh:lg,mouth:lg?.6:.2,open:{talk_h_expr},hands:{{r:[155,38+gWave]}},tuck:{{r:true}},showH:{{r:true}}}},cam);
  actor(a,'friend',PARTNER,{{x:1240-stepX,y:standY(785,.72),s:.72,face:-1,breath:t*2,blink:blinkAt(t,{json.dumps([round(x+0.5,2) for x in b_times])}),look:-.5,brow:br*.7,sad:-sd*.4,laugh:lg,mouth:.25,open:{talk_f_expr},hands:{{}}}},cam,'rgba(255,196,150,1)',-1);
  comp([['bg',cam.b[0]],['act',0]]);
}}
function drawElevator(t,cam,sh,u){{
  let bg=layer('bg',cam,.88);drawElevatorWorld(bg,t,u);
  let a=layer('act',cam);
  const reach=Math.sin(t*5.5)*10;
  actor(a,'hero',HERO,{{x:1260,y:standY(775,.72),s:.72,face:1,breath:t*2.2,blink:blinkAt(t,{json.dumps(b_times)}),look:.7,lookY:-.05,brow:-.35,sad:.3,mouth:-.2,open:{talk_h_expr},hands:{{r:[185,55+reach]}},tuck:{{r:true}},showH:{{r:true}}}},cam);
  comp([['bg',cam.b[0]],['act',0]]);
}}
function drawCosmos(t,cam,sh,u){{
  let bg=layer('bg',cam,.55);drawCosmosWorld(bg,t);
  let a=layer('act',cam);
  actor(a,'hero',HERO,{{x:740,y:standY(785,.70),s:.70,face:1,breath:t*2,blink:blinkAt(t,{json.dumps(b_times)}),look:.4,lookY:-.3,brow:.5,mouth:.4,open:{talk_h_expr},hands:{{}}}},cam);
  actor(a,'friend',FRIEND,{{x:1180,y:standY(785,.70),s:.70,face:-1,breath:t*2,blink:blinkAt(t,{json.dumps(b_times)}),look:-.4,lookY:-.3,brow:.45,mouth:.4,open:{talk_f_expr},hands:{{}}}},cam,'rgba(255,196,150,1)',-1);
  comp([['bg',cam.b[0]],['act',0]]);
}}

FILM = {{
  dur:{total_dur:.2f}, cuts:{json.dumps(cuts)}, fadeIn:.45, fadeOut:.6,
  warm(t){{return seg(t,{max(0.2,t_payoff-0.5):.2f},{total_dur:.2f})}},
  cam(s,u,t){{
    const list=[{",".join(cam_cases)}];
    return list[Math.min(s,list.length-1)];
  }},
  draw(t,cam,sh,u){{
    const w=SHOT_SETS[Math.min(sh,SHOT_SETS.length-1)];
    if(w==='themed')drawThemed(t,cam,sh,u);
    else if(w==='tech')drawTech(t,cam,sh,u);
    else if(w==='elevator')drawElevator(t,cam,sh,u);
    else if(w==='cosmos')drawCosmos(t,cam,sh,u);
    else if(w==='symbolic')drawSym(t,cam,sh);
    else if(w==='street')drawStreet(t,cam);
    else if(w==='room')drawTableRoom(t,cam,sh);
    else drawCafe(t,cam);
  }},
  plants(){{
    const out={{}};
    if(SHOT_SETS.includes('cafe'))out.visitor=inW.plants();
    if(SHOT_SETS.includes('street')){{out.hero=HERO_ST.plants();out.friend=FR_ST.plants();}}
    return out;
  }}
}};
if(SHOT_SETS.includes('cafe')){{say({max(0.1,open0-0.12):.2f},'latch');say({open0:.2f},'door');say({open1:.2f},'doorstop');say({sip_t+1.4:.2f},'cupdown');}}
if(SHOT_SETS.includes('street')){{say({max(0.2,t_mid-0.6):.2f},'whoosh');}}
if(SHOT_SETS.includes('room')){{say(0.8,'cloth');say({max(1.2,t_mid):.2f},'cupdown');}}
if(SHOT_SETS.includes('tech')||SHOT_SETS.includes('elevator')){{say(0.35,'latch');say({max(0.8,t_mid):.2f},'cloth');}}
"""

    sound_meta = {
        "world": world_mode,
        "mood": "warm" if any(k in full_txt for k in ("dream", "hope", "billion", "trillion", "success", "spark")) else "sad",
        "music": content_mode == "story" or ("music" in full_txt),
    }
    return film_js, sound_meta


_FILM_PROMPT = """Write a bespoke JavaScript film for the Stickman HTML5 Canvas engine matching this story and voiceover timeline.

STORY TOPIC: {topic}
CONTENT MODE: {contentMode}
STORY ART THEME (AI-chosen palette & world — customize visuals uniquely for THIS story!):
{artThemeJson}
CANVAS SIZE: {width}x{height} @ {fps}fps | TOTAL DURATION: {dur}s
LINE TIMINGS (seconds & spoken text):
{timeline}

ENGINE API ALREADY LOADED:
- Helpers: W={width}, H={height}, FPS={fps}, clamp(x,a,b), lerp(a,b,t), ease(t), easeIO(t), seg(t,a,b), kf(t,[[t0,v0],[t1,v1]...]), blinkAt(t,[times]), talk(t,a,b), standY(floorY,s), makeWalk({{pts:[[x,y],...],t0,t1,steps,scale}}), walkPose(p,w)
- Layers: layer(name,cam,parallax), comp([[name,blur,alpha],...]), blit(ctx,L.name,blur), camT(x,cam,pf)
- Cast: HERO (cream head, coral hoodie), FRIEND (black head + white features, mustard hoodie), WOMAN (teal hoodie + hair), STRANGER (trenchcoat + pale head), GUEST_A, GUEST_B
- Draw actor with rim light: actor(ctx, id, CHAR, poseObj, cam)
  poseObj keys: {{x,y,s,face:1|-1,breath,look,lookY,blink,brow,sad,mouth,open,laugh,tilt,hat:bool,glasses:bool,flut,time,noLegs:bool,hands:{{l,r}},tuck:{{r}}}}
- Props: sideTable, sideChair, saucer, drawCup, cupGrip, drawUmbrella, umbrellaGeo, drawClock, drawRain, rainHits, groundHits, softShadow, contact
- Choose backgrounds, palette & custom Canvas art strictly matching THIS story and ART THEME — NEVER reuse generic purple dusk if the story suits ocean/forest/noir/ember/alpine/cyber/retro!
- Sets available:
  * Custom AI Story Backdrop: drawThemedBackdrop(x, window.FILM_THEME, 'mountains'|'ocean'|'forest'|'study'|'stage_spotlight'|'factory'|'desert'|'city_neon', t, '') OR draw your own bespoke HTML5 Canvas paths/gradients/lighting on layer('bg', cam, .8)!
  * Tech Lab + Holographic Graphic: drawTechBackdrop(x, t, topicLabel, window.FILM_THEME) + drawTopicDisplay(x, 'triangle'|'chip'|'chart'|'pipeline'|'idea'|'neural'|'clock', cx, cy, w, h, t, ['KEY1','KEY2','KEY3'], shotU) (floor at y=785 -> standY(785,.68), panel at cy=215)
  * Elevator Lobby: drawElevatorWorld(x, t, shotU) (floor y=760, glowing CLOSE button at [1490,415])
  * Space Observatory: drawCosmosWorld(x, t)
  * Cafe: cafeOutside(x), cafeRain(x,t), cafeWall(x), cafeFloor(x), pendant(x,lx,t,sw,dim), doorLeaf(x,ang,sil), doorLight(x,open,fig), cafeRefl(open,cam), cafeScale(y), DOOR={{L:2170,R:2470,T:130,B:640,C:2320}} (hero seated at [440,600] noLegs:true)
  * Street: streetSky(x,sun), streetBuildings(x), streetGround(x,sun), stopPole(x,px), drawBus(x,X,beam), GY=930
  * Room: drawRoom(x,night,t,clockT), drawRoomTable(x), drawLift(x,floorNo), drawHall(x) (seated characters at [650,560] and [1270,560] noLegs:true, s:1)
  * Symbolic: drawVoid(x,glow,true), slab(x,cx,y,w,alpha), drawSils(x,list,t,v,t0)
- Audio cues emitted by JS: say(timeSec, 'latch'|'door'|'doorstop'|'cupdown'|'cloth'|'whoosh'|'impact')

STRICT FILM RULES:
1. Must define global `FILM = {{dur:{dur}, cuts:{cuts}, fadeIn:.45, fadeOut:.6, warm(t){{return 0;}}, cam(s,u,t){{return {{x:960,y:540,z:{zWide},b:[3,.5,0]}}}}, draw(t,cam,sh,u){{...}}, plants(){{return {{}}}}}};`
2. cuts length MUST equal {ncuts}, starting with 0 and ending with {endFrame}.
3. Because canvas is {width}x{height}, set wide cam.z around {zWide} and medium/closeup cam.z around {zClose} centered on characters (x ~ 440..1800, y ~ 480..620) so nothing clips!
4. CRITICAL: `comp([['layerName', blur], ...])` CLEARS `ctx` to `#120a1c` and draws ONLY the named `layer(...)` canvases! Every layer created with `layer('X', cam, pf)` MUST appear in `comp([...])` for that shot, in bottom-to-top order, or the screen will render black! Never draw to `ctx` directly!
5. NO canvas text, NO speech bubbles, NO scoreboxes, NO floating cards! Only characters, sets, camera motion, lighting, and acting matching the story lines!
6. Never divide by zero or reference undefined globals.

WORKING SKELETON TO FOLLOW:
```js
const wWalk = makeWalk({{pts:[[500,930],[1200,930]],t0:0.4,t1:{dur},steps:8,s:.68}});
FILM = {{
  dur:{dur}, cuts:{cuts}, fadeIn:.45, fadeOut:.6,
  warm(t){{return seg(t,{dur}*0.7,{dur});}},
  cam(s,u,t){{return {{x:lerp(700,1100,ease(u)),y:560,z:{zWide},b:[3,.5,0]}};}},
  draw(t,cam,sh,u){{
    let bg=layer('bg',cam,.9); drawRoom(bg,false,t,t*4);
    let act=layer('act',cam); actor(act,'hero',HERO,{{x:650,y:560,s:1,face:1,noLegs:true,breath:t*2,open:talk(t,0,{dur}),hands:{{}}}},cam);
    let fg=layer('fg',cam); drawRoomTable(fg);
    comp([['bg',cam.b[0]],['act',0],['fg',cam.b[1]]]);
  }},
  plants(){{return {{hero:wWalk.plants()}};}}
}};
say(0.5,'cloth');
```

Return a single JSON object:
{{
  "world": "cafe|street|room|mixed",
  "mood": "warm|sad|tense|hopeful",
  "music": true,
  "film_js": "complete valid JavaScript defining helpers, FILM, and say(...) calls"
}}"""


def _validate_film_js(work_dir: Path, cuts: list[int], fps: int, width: int, height: int) -> tuple[bool, dict | str]:
    from playwright.sync_api import sync_playwright

    errs = []
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(args=_CPU_BROWSER_ARGS)
            g = b.new_page(viewport={"width": width, "height": height})
            g.on("pageerror", lambda e: errs.append(str(e)))
            g.goto((work_dir / "index.html").as_uri())
            g.wait_for_function("window.READY", timeout=15000)
            info = g.evaluate("({dur:DUR, cuts:CUTF, events:EVENTS, plants:PLANTS})")
            n_shots = max(1, len(cuts) - 1)
            idxs = sorted({min(n_shots - 1, int(k * n_shots / min(n_shots, 6))) for k in range(min(n_shots, 6))})
            idxs.append(n_shots - 1)
            for sh_i in sorted(set(idxs)):
                mid_f = (cuts[sh_i] + cuts[sh_i + 1]) * 0.5
                tt = max(0.55 if sh_i == 0 else 0.05, min(float(info["dur"]) - 0.65, mid_f / float(fps)))
                stats = g.evaluate(
                    """t => {
                        renderAt(t);
                        const y0 = Math.round(H * 0.16), h0 = Math.max(10, Math.round(H * 0.58));
                        const d = ctx.getImageData(0, y0, W, h0).data;
                        let mn = 255, mx = 0, sum = 0, cnt = 0;
                        for (let i = 0; i < d.length; i += 64) {
                            const lum = (d[i] + d[i+1] + d[i+2]) / 3;
                            if (lum < mn) mn = lum;
                            if (lum > mx) mx = lum;
                            sum += lum;
                            cnt++;
                        }
                        return {mn, mx, avg: sum / Math.max(1, cnt), spread: mx - mn};
                    }""",
                    tt,
                )
                if stats["spread"] < 16 or stats["mx"] < 34:
                    b.close()
                    return False, f"Shot {sh_i} rendered blank/black (mx={stats['mx']:.1f}, spread={stats['spread']:.1f}). Always call layer(...) + draw sets + comp([[layer, blur], ...])."
            b.close()
        if errs:
            return False, "; ".join(errs)
        return True, info
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def _generate_film_js_with_ai(work_dir: Path, lines: list[str], durations: list[float],
                              storyboard: list[dict], content_mode: str, topic: str,
                              width: int, height: int, fps: int, art_theme: dict = None) -> tuple[str, dict, bool]:
    segs, cuts, total_dur = _split_timeline(lines, durations, fps)
    eff_theme = normalize_art_theme(art_theme, lines, topic)
    timeline_txt = "\n".join(f"- Shot {i} ({t0:.2f}s - {t1:.2f}s): {ln}" for i, t0, t1, ln in segs)
    prompt = _FILM_PROMPT.format(
        topic=topic or lines[0],
        contentMode=content_mode,
        artThemeJson=json.dumps(eff_theme),
        width=width,
        height=height,
        fps=fps,
        dur=total_dur,
        timeline=timeline_txt,
        cuts=json.dumps(cuts),
        ncuts=len(cuts),
        endFrame=cuts[-1],
        zWide=0.58 if width < height else 0.72,
        zClose=1.35 if width < height else 1.80,
    )
    res = ai.ask_json(prompt, system="You are an expert 2D Stickman film director writing bug-free HTML5 Canvas JS.", purpose="film_js")
    film_js = str(res.get("film_js") or "").strip()
    meta = {"world": str(res.get("world") or "cafe"), "mood": str(res.get("mood") or "warm"), "music": bool(res.get("music", True))}
    if not film_js or "FILM" not in film_js:
        raise ValueError("AI omitted valid film_js")

    (work_dir / "film.js").write_text(film_js, encoding="utf-8")
    ok, verdict = _validate_film_js(work_dir, cuts, fps, width, height)
    if not ok:
        fix_prompt = f"Fix this rendering bug in the stickman film.js cleanly without changing the story.\nERROR: {verdict}\nCODE:\n{film_js[:7000]}\nReturn JSON: {{\"film_js\": \"...\"}}"
        fix = ai.ask_json(fix_prompt, system="Fix HTML5 Canvas JavaScript bug. Ensure every shot composites visible layers with comp([...]). Return valid JSON with 'film_js'.", purpose="film_js_fix")
        film_js2 = str(fix.get("film_js") or "").strip()
        if film_js2 and "FILM" in film_js2:
            (work_dir / "film.js").write_text(film_js2, encoding="utf-8")
            ok2, verdict2 = _validate_film_js(work_dir, cuts, fps, width, height)
            if ok2:
                return film_js2, meta, True
        raise RuntimeError(f"AI film.js failed check: {verdict}")
    return film_js, meta, True


def render_stickman_film(out_dir: Path, slug: str, lines: list[str], durations: list[float],
                         storyboard: list[dict], voice_wav: Path, quality: int = 720, fps: int = 24,
                         cover_line: int = 0, content_mode: str = "story", topic: str = "",
                         use_ai: bool = True, subtitles: bool = True, art_theme: dict = None) -> dict:
    """Render bespoke AI-styled Stickman film via Playwright Canvas + FFmpeg + Foley."""
    from playwright.sync_api import sync_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    W = 1080 if int(quality) >= 1080 else 720
    H = 1920 if W == 1080 else 1280
    fps = max(18, min(30, int(fps or 24)))
    segs, cuts, total_dur = _split_timeline(lines, durations, fps)
    eff_theme = normalize_art_theme(art_theme, lines, topic)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_s:
        tmp = Path(tmp_s)
        eng = tmp / "film_build"
        shutil.copytree(config.STICKMAN_ENGINE_DIR, eng, dirs_exist_ok=True)

        subs_data = [[t0, t1, ln] for _, t0, t1, ln in segs] if subtitles else []
        cfg_js = (
            f"window.OUT_W = {W};\n"
            f"window.OUT_H = {H};\n"
            f"window.OUT_FPS = {fps};\n"
            f"window.FILM_THEME = {json.dumps(eff_theme)};\n"
            f"window.SUBTITLES = {json.dumps(subs_data)};\n"
        )
        (eng / "config.js").write_text(cfg_js, encoding="utf-8")

        ai_used = False
        film_js, sound_meta = "", {"world": "cafe", "mood": "warm", "music": True}
        if use_ai and ai.ready():
            try:
                film_js, sound_meta, ai_used = _generate_film_js_with_ai(eng, lines, durations, storyboard, content_mode, topic, W, H, fps, art_theme=eff_theme)
            except Exception:  # noqa: BLE001
                ai_used = False

        if not ai_used:
            film_js, sound_meta = build_story_film_js(lines, durations, storyboard, content_mode=content_mode, width=W, height=H, fps=fps, topic=topic, art_theme=eff_theme)
            (eng / "film.js").write_text(film_js, encoding="utf-8")

        # Boot Chromium once, capture metadata + render every frame straight to FFmpeg
        total_frames = cuts[-1]
        sample_idxs = sorted({min(total_frames - 1, max(0, (cuts[i] + cuts[i + 1]) // 2)) for i in range(len(lines))})
        cov_idx = sample_idxs[min(cover_line, len(sample_idxs) - 1)]
        mp4_path = out_dir / f"{slug}.mp4"
        silent_mp4 = tmp / "silent.mp4"
        ffmpeg_log = tmp / "ffmpeg.log"

        sheet_thumbs: list[Image.Image] = []
        cover_path = out_dir / f"{slug}-cover.jpg"

        with sync_playwright() as p:
            browser = p.chromium.launch(args=_CPU_BROWSER_ARGS)
            page = browser.new_page(viewport={"width": W, "height": H})
            errs: list[str] = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.goto((eng / "index.html").as_uri())
            page.wait_for_function("window.READY", timeout=20000)
            info = page.evaluate("({dur:DUR, cuts:CUTF, events:EVENTS, plants:PLANTS})")
            if errs:
                browser.close()
                raise RuntimeError("Stickman engine error: " + "; ".join(errs))

            cmd = [
                config.FFMPEG, "-y", "-loglevel", "error",
                "-f", "image2pipe", "-framerate", str(fps), "-c:v", "mjpeg", "-i", "-",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                str(silent_mp4),
            ]
            with ffmpeg_log.open("wb") as log_f:
                ff = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_f)
                frame_js = f"i => {{ renderAt(i / {fps}); return document.getElementById('c').toDataURL('image/jpeg', 0.90); }}"
                for fi in range(total_frames):
                    data_url = page.evaluate(frame_js, fi)
                    raw_jpg = base64.b64decode(data_url.split(",", 1)[1])
                    ff.stdin.write(raw_jpg)
                    if fi in sample_idxs:
                        im = Image.open(io.BytesIO(raw_jpg)).convert("RGB")
                        sheet_thumbs.append(im.resize((270, 480)))
                        if fi == cov_idx or not cover_path.exists():
                            im.save(cover_path, quality=92)
                ff.stdin.close()
                rc = ff.wait()
            browser.close()
        if rc != 0:
            raise RuntimeError(f"FFmpeg video encode failed: {ffmpeg_log.read_text(encoding='utf-8', errors='ignore')[-400:]}")

        # Real CC0 Foley + voiceover audio mix
        mix_wav = tmp / "mix.wav"
        _mix_stickman_audio(
            mix_wav,
            voice_wav,
            dur=float(info.get("dur") or total_dur),
            events=info.get("events") or [],
            plants=info.get("plants") or {},
            world_mode=sound_meta.get("world", "cafe"),
            mood=sound_meta.get("mood", "warm"),
            use_music=bool(sound_meta.get("music", False)),
        )
        subprocess.run(
            [
                config.FFMPEG, "-y", "-loglevel", "error",
                "-i", str(silent_mp4), "-i", str(mix_wav),
                "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart",
                str(mp4_path),
            ],
            check=True,
            capture_output=True,
        )

        # Contact sheet grid (sheet.jpg)
        sheet_path = out_dir / f"{slug}-sheet.jpg"
        if sheet_thumbs:
            cols = min(4, len(sheet_thumbs))
            rows = math.ceil(len(sheet_thumbs) / cols)
            sheet = Image.new("RGB", (cols * 270, rows * 480), (18, 10, 28))
            for idx_t, th in enumerate(sheet_thumbs):
                r, c = divmod(idx_t, cols)
                sheet.paste(th, (c * 270, r * 480))
            sheet.save(sheet_path, quality=90)

    return {
        "video_path": str(mp4_path),
        "sheet_path": str(sheet_path),
        "cover_path": str(cover_path),
        "duration": round(total_dur, 2),
        "scenes": storyboard,
        "engine": "stickman-skill-ai" if ai_used else "stickman-skill",
    }
