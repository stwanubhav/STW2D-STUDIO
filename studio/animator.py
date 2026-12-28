"""Self-contained 2D Animation Video Engine (Pillow + NumPy + Windows SAPI/TTS + FFmpeg).
Renders vertical 9:16 2D motion-graphics explainers with animated vector scenes, kinetic captions,
narration + subtle background beat, contact sheet (sheet.jpg), and cover image (cover.jpg).
"""
import json
import math
import os
import random
import re
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import config

THEMES = {
    "stick-man": {
        "bg": (248, 250, 252),
        "grid": (226, 232, 240),
        "card": (255, 255, 255),
        "card_border": (15, 23, 42),
        "primary": (79, 70, 229),
        "secondary": (239, 68, 68),
        "good": (5, 150, 105),
        "warn": (217, 119, 6),
        "ink": (15, 23, 42),
        "mute": (71, 85, 105),
        "hl": (253, 224, 71),
        "light": True,
    },
    "box-world": {
        "bg": (14, 19, 36),
        "grid": (30, 41, 72),
        "card": (24, 32, 56),
        "card_border": (79, 70, 229),
        "primary": (99, 102, 241),
        "secondary": (56, 189, 248),
        "good": (16, 185, 129),
        "warn": (251, 191, 36),
        "ink": (248, 250, 252),
        "mute": (148, 163, 184),
        "hl": (253, 224, 71),
    },
    "box-world-neon": {
        "bg": (10, 9, 20),
        "grid": (38, 24, 62),
        "card": (22, 18, 40),
        "card_border": (34, 211, 238),
        "primary": (34, 211, 238),
        "secondary": (255, 92, 138),
        "good": (74, 222, 128),
        "warn": (250, 204, 21),
        "ink": (255, 255, 255),
        "mute": (167, 139, 250),
        "hl": (34, 211, 238),
    },
    "box-world-chapters": {
        "bg": (15, 23, 42),
        "grid": (34, 48, 78),
        "card": (30, 41, 59),
        "card_border": (96, 165, 250),
        "primary": (59, 130, 246),
        "secondary": (244, 114, 182),
        "good": (52, 211, 153),
        "warn": (251, 146, 60),
        "ink": (248, 250, 252),
        "mute": (148, 163, 184),
        "hl": (107, 215, 255),
    },
}


def _load_font(name: str, size: int) -> ImageFont.FreeTypeFont:
    p = config.FONTS_DIR / name
    if p.exists():
        try:
            return ImageFont.truetype(str(p), size)
        except OSError:
            pass
    for fallback in ("ArchivoBlack-Regular.ttf", "Poppins-ExtraBold.ttf", "Anton-Regular.ttf"):
        fp = config.FONTS_DIR / fallback
        if fp.exists():
            try:
                return ImageFont.truetype(str(fp), size)
            except OSError:
                pass
    return ImageFont.load_default()


def _safe_txt(text: str) -> str:
    """Normalize Unicode punctuation and strip unsupported glyphs so TTF fonts never render tofu boxes."""
    s = str(text or "")
    for ch, rep in (
        ("\u2010", "-"), ("\u2011", "-"), ("\u2012", "-"), ("\u2013", "-"), ("\u2014", "-"), ("\u2015", "-"),
        ("\u2212", "-"), ("\u2018", "'"), ("\u2019", "'"), ("\u201c", '"'), ("\u201d", '"'),
        ("\u2026", "..."), ("\u00a0", " "), ("\u2022", "*"),
    ):
        s = s.replace(ch, rep)
    return "".join(c if 32 <= ord(c) <= 126 else " " for c in s).strip()


def _clean_spoken(line: str) -> str:
    return _safe_txt(re.sub(r"\[([^|\]]+)\|[^\]]+\]", r"\1", line))


def _clean_shown(line: str) -> str:
    return _safe_txt(re.sub(r"\[[^|\]]+\|([^\]]+)\]", r"\1", line))


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _ease_out_back(t: float) -> float:
    t = max(0.0, min(1.0, t))
    c1, c3 = 1.70158, 2.70158
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate() or 22050)


def _synthesize_lines_tts(lines: list[str], out_dir: Path, voice: str = "auto", use_remote: bool = True) -> list[tuple[Path, float]]:
    """Synthesize spoken WAV per script line: Kokoro-82M Neural TTS -> Windows SAPI fallback -> NumPy fallback."""
    from . import tts

    out_dir.mkdir(parents=True, exist_ok=True)
    spoken_lines = [_clean_spoken(ln) for ln in lines]
    remote_paths: list[Path | None] = [None] * len(spoken_lines)
    if use_remote and tts.ready() and voice != "sapi":
        try:
            remote_paths = tts.synthesize_batch(spoken_lines, out_dir, voice=voice)
        except Exception:  # noqa: BLE001
            remote_paths = [None] * len(spoken_lines)

    missing = [(i, txt) for i, txt in enumerate(spoken_lines) if not (remote_paths[i] and remote_paths[i].exists())]
    if missing and os.name == "nt":
        items = [{"idx": i, "text": txt, "path": str(out_dir / f"line_{i:02d}.wav")} for i, txt in missing]
        manifest = out_dir / "tts_manifest.json"
        manifest.write_text(json.dumps(items), encoding="utf-8")
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = 1; "
            f"$items = Get-Content -Raw -Path '{str(manifest)}' | ConvertFrom-Json; "
            "foreach ($it in $items) { "
            "$s.SetOutputToWaveFile($it.path); "
            "$s.Speak($it.text); "
            "$s.SetOutputToNull(); "
            "}"
        )
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                stdin=subprocess.DEVNULL,
                check=True,
                capture_output=True,
                timeout=90,
            )
        except Exception:  # noqa: BLE001
            pass

    results = []
    for i, txt in enumerate(spoken_lines):
        wav_path = out_dir / f"line_{i:02d}.wav"
        if wav_path.exists() and wav_path.stat().st_size > 200:
            dur = max(1.2, _wav_duration(wav_path))
        else:
            sr = 24000
            words = max(3, len(txt.split()))
            dur = max(1.8, min(7.0, words * 0.34))
            t = np.linspace(0, dur, int(sr * dur), endpoint=False)
            env = np.exp(-t * 4.0) * 0.12
            sig = (np.sin(2 * np.pi * 330 * t) + 0.5 * np.sin(2 * np.pi * 495 * t)) * env
            pcm = np.int16(np.clip(sig, -1.0, 1.0) * 32767)
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm.tobytes())
        results.append((wav_path, dur))
    return results


def _load_sfx(name: str, speed: float = 1.0) -> np.ndarray | None:
    """Decode CC0 OGG foley effect from studio/sfx via FFmpeg with pitch/speed control."""
    sfx_dir = getattr(config, "SFX_DIR", config.ROOT / "studio" / "sfx")
    p = sfx_dir / f"{name}.ogg"
    if not p.exists():
        matches = sorted(sfx_dir.glob(f"{name.rsplit('-', 1)[0]}*.ogg"))
        if not matches:
            return None
        p = matches[0]
    try:
        sr_in = max(8000, int(22050 / max(0.35, min(2.0, float(speed)))))
        raw = subprocess.run(
            [config.FFMPEG, "-v", "error", "-i", str(p), "-af", f"asetrate={sr_in},aresample=22050", "-ac", "1", "-f", "s16le", "-"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=5,
        ).stdout
        if not raw:
            return None
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        mx = float(np.abs(arr).max() or 1.0)
        return arr / max(mx, 1e-4)
    except Exception:  # noqa: BLE001
        return None


def _place_sfx(buf: np.ndarray, sfx: np.ndarray | None, t_sec: float, gain: float = 0.25, sr: int = 22050):
    if sfx is None or len(sfx) == 0:
        return
    i0 = int(max(0.0, t_sec) * sr)
    if i0 >= len(buf):
        return
    n = min(len(sfx), len(buf) - i0)
    buf[i0:i0 + n] += sfx[:n] * float(gain)


def _make_bgm(total_dur: float, out_wav: Path, durations: list[float] = None, scenes: list[dict] = None, style: str = "box-world"):
    """Synthesize ambient music bed + atmospheric dusk ambience + scene-synced CC0 foley SFX."""
    sr = 22050
    n = max(1, int(sr * total_dur))
    t = np.linspace(0, total_dur, n, endpoint=False)
    chords = [(220.0, 277.18, 329.63), (174.61, 220.0, 261.63), (196.0, 246.94, 293.66), (164.81, 196.0, 246.94)]
    sig = np.zeros(n, dtype=np.float32)
    step = 2.0
    for idx in range(int(total_dur / step) + 1):
        i0 = int(idx * step * sr)
        i1 = min(n, int((idx + 1) * step * sr))
        if i1 <= i0:
            continue
        seg_t = t[i0:i1] - idx * step
        env = np.sin(np.pi * np.clip(seg_t / step, 0, 1)) ** 0.6
        freqs = chords[idx % len(chords)]
        pad = sum(np.sin(2 * np.pi * f * seg_t) for f in freqs) / 3.0
        beat = np.exp(-((seg_t % 0.5) * 14.0)) * 0.30
        sig[i0:i1] = (pad * 0.45 + beat * np.sin(2 * np.pi * 90 * seg_t)) * env * 0.14

    if style == "stick-man" and durations:
        # Subtle warm dusk room/air bed
        rng = np.random.default_rng(7)
        noise = rng.standard_normal(n).astype(np.float32)
        air = (np.convolve(noise, np.ones(18, dtype=np.float32) / 18.0, mode="same") * 0.035).astype(np.float32)
        sig += air

        # Preload cached CC0 foley once
        sfx_click = _load_sfx("metalclick", 0.85)
        sfx_cloth = _load_sfx("cloth1", 0.82)
        sfx_step_w = _load_sfx("footstep-wood-000", 0.76)
        sfx_step_c = _load_sfx("footstep-concrete-000", 0.78)
        sfx_thump = _load_sfx("impactsoft-heavy-000", 0.46)
        sfx_glass = _load_sfx("impactglass-light-001", 0.72)
        sfx_door = _load_sfx("dooropen-2", 0.72)

        cur_t = 0.0
        sc_list = scenes or []
        for idx, dur in enumerate(durations):
            sc = sc_list[idx] if idx < len(sc_list) and isinstance(sc_list[idx], dict) else {}
            bg = str(sc.get("bg") or "")
            elems = sc.get("elements") or []
            poses = {str(e.get("pose") or "") for e in elems if e.get("kind") == "stickman"}
            moods = {str(e.get("mood") or "") for e in elems if e.get("kind") == "stickman"}

            if idx == 0:
                _place_sfx(sig, sfx_door if bg in ("cafe", "office", "room") else sfx_cloth, 0.08, 0.22, sr)
            else:
                _place_sfx(sig, sfx_cloth if idx % 2 else sfx_click, cur_t + 0.02, 0.14, sr)

            if poses & {"walk", "run"}:
                step_sfx = sfx_step_c if bg in ("street", "goldrush", "desert") else sfx_step_w
                stride_dt = 0.34 if "run" in poses else 0.46
                st = cur_t + 0.18
                while st < cur_t + dur - 0.18:
                    _place_sfx(sig, step_sfx, st, 0.16, sr)
                    st += stride_dt
            if ("shock" in poses or "shock" in moods) and dur >= 0.6:
                _place_sfx(sig, sfx_thump, cur_t + 0.10, 0.26, sr)
                _place_sfx(sig, sfx_thump, cur_t + 0.27, 0.18, sr)
            if (poses | moods) & {"rich", "celebrate"}:
                _place_sfx(sig, sfx_glass, cur_t + 0.20, 0.16, sr)

            cur_t += float(dur)

    pcm = np.int16(np.clip(sig, -1.0, 1.0) * 32767)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _draw_icon(draw: ImageDraw.ImageDraw, icon: str, cx: int, cy: int, r: int, color: tuple):
    """Draw crisp 2D vector icons at (cx, cy) with radius r."""
    lw = max(3, r // 7)
    if icon == "chip":
        draw.rounded_rectangle([cx - r, cy - r, cx + r, cy + r], radius=max(4, r // 4), outline=color, width=lw)
        ir = int(r * 0.48)
        draw.rectangle([cx - ir, cy - ir, cx + ir, cy + ir], fill=color)
        for k in (-0.5, 0, 0.5):
            off = int(r * k)
            draw.line([cx + off, cy - r - r // 3, cx + off, cy - r], fill=color, width=lw)
            draw.line([cx + off, cy + r, cx + off, cy + r + r // 3], fill=color, width=lw)
    elif icon == "globe":
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=lw)
        draw.ellipse([cx - r // 2, cy - r, cx + r // 2, cy + r], outline=color, width=lw)
        draw.line([cx - r, cy, cx + r, cy], fill=color, width=lw)
    elif icon == "lock":
        bw, bh = int(r * 0.85), int(r * 0.72)
        draw.arc([cx - bw // 2, cy - r, cx + bw // 2, cy], 180, 360, fill=color, width=lw)
        draw.rounded_rectangle([cx - bw, cy - bh // 3, cx + bw, cy + bh], radius=max(4, r // 5), outline=color, width=lw)
    elif icon == "bolt":
        pts = [(cx + r * 0.15, cy - r), (cx - r * 0.55, cy + r * 0.1), (cx + r * 0.05, cy + r * 0.1),
               (cx - r * 0.2, cy + r), (cx + r * 0.6, cy - r * 0.1), (cx - r * 0.02, cy - r * 0.1)]
        draw.polygon(pts, fill=color)
    elif icon == "clock":
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=lw)
        draw.line([cx, cy, cx, cy - int(r * 0.6)], fill=color, width=lw)
        draw.line([cx, cy, cx + int(r * 0.5), cy + int(r * 0.2)], fill=color, width=lw)
    elif icon == "eye":
        draw.arc([cx - r, cy - r // 2, cx + r, cy + r // 2], 180, 360, fill=color, width=lw)
        draw.arc([cx - r, cy - r // 2, cx + r, cy + r // 2], 0, 180, fill=color, width=lw)
        draw.ellipse([cx - r // 3, cy - r // 3, cx + r // 3, cy + r // 3], fill=color)
    elif icon == "check":
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=lw)
        draw.line([cx - r // 2, cy, cx - r // 8, cy + r // 2, cx + r // 2, cy - r // 3], fill=color, width=lw + 1)
    elif icon == "warn":
        pts = [(cx, cy - r), (cx + r, cy + int(r * 0.85)), (cx - r, cy + int(r * 0.85))]
        draw.polygon(pts, outline=color, width=lw)
        draw.line([cx, cy - r // 3, cx, cy + r // 4], fill=color, width=lw)
    elif icon == "rocket":
        pts = [(cx, cy - r), (cx + r // 2, cy + r // 3), (cx, cy + r // 5), (cx - r // 2, cy + r // 3)]
        draw.polygon(pts, outline=color, width=lw)
        draw.ellipse([cx - r // 5, cy - r // 3, cx + r // 5, cy + r // 10], fill=color)
    else:  # device / brain / default
        draw.rounded_rectangle([cx - int(r * 0.65), cy - r, cx + int(r * 0.65), cy + r], radius=max(5, r // 4), outline=color, width=lw)
        draw.ellipse([cx - r // 6, cy + int(r * 0.55), cx + r // 6, cy + int(r * 0.8)], fill=color)


def _blend(c1: tuple, c2: tuple, alpha: float) -> tuple:
    return tuple(int(c1[i] * (1.0 - alpha) + c2[i] * alpha) for i in range(3))


STAGE_ORDER = ("cafe", "office", "street", "vault", "boardroom", "goldrush", "diner", "room", "space", "desert")


def _draw_radial_glow(img: Image.Image, cx: int, cy: int, rx: int, ry: int, col: tuple, strength: float = 0.22):
    arr = np.asarray(img, dtype=np.float32)
    h, w = arr.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    dist = ((xx - cx) / max(1.0, float(rx))) ** 2 + ((yy - cy) / max(1.0, float(ry))) ** 2
    mask = np.exp(-dist * 1.8)[:, :, None] * strength
    c = np.array(col, dtype=np.float32)
    arr[:] = np.clip(arr + (c - arr) * mask, 0, 255)
    img.paste(Image.fromarray(arr.astype(np.uint8)))


def _hex_rgb(val, fallback: tuple) -> tuple:
    """Parse '#RRGGBB' hex into an RGB tuple, falling back safely."""
    s = str(val or "").strip().lstrip("#")
    if len(s) == 6:
        try:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
        except ValueError:
            pass
    return fallback


def _draw_dusk_sky(draw: ImageDraw.ImageDraw, x0: int, y0: int, x1: int, y1: int, s: float,
                   sky_stops: list[tuple] = None, win_col: tuple = None):
    """Draw atmospheric sky gradient and silhouette skyline inside windows or outdoor backdrops."""
    stops = sky_stops or [(63, 52, 128), (122, 86, 160), (201, 107, 176), (255, 143, 122)]
    lit_win = win_col or (255, 218, 150)
    bldg_col = _blend(stops[0], (16, 18, 30), 0.55)
    h = max(1, y1 - y0)
    for dy in range(h):
        u = dy / float(h)
        seg = min(len(stops) - 2, int(u * (len(stops) - 1)))
        lu = (u * (len(stops) - 1)) - seg
        col = _blend(stops[seg], stops[seg + 1], lu)
        draw.line([x0, y0 + dy, x1, y0 + dy], fill=col)
    b_widths = [0.18, 0.22, 0.16, 0.24, 0.20]
    bx = x0
    w_tot = max(1, x1 - x0)
    for bi, frac in enumerate(b_widths):
        bw = int(w_tot * frac) + 2
        bh = int(h * (0.28 + ((bi * 17) % 5) * 0.08))
        by = y1 - bh
        draw.rectangle([bx, by, min(x1, bx + bw), y1], fill=bldg_col)
        for wx in range(bx + int(8 * s), min(x1 - int(6 * s), bx + bw - int(8 * s)), int(14 * s)):
            for wy in range(by + int(10 * s), y1 - int(10 * s), int(18 * s)):
                if ((wx + wy) % 3) != 0:
                    draw.rectangle([wx, wy, wx + int(5 * s), wy + int(7 * s)], fill=lit_win)
        bx += bw


def _draw_themed_motif(draw: ImageDraw.ImageDraw, W: int, H: int, s: float, horizon: int, motif: str,
                       wall_c: tuple, flr_c: tuple, accent: tuple, accent2: tuple, sky_stops: list[tuple]):
    """Render bespoke outdoor or architectural backdrop art tailored to the story's motif."""
    if motif == "mountains":
        _draw_dusk_sky(draw, 0, 0, W, horizon, s, sky_stops=sky_stops, win_col=accent2)
        draw.rectangle([0, 0, W, horizon], fill=None)
        # Re-paint clean alpine sky without city buildings
        for dy in range(horizon):
            u = dy / float(max(1, horizon))
            c = _blend(sky_stops[0], sky_stops[-1], u)
            draw.line([0, dy, W, dy], fill=c)
        sun_cx, sun_cy, sr = int(W * 0.52), int(H * 0.24), int(90 * s)
        draw.ellipse([sun_cx - sr, sun_cy - sr, sun_cx + sr, sun_cy + sr], fill=_blend(accent, (255, 244, 214), 0.45))
        far_ridge = _blend(wall_c, sky_stops[0], 0.4)
        mid_ridge = _blend(wall_c, (22, 30, 52), 0.45)
        draw.polygon([(0, horizon), (int(W * 0.18), int(H * 0.34)), (int(W * 0.42), int(H * 0.50)), (int(W * 0.68), int(H * 0.30)), (W, int(H * 0.46)), (W, horizon)], fill=far_ridge)
        draw.polygon([(0, horizon), (int(W * 0.32), int(H * 0.38)), (int(W * 0.58), int(H * 0.55)), (int(W * 0.86), int(H * 0.36)), (W, horizon)], fill=mid_ridge)
        # Snow caps
        draw.polygon([(int(W * 0.32), int(H * 0.38)), (int(W * 0.25), int(H * 0.44)), (int(W * 0.39), int(H * 0.44))], fill=(236, 244, 255))
        draw.polygon([(int(W * 0.86), int(H * 0.36)), (int(W * 0.78), int(H * 0.43)), (int(W * 0.94), int(H * 0.43))], fill=(236, 244, 255))
    elif motif == "ocean":
        for dy in range(horizon):
            u = dy / float(max(1, horizon))
            draw.line([0, dy, W, dy], fill=_blend(sky_stops[0], sky_stops[-1], u))
        mx, my, mr = int(W * 0.74), int(H * 0.20), int(58 * s)
        draw.ellipse([mx - mr, my - mr, mx + mr, my + mr], fill=_blend(accent2, (240, 250, 255), 0.55))
        # Distant cliff & lighthouse silhouette
        draw.polygon([(0, horizon), (0, int(H * 0.46)), (int(W * 0.26), int(H * 0.52)), (int(W * 0.36), horizon)], fill=_blend(wall_c, (12, 24, 42), 0.6))
        # Shimmering waves across floor/water horizon
        for wi in range(5):
            wy = horizon + int((wi * 38 + 18) * s)
            if wy < H - 40:
                draw.arc([int(W * (0.1 + wi * 0.05)), wy - int(10 * s), int(W * (0.9 - wi * 0.05)), wy + int(12 * s)], 190, 350, fill=accent, width=max(2, int(3 * s)))
    elif motif == "forest":
        for dy in range(horizon):
            u = dy / float(max(1, horizon))
            draw.line([0, dy, W, dy], fill=_blend(sky_stops[0], sky_stops[-1], u))
        # Sunbeams cutting through forest canopy
        draw.polygon([(int(W * 0.22), 0), (int(W * 0.42), 0), (int(W * 0.75), horizon), (int(W * 0.32), horizon)], fill=_blend(wall_c, accent2, 0.16))
        tree_cols = [_blend(wall_c, (10, 28, 22), 0.55), _blend(wall_c, (14, 40, 30), 0.35)]
        for tx_f, th_f, ci in ((0.08, 0.38, 0), (0.24, 0.45, 1), (0.45, 0.36, 0), (0.68, 0.44, 1), (0.88, 0.40, 0)):
            tx, ty = int(W * tx_f), int(H * th_f)
            tw = int(95 * s)
            draw.rectangle([tx - int(8 * s), ty + int(40 * s), tx + int(8 * s), horizon], fill=(38, 28, 22))
            for tier in range(3):
                off = tier * int(38 * s)
                draw.polygon([(tx, ty + off), (tx - tw + tier * int(10 * s), ty + off + int(76 * s)), (tx + tw - tier * int(10 * s), ty + off + int(76 * s))], fill=tree_cols[ci])
    elif motif == "study":
        wains_y = int(H * 0.52)
        draw.rectangle([0, wains_y, W, horizon], fill=_blend(flr_c, (72, 46, 30), 0.5))
        # Tall bookshelves on both flanks
        for bx0 in (int(24 * s), W - int(186 * s)):
            draw.rounded_rectangle([bx0, int(H * 0.14), bx0 + int(162 * s), horizon], radius=8, fill=_blend(wall_c, (24, 16, 12), 0.55), outline=accent2, width=2)
            for sy in range(int(H * 0.20), horizon - int(24 * s), int(64 * s)):
                draw.line([bx0 + 6, sy, bx0 + int(156 * s), sy], fill=accent2, width=3)
                for bi in range(5):
                    kx = bx0 + int((14 + bi * 28) * s)
                    bh = int((34 + (bi % 3) * 8) * s)
                    bcol = accent if bi % 2 == 0 else _blend(accent2, wall_c, 0.35)
                    draw.rectangle([kx, sy - bh, kx + int(20 * s), sy - 2], fill=bcol)
        # Central arched window with sky glow
        wx0, wy0, wx1, wy1 = int(W * 0.34), int(H * 0.14), int(W * 0.66), int(H * 0.44)
        _draw_dusk_sky(draw, wx0, wy0, wx1, wy1, s, sky_stops=sky_stops, win_col=accent2)
        draw.rounded_rectangle([wx0, wy0, wx1, wy1], radius=int(24 * s), outline=accent2, width=4)
    elif motif == "stage_spotlight":
        # Curtains & dramatic twin stage spotlights
        curtain = _blend(wall_c, (20, 8, 16), 0.5)
        draw.rectangle([0, 0, int(W * 0.12), horizon], fill=curtain)
        draw.rectangle([W - int(W * 0.12), 0, W, horizon], fill=curtain)
        for lx in (int(W * 0.30), int(W * 0.70)):
            draw.line([lx, 0, lx, int(H * 0.08)], fill=(26, 26, 36), width=4)
            draw.ellipse([lx - int(22 * s), int(H * 0.06), lx + int(22 * s), int(H * 0.10)], fill=accent)
            draw.polygon([(lx - int(18 * s), int(H * 0.10)), (lx + int(18 * s), int(H * 0.10)), (lx + int(145 * s), horizon), (lx - int(145 * s), horizon)], fill=_blend(wall_c, accent2, 0.16))
        draw.ellipse([int(W * 0.16), horizon + int(14 * s), int(W * 0.84), horizon + int(86 * s)], fill=_blend(flr_c, accent, 0.22))
    elif motif == "factory":
        girder = _blend(wall_c, (16, 18, 24), 0.62)
        draw.rectangle([0, int(H * 0.08), W, int(H * 0.12)], fill=girder)
        for px in (int(W * 0.14), int(W * 0.86)):
            draw.rectangle([px - int(14 * s), int(H * 0.12), px + int(14 * s), horizon], fill=girder)
        # Glowing furnace / telemetry monitor bays
        draw.rounded_rectangle([int(W * 0.26), int(H * 0.20), int(W * 0.74), int(H * 0.44)], radius=10, fill=(22, 24, 34), outline=accent, width=3)
        for gi in range(3):
            gx0 = int(W * (0.31 + gi * 0.14))
            draw.rounded_rectangle([gx0, int(H * 0.25), gx0 + int(68 * s), int(H * 0.39)], radius=6, fill=_blend(accent, (24, 16, 12), 0.65), outline=accent2, width=2)
    elif motif == "city_neon":
        _draw_dusk_sky(draw, 0, 0, W, horizon, s, sky_stops=sky_stops, win_col=accent2)
        # Neon roof edge & billboard glow
        draw.rounded_rectangle([int(W * 0.22), int(H * 0.14), int(W * 0.78), int(H * 0.28)], radius=12, fill=(14, 16, 34), outline=accent, width=4)
        draw.line([int(W * 0.26), int(H * 0.21), int(W * 0.74), int(H * 0.21)], fill=accent2, width=max(3, int(4 * s)))
    else:
        _draw_dusk_sky(draw, int(W * 0.54), int(H * 0.15), W - int(32 * s), int(H * 0.44), s, sky_stops=sky_stops, win_col=accent2)


def _make_stickman_stage(W: int, H: int, bg_type: str = "cafe", art_theme: dict = None) -> Image.Image:
    """Render full-bleed 9:16 stage sets driven by dynamic AI art_theme or Dusk Cinema presets."""
    s = W / 720.0
    presets = {
        "cafe":      ((46, 32, 74),   (82, 54, 108),  (62, 42, 82),  (42, 26, 58),  (255, 190, 140)),
        "street":    ((63, 52, 128),  (128, 72, 134), (42, 34, 62),  (64, 52, 92),  (255, 165, 130)),
        "room":      ((42, 30, 68),   (76, 52, 102),  (58, 42, 54),  (40, 28, 38),  (255, 200, 136)),
        "office":    ((34, 54, 78),   (56, 98, 114),  (38, 44, 58),  (58, 68, 86),  (148, 226, 213)),
        "vault":     ((10, 26, 24),   (18, 56, 42),   (14, 24, 20),  (30, 68, 48),  (132, 240, 62)),
        "goldrush":  ((34, 22, 54),   (64, 40, 86),   (56, 38, 78),  (86, 58, 108), (250, 204, 21)),
        "space":     ((8, 14, 38),    (16, 30, 74),   (12, 20, 48),  (30, 52, 104), (56, 189, 248)),
        "diner":     ((84, 42, 44),   (138, 74, 56),  (132, 120, 108),(96, 86, 78),  (255, 204, 128)),
        "boardroom": ((32, 58, 76),   (54, 96, 112),  (40, 44, 58),  (64, 72, 90),  (255, 184, 146)),
        "desert":    ((78, 34, 68),   (184, 98, 86),  (88, 46, 54),  (122, 66, 72), (251, 191, 36)),
        "terminal":  ((26, 20, 44),   (52, 38, 78),   (58, 42, 42),  (84, 62, 60),  (124, 232, 172)),
        "tech":      ((26, 19, 54),   (71, 43, 102),  (45, 32, 74),  (32, 22, 54),  (255, 198, 110)),
        "elevator":  ((42, 32, 68),   (76, 51, 98),   (51, 36, 76),  (38, 26, 58),  (255, 198, 110)),
    }
    top_c, wall_c, flr_c, tile_c, glow_c = presets.get(bg_type, presets["cafe"])
    sky_stops = [(63, 52, 128), (122, 86, 160), (201, 107, 176), (255, 143, 122)]
    accent, accent2 = glow_c, (85, 214, 204)
    motif = ""
    if isinstance(art_theme, dict) and art_theme:
        top_c = _hex_rgb(art_theme.get("wall_top"), top_c)
        wall_c = _hex_rgb(art_theme.get("wall_bot"), wall_c)
        flr_c = _hex_rgb(art_theme.get("floor_top"), flr_c)
        accent = _hex_rgb(art_theme.get("accent"), accent)
        accent2 = _hex_rgb(art_theme.get("accent2"), accent2)
        glow_c = accent
        tile_c = _blend(flr_c, accent2, 0.24)
        sky_top = _hex_rgb(art_theme.get("sky_top"), sky_stops[0])
        sky_bot = _hex_rgb(art_theme.get("sky_bot"), sky_stops[-1])
        sky_stops = [sky_top, _blend(sky_top, sky_bot, 0.48), _blend(sky_bot, accent, 0.35), sky_bot]
        motif = str(art_theme.get("motif") or "").lower().strip()
    horizon = int(H * 0.655)

    # Smooth vertical wall + perspective floor gradient + soft vignette
    arr = np.zeros((H, W, 3), dtype=np.float32)
    wy = np.linspace(0.0, 1.0, horizon, dtype=np.float32)[:, None, None]
    arr[:horizon] = np.array(top_c, dtype=np.float32) * (1.0 - wy) + np.array(wall_c, dtype=np.float32) * wy
    fy = np.linspace(0.0, 1.0, H - horizon, dtype=np.float32)[:, None, None]
    arr[horizon:] = np.array(flr_c, dtype=np.float32) * (1.0 - fy * 0.38) + np.array(_blend(flr_c, (8, 6, 16), 0.62), dtype=np.float32) * (fy * 0.38)

    yy, xx = np.mgrid[0:H, 0:W]
    dx = (xx - W * 0.5) / (W * 0.62)
    dy = (yy - H * 0.44) / (H * 0.45)
    vig = np.clip(1.0 - (dx * dx + dy * dy) * 0.32, 0.52, 1.0)[:, :, None]
    arr = np.clip(arr * vig, 0, 255)
    if not art_theme:
        arr[:, :, 0] = np.clip(arr[:, :, 0] * 1.03, 0, 255)
        arr[:, :, 2] = np.clip(arr[:, :, 2] * 0.98, 0, 255)
    img = Image.fromarray(arr.astype(np.uint8))
    _draw_radial_glow(img, W // 2, int(H * 0.42), int(W * 0.48), int(H * 0.28), glow_c, 0.16)
    draw = ImageDraw.Draw(img)

    # Perspective floor lines radiating cleanly from horizon
    for k in range(-5, 6):
        bx = W // 2 + int(k * 165 * s)
        draw.line([(W // 2 + int(k * 42 * s), horizon), (bx, H)], fill=tile_c, width=max(1, int(2 * s)))
    for r in range(1, 5):
        ry = horizon + int((r ** 1.35) * 44 * s)
        if ry < H:
            draw.line([0, ry, W, ry], fill=tile_c, width=max(1, int(2 * s)))
    draw.rectangle([0, horizon - int(10 * s), W, horizon + int(4 * s)], fill=_blend(wall_c, (15, 18, 30), 0.6))

    custom_motifs = ("mountains", "ocean", "forest", "study", "stage_spotlight", "factory", "city_neon")
    if motif in custom_motifs and bg_type not in ("vault", "goldrush", "space", "elevator", "diner", "desert"):
        _draw_themed_motif(draw, W, H, s, horizon, motif, wall_c, flr_c, accent, accent2, sky_stops)
    elif bg_type in ("cafe", "office", "boardroom", "room"):
        if bg_type in ("cafe", "room"):
            wains_y = int(H * 0.48)
            wains_col = _blend(wall_c, accent2, 0.42) if art_theme else ((47, 146, 144) if bg_type == "cafe" else (62, 52, 86))
            draw.rectangle([0, wains_y, W, horizon - int(10 * s)], fill=wains_col)
            draw.rectangle([0, wains_y, W, wains_y + int(10 * s)], fill=_blend(wains_col, (16, 16, 26), 0.3))
        wx0, wy0, wx1, wy1 = int(W * 0.56), int(H * 0.15), W - int(32 * s), int(H * 0.44)
        _draw_dusk_sky(draw, wx0, wy0, wx1, wy1, s, sky_stops=sky_stops, win_col=accent2)
        draw.rounded_rectangle([wx0, wy0, wx1, wy1], radius=int(8 * s), outline=_blend(wall_c, (18, 16, 28), 0.65), width=max(4, int(6 * s)))
        draw.line([(wx0 + wx1) // 2, wy0, (wx0 + wx1) // 2, wy1], fill=_blend(wall_c, (18, 16, 28), 0.65), width=max(3, int(4 * s)))
        draw.polygon([(wx0, horizon), (wx1, horizon), (wx1 - int(60 * s), int(H * 0.80)), (wx0 - int(110 * s), int(H * 0.80))], fill=_blend(flr_c, accent, 0.16))
        if bg_type == "cafe":
            lx = int(W * 0.24)
            draw.line([lx, 0, lx, int(H * 0.13)], fill=(30, 20, 44), width=3)
            draw.polygon([(lx - int(14 * s), int(H * 0.13)), (lx + int(14 * s), int(H * 0.13)), (lx + int(36 * s), int(H * 0.19)), (lx - int(36 * s), int(H * 0.19))], fill=_blend(accent, (40, 24, 28), 0.45))
            draw.polygon([(lx - int(34 * s), int(H * 0.19)), (lx + int(34 * s), int(H * 0.19)), (lx + int(125 * s), int(H * 0.58)), (lx - int(125 * s), int(H * 0.58))], fill=_blend(wall_c, accent, 0.12))
        elif bg_type == "boardroom":
            draw.rounded_rectangle([int(W * 0.14), horizon - int(22 * s), int(W * 0.86), horizon + int(44 * s)], radius=int(12 * s), fill=(128, 76, 44), outline=(74, 42, 22), width=3)
        else:
            draw.rounded_rectangle([int(36 * s), int(H * 0.16), int(W * 0.40), int(H * 0.34)], radius=int(8 * s), fill=(176, 126, 76), outline=(104, 68, 34), width=max(3, int(4 * s)))
            draw.ellipse([W // 2 - int(22 * s), int(H * 0.14), W // 2 + int(22 * s), int(H * 0.14) + int(44 * s)], fill=(238, 242, 246), outline=(30, 41, 59), width=3)
    elif bg_type == "street":
        _draw_dusk_sky(draw, 0, 0, W, horizon, s, sky_stops=sky_stops, win_col=accent2)
        sx = int(W * 0.14)
        draw.line([sx, int(H * 0.22), sx, horizon], fill=(28, 22, 42), width=max(4, int(6 * s)))
        draw.ellipse([sx - int(16 * s), int(H * 0.19), sx + int(16 * s), int(H * 0.24)], fill=_blend(accent, (255, 245, 220), 0.5))
        draw.polygon([(sx - int(14 * s), int(H * 0.24)), (sx + int(14 * s), int(H * 0.24)), (sx + int(130 * s), horizon), (sx - int(90 * s), horizon)], fill=_blend(wall_c, accent, 0.16))
        draw.rectangle([0, horizon - int(8 * s), W, horizon + int(6 * s)], fill=(26, 20, 38))
    elif bg_type == "vault":
        for rx0 in (int(42 * s), W - int(154 * s)):
            draw.rounded_rectangle([rx0, int(H * 0.16), rx0 + int(112 * s), horizon], radius=int(10 * s), fill=(18, 32, 26), outline=(56, 148, 78), width=3)
            for gy in range(int(H * 0.20), horizon - int(32 * s), int(54 * s)):
                draw.rounded_rectangle([rx0 + int(12 * s), gy, rx0 + int(100 * s), gy + int(34 * s)], radius=6, fill=(24, 52, 34), outline=(132, 240, 62), width=2)
                draw.ellipse([rx0 + int(22 * s), gy + int(9 * s), rx0 + int(38 * s), gy + int(25 * s)], fill=(132, 240, 62))
                draw.ellipse([rx0 + int(74 * s), gy + int(9 * s), rx0 + int(90 * s), gy + int(25 * s)], fill=(132, 240, 62))
    elif bg_type == "goldrush":
        ax0, ax1 = int(W * 0.28), int(W * 0.72)
        draw.rounded_rectangle([ax0, int(H * 0.24), ax1, horizon + int(6 * s)], radius=int(70 * s), fill=(26, 20, 40), outline=(76, 56, 98), width=4)
        draw.rounded_rectangle([ax0 + int(26 * s), int(H * 0.29), ax1 - int(26 * s), horizon], radius=int(50 * s), fill=(62, 168, 52))
        for nx, ny in ((0.18, 0.70), (0.31, 0.74), (0.68, 0.72), (0.82, 0.69), (0.48, 0.78)):
            gx, gy = int(W * nx), int(H * ny)
            draw.ellipse([gx - int(14 * s), gy - int(9 * s), gx + int(14 * s), gy + int(9 * s)], fill=(250, 204, 21), outline=(161, 98, 7), width=2)
    elif bg_type in ("space",):
        for si in range(36):
            sx = int(((si * 173 + 41) % (W - 40)) + 20)
            sy = int(((si * 97 + 29) % int(horizon * 0.85)) + 20)
            sr = max(1, int((1 + (si % 3)) * s))
            draw.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=(248, 233, 204))
        px, py, pr = W // 2, int(H * 0.24), int(95 * s)
        draw.ellipse([px - pr, py - pr, px + pr, py + pr], fill=(255, 152, 122))
        draw.arc([px - int(155 * s), py - int(32 * s), px + int(155 * s), py + int(32 * s)], 160, 20, fill=(85, 214, 204), width=max(2, int(4 * s)))
    elif bg_type == "tech":
        # Overhead dusk twilight clerestory strip + softbox light cones + server racks
        draw.rectangle([int(W * 0.12), int(H * 0.04), int(W * 0.88), int(H * 0.11)], fill=(60, 40, 104))
        _draw_dusk_sky(draw, int(W * 0.14), int(H * 0.045), int(W * 0.86), int(H * 0.105), s)
        for lx in (int(W * 0.26), int(W * 0.50), int(W * 0.74)):
            draw.line([lx, 0, lx, int(H * 0.115)], fill=(28, 20, 50), width=max(2, int(3 * s)))
            draw.rounded_rectangle([lx - int(34 * s), int(H * 0.11), lx + int(34 * s), int(H * 0.128)], radius=4, fill=(28, 20, 50))
            draw.polygon([(lx - int(30 * s), int(H * 0.128)), (lx + int(30 * s), int(H * 0.128)), (lx + int(115 * s), horizon), (lx - int(115 * s), horizon)], fill=_blend(wall_c, (255, 214, 150), 0.11))
        for rx0 in (int(22 * s), W - int(96 * s)):
            draw.rounded_rectangle([rx0, int(H * 0.16), rx0 + int(74 * s), horizon], radius=int(8 * s), fill=(29, 21, 56), outline=(56, 43, 100), width=2)
            for gy in range(int(H * 0.19), horizon - int(24 * s), int(48 * s)):
                draw.rectangle([rx0 + int(10 * s), gy, rx0 + int(64 * s), gy + int(28 * s)], fill=(20, 15, 43))
                draw.ellipse([rx0 + int(16 * s), gy + int(9 * s), rx0 + int(26 * s), gy + int(19 * s)], fill=(85, 214, 204) if (gy // 48) % 2 == 0 else (255, 198, 110))
    elif bg_type == "elevator":
        wains_y = int(H * 0.48)
        draw.rectangle([0, wains_y, W, horizon], fill=(37, 126, 128))
        fx0, fx1 = int(W * 0.14), int(W * 0.64)
        draw.rounded_rectangle([fx0, int(H * 0.15), fx1, horizon], radius=int(10 * s), fill=(34, 23, 54))
        draw.rectangle([fx0 + int(14 * s), int(H * 0.17), (fx0 + fx1) // 2 - int(8 * s), horizon], fill=(57, 90, 122), outline=(30, 21, 50), width=3)
        draw.rectangle([(fx0 + fx1) // 2 + int(8 * s), int(H * 0.17), fx1 - int(14 * s), horizon], fill=(57, 90, 122), outline=(30, 21, 50), width=3)
        draw.rectangle([(fx0 + fx1) // 2 - int(8 * s), int(H * 0.17), (fx0 + fx1) // 2 + int(8 * s), horizon], fill=(255, 206, 138))
        px0, py0 = int(W * 0.72), int(H * 0.34)
        draw.rounded_rectangle([px0, py0, px0 + int(86 * s), py0 + int(136 * s)], radius=int(10 * s), fill=(42, 34, 70), outline=(255, 198, 110), width=2)
        draw.ellipse([px0 + int(25 * s), py0 + int(24 * s), px0 + int(61 * s), py0 + int(60 * s)], fill=(255, 107, 94))
        draw.ellipse([px0 + int(25 * s), py0 + int(76 * s), px0 + int(61 * s), py0 + int(112 * s)], fill=(85, 214, 204))
    elif bg_type == "diner":
        draw.rectangle([0, horizon, W, H], fill=(142, 132, 118))
        for kx in range(0, W, int(72 * s)):
            for ky in range(horizon, H, int(52 * s)):
                if ((kx // int(72 * s)) + (ky // int(52 * s))) % 2 == 0:
                    draw.rectangle([kx, ky, kx + int(72 * s), ky + int(52 * s)], fill=(108, 98, 86))
        _draw_dusk_sky(draw, int(W * 0.30), int(H * 0.17), int(W * 0.70), int(H * 0.42), s)
        draw.rounded_rectangle([int(W * 0.30), int(H * 0.17), int(W * 0.70), int(H * 0.42)], radius=6, outline=(58, 30, 32), width=5)
        for lx in (int(W * 0.20), int(W * 0.80)):
            draw.line([lx, 0, lx, int(H * 0.20)], fill=(30, 24, 38), width=3)
            draw.chord([lx - int(55 * s), int(H * 0.16), lx + int(55 * s), int(H * 0.26)], 180, 360, fill=(34, 138, 74), outline=(20, 83, 45), width=3)
    elif bg_type == "desert":
        draw.ellipse([W // 2 - int(130 * s), int(H * 0.25), W // 2 + int(130 * s), int(H * 0.25) + int(260 * s)], fill=(251, 191, 36))
        draw.polygon([(0, horizon), (int(W * 0.28), int(H * 0.44)), (int(W * 0.62), horizon)], fill=(76, 44, 92))
        draw.polygon([(int(W * 0.35), horizon), (int(W * 0.76), int(H * 0.40)), (W, horizon)], fill=(62, 34, 78))
    else:  # terminal / cozy dusk studio desk
        draw.rounded_rectangle([int(W * 0.08), horizon - int(18 * s), int(W * 0.92), horizon + int(50 * s)], radius=int(12 * s), fill=(112, 74, 48), outline=(66, 42, 24), width=3)

    return img


def _make_bg_template(W: int, H: int, theme: dict, style: str, bg_type: str = "", art_theme: dict = None) -> Image.Image:
    """Pre-render layered gradient, subtle grid, stage spotlight, and grounded floor once per video."""
    if style == "stick-man":
        return _make_stickman_stage(W, H, bg_type or "office", art_theme=art_theme)
    s = W / 720.0
    bg = np.zeros((H, W, 3), dtype=np.uint8)
    top_col = np.array(theme["bg"], dtype=np.float32)
    bot_col = np.array(_blend(theme["bg"], theme["grid"], 0.55 if not theme.get("light") else 0.45), dtype=np.float32)
    ys = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None, None]
    grad = top_col * (1.0 - ys) + bot_col * ys

    yy, xx = np.mgrid[0:H, 0:W]
    dx = (xx - W * 0.5) / (W * 0.65)
    dy = (yy - H * 0.42) / (H * 0.34)
    spot = np.exp(-(dx * dx + dy * dy) * 2.2)[:, :, None]
    spot_col = np.array(theme["primary"], dtype=np.float32)
    grad = np.clip(grad + (spot_col - grad) * (spot * (0.09 if theme.get("light") else 0.14)), 0, 255)
    bg[:] = grad.astype(np.uint8)

    img = Image.fromarray(bg)
    draw = ImageDraw.Draw(img)

    step = int(60 * s)
    for gx in range(0, W, step):
        draw.line([gx, 0, gx, int(H * 0.69)], fill=theme["grid"], width=1)
    for gy in range(0, int(H * 0.69), step):
        draw.line([0, gy, W, gy], fill=theme["grid"], width=1)

    floor_y = int(H * 0.675)
    stage_col = _blend(theme["bg"], theme["primary"], 0.08)
    draw.rectangle([0, floor_y, W, int(H * 0.715)], fill=stage_col)
    draw.line([int(36 * s), floor_y, W - int(36 * s), floor_y], fill=theme["card_border"] if theme.get("light") else theme["primary"], width=max(2, int(3 * s)))

    cap_bg = (15, 23, 42) if theme.get("light") else _blend(theme["bg"], (0, 0, 0), 0.35)
    draw.rectangle([0, int(H * 0.715), W, H], fill=cap_bg)
    draw.line([0, int(H * 0.715), W, int(H * 0.715)], fill=theme["primary"], width=max(2, int(3 * s)))
    return img


def _draw_star(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, fill: tuple, outline: tuple):
    pts = []
    for k in range(10):
        ang = -math.pi / 2 + k * math.pi / 5
        rad = r if k % 2 == 0 else r * 0.44
        pts.append((cx + math.cos(ang) * rad, cy + math.sin(ang) * rad))
    draw.polygon(pts, fill=fill, outline=outline)


def _solve_ik(sx: float, sy: float, tx: float, ty: float, l1: float, l2: float, bend_dir: int = 1) -> tuple[tuple[int, int], tuple[int, int]]:
    """Two-bone inverse kinematics returning (joint_xy, clamped_end_xy)."""
    dx, dy = tx - sx, ty - sy
    raw_d = math.hypot(dx, dy)
    min_d = abs(l1 - l2) + 1.0
    max_d = max(min_d + 1.0, l1 + l2 - 0.5)
    d = max(min_d, min(max_d, raw_d))
    base = math.atan2(dy, dx) if raw_d > 1e-4 else math.pi / 2
    cos_a = max(-1.0, min(1.0, (l1 * l1 + d * d - l2 * l2) / max(1e-4, 2.0 * l1 * d)))
    a = base + bend_dir * math.acos(cos_a)
    jx = sx + math.cos(a) * l1
    jy = sy + math.sin(a) * l1
    ex = sx + (dx / raw_d * d if raw_d > 1e-4 else 0.0)
    ey = sy + (dy / raw_d * d if raw_d > 1e-4 else d)
    return (int(round(jx)), int(round(jy))), (int(round(ex)), int(round(ey)))


def _draw_tapered_limb(draw: ImageDraw.ImageDraw, p0: tuple[int, int], p1: tuple[int, int], w0: float, w1: float, fill: tuple):
    """Draw a smooth tapered capsule segment between two joints."""
    x0, y0 = p0
    x1, y1 = p1
    dx, dy = x1 - x0, y1 - y0
    d = math.hypot(dx, dy)
    if d < 1e-3:
        r = max(2, int(w0 * 0.5))
        draw.ellipse([x0 - r, y0 - r, x0 + r, y0 + r], fill=fill)
        return
    nx, ny = -dy / d, dx / d
    r0, r1 = w0 * 0.5, w1 * 0.5
    poly = [
        (x0 + nx * r0, y0 + ny * r0),
        (x1 + nx * r1, y1 + ny * r1),
        (x1 - nx * r1, y1 - ny * r1),
        (x0 - nx * r0, y0 - ny * r0),
    ]
    draw.polygon(poly, fill=fill)
    ir0, ir1 = max(2, int(r0)), max(2, int(r1))
    draw.ellipse([x0 - ir0, y0 - ir0, x0 + ir0, y0 + ir0], fill=fill)
    draw.ellipse([x1 - ir1, y1 - ir1, x1 + ir1, y1 + ir1], fill=fill)


def _draw_stickman(draw: ImageDraw.ImageDraw, W: int, cx: int, cy: int, s: float, pose: str, scene_t: float,
                   facing: str, col: tuple, theme: dict, speech: str, fonts: dict, pop: float = 1.0,
                   outfit: str = "hoodie", hat: str = "none", glasses: bool = False, mood: str = "",
                   is_secondary: bool = False, art_theme: dict = None):
    """Draw a 2-bone IK Stick Man with Dusk Cinema silhouette, warm rim light, and crisp facial acting."""
    dir_x = -1 if facing == "left" else 1
    cx = max(int(115 * s), min(W - int(115 * s), cx))
    ink = (20, 18, 30)
    feat_ink = (255, 255, 255) if is_secondary else ink
    eff_mood = mood or pose

    # Directional floor shadow under planted feet
    foot_y = cy + int(106 * s)
    draw.ellipse([cx - int(48 * s), foot_y - int(8 * s), cx + int(62 * s), foot_y + int(11 * s)], fill=(12, 14, 24))

    # Procedural breathing & walk bounce
    if pose in ("walk", "run"):
        freq = 10.0 if pose == "run" else 6.0
        bounce = -abs(math.sin(scene_t * freq)) * 13 * s
    elif pose in ("celebrate", "rich"):
        bounce = -abs(math.sin(scene_t * 5.2)) * 12 * s
    else:
        bounce = math.sin(scene_t * 2.8) * 3.0 * s

    scale = max(0.6, min(1.15, pop))
    head_r = int(42 * s * scale)
    head_cy = int(cy - 68 * s + bounce)
    neck_y = head_cy + head_r - int(5 * s)
    hip_y = int(cy + 36 * s + bounce)
    sh_y = neck_y + int(18 * s)

    # Two-bone IK legs with bent knees and planted stride
    stride = 0.0
    l_lift, r_lift = 0.0, 0.0
    if pose in ("walk", "run"):
        freq = 10.0 if pose == "run" else 6.0
        ph = math.sin(scene_t * freq)
        stride = ph * (28 if pose == "run" else 20) * s
        l_lift = max(0.0, math.cos(scene_t * freq)) * 10 * s
        r_lift = max(0.0, -math.cos(scene_t * freq)) * 10 * s
    l_foot_tgt = (cx - int(18 * s) + int(stride), foot_y - int(l_lift))
    r_foot_tgt = (cx + int(18 * s) - int(stride), foot_y - int(r_lift))
    seg_leg = max(18.0, (foot_y - hip_y + int(10 * s)) * 0.56)
    l_knee, l_foot = _solve_ik(cx - int(10 * s), hip_y - int(4 * s), l_foot_tgt[0], l_foot_tgt[1], seg_leg, seg_leg, dir_x)
    r_knee, r_foot = _solve_ik(cx + int(10 * s), hip_y - int(4 * s), r_foot_tgt[0], r_foot_tgt[1], seg_leg, seg_leg, dir_x)
    pant_col = (22, 24, 38) if is_secondary else (24, 28, 42)
    _draw_tapered_limb(draw, (cx - int(10 * s), hip_y - int(4 * s)), l_knee, 10.5 * s, 8.0 * s, pant_col)
    _draw_tapered_limb(draw, l_knee, l_foot, 8.0 * s, 6.2 * s, pant_col)
    _draw_tapered_limb(draw, (cx + int(10 * s), hip_y - int(4 * s)), r_knee, 10.5 * s, 8.0 * s, pant_col)
    _draw_tapered_limb(draw, r_knee, r_foot, 8.0 * s, 6.2 * s, pant_col)
    for fx, fy in (l_foot, r_foot):
        draw.ellipse([fx - int(12 * s) + int(2 * dir_x * s), fy - int(6 * s), fx + int(13 * s) + int(2 * dir_x * s), fy + int(6 * s)], fill=ink, outline=(46, 54, 72), width=2)

    # Silhouetted dressed torso (hoodie / trench / jacket / suit / apron)
    torso_tilt = int(7 * dir_x * s) if pose in ("point", "run") else (int(-4 * dir_x * s) if pose == "shock" else 0)
    sh_x = cx + torso_tilt // 2
    tw = int(28 * s * scale)
    hero_cloth = _hex_rgb((art_theme or {}).get("hero_cloth"), (255, 107, 94))
    hero_skin = _hex_rgb((art_theme or {}).get("hero_skin"), (248, 233, 204))
    part_cloth = _hex_rgb((art_theme or {}).get("partner_cloth"), (246, 183, 60))
    part_skin = _hex_rgb((art_theme or {}).get("partner_skin"), (23, 20, 31))
    if is_secondary:
        t_fill = _blend(part_cloth, (36, 52, 82), 0.55) if outfit == "suit" else (_blend(part_cloth, (48, 56, 78), 0.55) if outfit == "trench" else part_cloth)
    else:
        t_fill = _blend(hero_cloth, (28, 32, 42), 0.6) if outfit == "jacket" else (_blend(hero_cloth, (36, 52, 82), 0.6) if outfit == "suit" else (_blend(hero_cloth, (48, 56, 78), 0.6) if outfit == "trench" else (hero_cloth if outfit in ("hoodie", "casual") else col)))

    coat_bot = hip_y + int(12 * s) if outfit == "trench" else hip_y
    if outfit in ("hoodie", "casual") or (is_secondary and outfit not in ("suit", "trench", "jacket")):
        draw.ellipse([sh_x - tw - int(4 * s), neck_y - int(6 * s), sh_x + tw + int(4 * s), neck_y + int(22 * s)], fill=_blend(t_fill, (28, 16, 40), 0.22))
    draw.rounded_rectangle([cx - tw, neck_y, cx + tw, coat_bot], radius=int(24 * s), fill=t_fill)
    rim_x = (cx + tw - int(2 * s)) if dir_x >= 0 else (cx - tw + int(2 * s))
    draw.line([(rim_x, neck_y + int(12 * s)), (rim_x, coat_bot - int(10 * s))], fill=_blend(t_fill, (255, 200, 145), 0.48), width=max(2, int(2.5 * s)))

    if outfit == "jacket":
        draw.line([(sh_x, neck_y + int(4 * s)), (cx, hip_y - int(4 * s))], fill=(210, 218, 232), width=max(2, int(2.5 * s)))
        draw.polygon([(sh_x - int(14 * s), neck_y + int(3 * s)), (sh_x, neck_y + int(14 * s)), (sh_x + int(14 * s), neck_y + int(3 * s))], outline=(180, 190, 210))
    elif outfit == "suit":
        draw.polygon([(sh_x, neck_y + int(4 * s)), (sh_x - int(7 * s), neck_y + int(28 * s)), (sh_x + int(7 * s), neck_y + int(28 * s))], fill=(239, 68, 68))
    elif outfit == "trench":
        draw.line([(sh_x - int(14 * s), neck_y + int(8 * s)), (sh_x - int(4 * s), neck_y + int(28 * s))], fill=ink, width=2)
        draw.line([(sh_x + int(14 * s), neck_y + int(8 * s)), (sh_x + int(4 * s), neck_y + int(28 * s))], fill=ink, width=2)
        draw.line([(cx - tw + int(3 * s), hip_y - int(8 * s)), (cx + tw - int(3 * s), hip_y - int(8 * s))], fill=ink, width=max(3, int(3.5 * s)))
    elif outfit == "apron":
        draw.rounded_rectangle([cx - int(18 * s), neck_y + int(12 * s), cx + int(18 * s), hip_y - int(4 * s)], radius=8, fill=(250, 204, 21), outline=ink, width=2)
    else:
        pass

    # Two-bone IK arms + clean silhouette sleeves; idle hands remain clean tips, gesturing arms show hands
    arm_sx_l, arm_sx_r = cx - tw + int(5 * s), cx + tw - int(5 * s)
    seg_arm = 27.0 * s
    show_l_hand, show_r_hand = False, False
    if pose == "wave":
        ang = -0.95 + math.sin(scene_t * 8.0) * 0.45
        l_tgt = (arm_sx_l - int(14 * s), sh_y + int(38 * s))
        r_tgt = (arm_sx_r + int(26 * dir_x * s) + int(math.cos(ang) * 20 * dir_x * s), sh_y - int(22 * s) + int(math.sin(ang) * 20 * s))
        show_r_hand = True
    elif pose == "point":
        l_tgt = (arm_sx_l - int(14 * dir_x * s), sh_y + int(36 * s))
        poke = int(math.sin(scene_t * 6.5) * 6 * dir_x * s)
        r_tgt = (arm_sx_r + int(52 * dir_x * s) + poke, sh_y - int(8 * s))
        show_r_hand = True
    elif pose in ("celebrate", "rich"):
        sway = int(math.sin(scene_t * 5.8) * 7 * s)
        l_tgt = (arm_sx_l - int(26 * s), sh_y - int(44 * s) + sway)
        r_tgt = (arm_sx_r + int(26 * s), sh_y - int(44 * s) - sway)
        show_l_hand, show_r_hand = True, True
    elif pose == "think":
        l_tgt = (arm_sx_l - int(14 * dir_x * s), sh_y + int(36 * s))
        r_tgt = (cx + int(14 * dir_x * s), head_cy + int(24 * s))
        show_r_hand = True
    elif pose == "shock":
        l_tgt = (arm_sx_l - int(22 * s), head_cy + int(6 * s))
        r_tgt = (arm_sx_r + int(22 * s), head_cy + int(6 * s))
        show_l_hand, show_r_hand = True, True
    else:
        swing = math.sin(scene_t * (10.0 if pose == "run" else 5.2)) * (22 if pose in ("walk", "run") else 5) * s
        l_tgt = (arm_sx_l - int(12 * s) - int(swing), sh_y + int(38 * s))
        r_tgt = (arm_sx_r + int(12 * s) + int(swing), sh_y + int(38 * s))

    l_elb, l_hand = _solve_ik(arm_sx_l, sh_y, l_tgt[0], l_tgt[1], seg_arm, seg_arm, -dir_x)
    r_elb, r_hand = _solve_ik(arm_sx_r, sh_y, r_tgt[0], r_tgt[1], seg_arm, seg_arm, dir_x)
    arm_col = _blend(t_fill, ink, 0.28)
    for sh_pt, elb_pt, hand_pt in (((arm_sx_l, sh_y), l_elb, l_hand), ((arm_sx_r, sh_y), r_elb, r_hand)):
        _draw_tapered_limb(draw, sh_pt, elb_pt, 10.0 * s, 8.0 * s, arm_col)
        _draw_tapered_limb(draw, elb_pt, hand_pt, 8.0 * s, 6.0 * s, arm_col)
    hand_fill = part_skin if is_secondary else hero_skin
    for show_h, (hx_p, hy_p) in ((show_l_hand, l_hand), (show_r_hand, r_hand)):
        if show_h:
            hr = int(7 * s)
            draw.ellipse([hx_p - hr, hy_p - hr, hx_p + hr, hy_p + hr], fill=hand_fill, outline=ink, width=2)

    # Signature character heads (clean flat vector look driven by story art_theme)
    hx = cx + torso_tilt
    if is_secondary:
        feat_ink = (255, 255, 255) if sum(part_skin) < 280 else ink
        draw.ellipse([hx - head_r, head_cy - head_r, hx + head_r, head_cy + head_r], fill=part_skin)
        draw.arc([hx - head_r + int(2 * s), head_cy - head_r + int(2 * s), hx + head_r - int(2 * s), head_cy + head_r - int(2 * s)], 215, 325, fill=_blend(part_skin, (255, 255, 255), 0.35), width=max(2, int(2.5 * s)))
    else:
        draw.ellipse([hx - head_r, head_cy - head_r, hx + head_r, head_cy + head_r], fill=hero_skin)
        draw.arc([hx - head_r + int(2 * s), head_cy - head_r + int(2 * s), hx + head_r - int(2 * s), head_cy + head_r - int(2 * s)], 210, 330, fill=_blend(hero_skin, (255, 255, 255), 0.45), width=max(2, int(2.5 * s)))

    # Expressive minimal Dusk Cinema oval eyes, brows & glasses
    blink = (scene_t % 3.4) > 3.28
    ex_off = int(6 * dir_x * s)
    eye_y = head_cy - int(4 * s)
    lx, rx = hx - int(12 * s) + ex_off, hx + int(12 * s) + ex_off
    for idx_e, ex in enumerate((lx, rx)):
        if blink:
            draw.line([ex - int(6 * s), eye_y, ex + int(6 * s), eye_y], fill=feat_ink, width=max(2, int(3 * s)))
        else:
            ew, eh = int(4 * s), int(7 * s)
            draw.ellipse([ex - ew, eye_y - eh, ex + ew, eye_y + eh], fill=feat_ink)
        brow_y = eye_y - int((14 if eff_mood == "shock" else 11) * s)
        if eff_mood == "angry":
            tilt = int(5 * s) * (1 if idx_e == 0 else -1)
            draw.line([ex - int(7 * s), brow_y - tilt, ex + int(7 * s), brow_y + tilt], fill=feat_ink, width=max(3, int(3.5 * s)))
        else:
            tilt_b = int(3 * s) if (eff_mood == "think" and idx_e == 1) else 0
            draw.line([ex - int(6 * s), brow_y + tilt_b, ex + int(6 * s), brow_y - tilt_b], fill=feat_ink, width=max(2, int(3 * s)))
    if glasses:
        gw, gh = int(13 * s), int(10 * s)
        gl_col = (248, 233, 204) if is_secondary else (30, 41, 59)
        draw.ellipse([lx - gw, eye_y - gh, lx + gw, eye_y + gh], outline=gl_col, width=max(2, int(2.5 * s)))
        draw.ellipse([rx - gw, eye_y - gh, rx + gw, eye_y + gh], outline=gl_col, width=max(2, int(2.5 * s)))
        draw.line([lx + gw, eye_y - 1, rx - gw, eye_y - 1], fill=gl_col, width=max(2, int(2 * s)))

    # Expressive mouth + shock sweat drop
    my = head_cy + int(16 * s)
    if eff_mood == "shock":
        mr = int(7 * s)
        draw.ellipse([hx + ex_off - mr, my - mr, hx + ex_off + mr, my + mr], fill=feat_ink)
    elif eff_mood == "think":
        draw.line([hx - int(9 * s) + ex_off, my, hx + int(9 * s) + ex_off, my - int(2 * s)], fill=feat_ink, width=max(3, int(3 * s)))
    elif eff_mood in ("celebrate", "wave", "rich"):
        draw.chord([hx - int(15 * s) + ex_off, my - int(10 * s), hx + int(15 * s) + ex_off, my + int(12 * s)], 0, 180, fill=(255, 255, 255), outline=feat_ink if not is_secondary else (246, 183, 60), width=max(2, int(3 * s)))
    else:
        open_amt = abs(math.sin(scene_t * 9.0)) * 5 * s
        draw.rounded_rectangle([hx - int(10 * s) + ex_off, my - int(2 * s), hx + int(10 * s) + ex_off, my + int(3 * s + open_amt)], radius=4, fill=feat_ink)

    # Optional headwear (crown / fedora / cap / hardhat / hair)
    top_y = head_cy - head_r
    if hat == "crown":
        cw_h = int(28 * s)
        pts = [
            (hx - cw_h, top_y + int(6 * s)), (hx - cw_h, top_y - int(22 * s)),
            (hx - cw_h // 2, top_y - int(6 * s)), (hx, top_y - int(26 * s)),
            (hx + cw_h // 2, top_y - int(6 * s)), (hx + cw_h, top_y - int(22 * s)),
            (hx + cw_h, top_y + int(6 * s)),
        ]
        draw.polygon(pts, fill=(250, 204, 21), outline=(161, 98, 7), width=2)
    elif hat == "fedora":
        draw.ellipse([hx - int(46 * s), top_y - int(2 * s), hx + int(46 * s), top_y + int(14 * s)], fill=(46, 38, 32), outline=ink, width=2)
        draw.rounded_rectangle([hx - int(26 * s), top_y - int(24 * s), hx + int(26 * s), top_y + int(6 * s)], radius=8, fill=(58, 48, 40), outline=ink, width=2)
    elif hat == "hardhat":
        draw.chord([hx - int(38 * s), top_y - int(24 * s), hx + int(38 * s), top_y + int(18 * s)], 180, 360, fill=col, outline=ink, width=2)
        draw.rectangle([hx - int(42 * s), top_y + int(4 * s), hx + int(42 * s), top_y + int(11 * s)], fill=col, outline=ink, width=2)
    elif hat == "hair":
        draw.chord([hx - head_r, top_y - int(4 * s), hx + head_r, top_y + int(28 * s)], 180, 360, fill=(78, 52, 34), outline=ink, width=2)
    elif hat == "cap":
        draw.chord([hx - int(36 * s), top_y - int(18 * s), hx + int(36 * s), top_y + int(16 * s)], 180, 360, fill=col, outline=ink, width=2)
        brim_x = hx + int(46 * dir_x * s)
        draw.rectangle([min(hx, brim_x), top_y + int(2 * s), max(hx, brim_x), top_y + int(10 * s)], fill=col, outline=ink, width=2)

    # No comic speech bubbles in Dusk Cinema aesthetic (clean lower-third subtitles carry dialogue)
    _ = speech
    _ = head_cy - head_r


_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "were", "your", "have",
    "has", "had", "was", "are", "but", "not", "just", "even", "only", "when", "what",
    "why", "how", "his", "her", "their", "they", "them", "you", "one", "out", "all",
    "late", "still", "every", "single", "most", "about", "like", "then", "than",
}


def _draw_dusk_topic_panel(draw: ImageDraw.ImageDraw, W: int, H: int, s: float, mode: str,
                           labels: list[str], scene_t: float, scene_dur: float, fonts: dict):
    """Draw a sleek dark translucent Dusk Cinema holographic topic visual matching topic_sets.js."""
    w, h = int(W * 0.78), int(230 * s)
    cx, cy = W // 2, int(H * 0.25)
    x0, y0 = cx - w // 2, cy - h // 2
    draw.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=int(20 * s), fill=(24, 17, 46), outline=(255, 198, 110), width=max(2, int(3 * s)))
    for gx in range(x0 + int(48 * s), x0 + w - int(24 * s), int(48 * s)):
        draw.line([(gx, y0 + int(16 * s)), (gx, y0 + h - int(16 * s))], fill=(52, 38, 86), width=1)
    for gy in range(y0 + int(48 * s), y0 + h - int(16 * s), int(48 * s)):
        draw.line([(x0 + int(16 * s), gy), (x0 + w - int(16 * s), gy)], fill=(52, 38, 86), width=1)
    kw = [str(k)[:10].upper() for k in (labels or ["STAGE", "CORE", "OUT"])[:3]]
    if mode == "triangle":
        rot = scene_t * 0.75
        sc = min(w, h) * 0.30
        pts = [(cx + math.cos(rot + i * math.pi / 3) * sc * (1.0 if i % 2 == 0 else 0.62) * 1.15,
                cy - int(12 * s) + math.sin(rot + i * math.pi / 3) * sc * (1.0 if i % 2 == 0 else 0.62) * 0.82) for i in range(6)]
        ctr = (cx + math.sin(scene_t * 1.4) * 14 * s, cy - int(12 * s) + math.cos(scene_t * 1.1) * 10 * s)
        for i in range(6):
            p1, p2 = pts[i], pts[(i + 1) % 6]
            edge = (85, 214, 204) if i % 2 == 0 else (255, 198, 110)
            draw.polygon([ctr, p1, p2], fill=_blend((24, 17, 46), edge, 0.25), outline=edge)
        scan_y = y0 + int(36 * s) + int((scene_t * 85 * s) % max(20, h - int(80 * s)))
        draw.line([(x0 + int(28 * s), scan_y), (x0 + w - int(28 * s), scan_y)], fill=(255, 214, 150), width=max(2, int(2.5 * s)))
    elif mode == "chip":
        dw = int(112 * s)
        for off in (-int(28 * s), 0, int(28 * s)):
            draw.line([(cx - dw // 2 - int(48 * s), cy - int(12 * s) + off), (cx + dw // 2 + int(48 * s), cy - int(12 * s) + off)], fill=(85, 214, 204), width=3)
            draw.line([(cx + off, cy - int(12 * s) - dw // 2 - int(32 * s)), (cx + off, cy - int(12 * s) + dw // 2 + int(32 * s))], fill=(85, 214, 204), width=3)
        draw.rounded_rectangle([cx - dw // 2, cy - int(12 * s) - dw // 2, cx + dw // 2, cy - int(12 * s) + dw // 2], radius=int(12 * s), fill=(36, 27, 75), outline=(255, 198, 110), width=3)
    elif mode == "chart":
        pts = [(x0 + int(38 * s) + (i / 10.0) * (w - int(76 * s)),
                y0 + h - int(58 * s) - (0.14 + 0.65 * ((i / 10.0) ** 1.4)) * (h - int(105 * s))) for i in range(11)]
        draw.line(pts, fill=(255, 198, 110), width=max(3, int(4 * s)))
        ki = min(len(pts) - 1, max(1, int((0.3 + 0.65 * min(1.0, scene_t / max(0.3, scene_dur))) * (len(pts) - 1))))
        px_c, py_c = pts[ki]
        draw.ellipse([px_c - int(7 * s), py_c - int(7 * s), px_c + int(7 * s), py_c + int(7 * s)], fill=(255, 107, 94))
    elif mode == "idea":
        pulse = 0.6 + 0.4 * math.sin(t_val if (t_val := scene_t) else 0)
        for rr in range(1, 4):
            rad = int((34 + rr * 22 + (scene_t * 18) % 14) * s)
            draw.ellipse([cx - rad, cy - int(16 * s) - rad, cx + rad, cy - int(16 * s) + rad], outline=_blend((24, 17, 46), (255, 198, 110), max(0.15, (0.52 - rr * 0.12) * pulse)), width=2)
        br = int(32 * s)
        draw.ellipse([cx - br, cy - int(16 * s) - br, cx + br, cy - int(16 * s) + br], fill=(255, 198, 110))
        draw.ellipse([cx - int(18 * s), cy - int(28 * s), cx + int(2 * s), cy - int(10 * s)], fill=(255, 242, 200))
        draw.rounded_rectangle([cx - int(14 * s), cy + int(12 * s), cx + int(14 * s), cy + int(32 * s)], radius=5, fill=(56, 43, 100))
    elif mode == "neural":
        n_pts = [(cx - int(130 * s), cy - int(36 * s)), (cx - int(130 * s), cy + int(12 * s)), (cx, cy - int(48 * s)), (cx, cy + int(22 * s)), (cx + int(130 * s), cy - int(14 * s))]
        for e_i, (a, b) in enumerate(((0, 2), (0, 3), (1, 2), (1, 3), (2, 4), (3, 4))):
            pa, pb = n_pts[a], n_pts[b]
            draw.line([pa, pb], fill=(85, 214, 204), width=2)
            u_p = (scene_t * 0.9 + e_i * 0.19) % 1.0
            px_n, py_n = pa[0] + (pb[0] - pa[0]) * u_p, pa[1] + (pb[1] - pa[1]) * u_p
            draw.ellipse([px_n - int(5 * s), py_n - int(5 * s), px_n + int(5 * s), py_n + int(5 * s)], fill=(255, 107, 94) if e_i % 2 else (255, 198, 110))
        for n_i, (nx, ny) in enumerate(n_pts):
            nr = int(10 * s)
            draw.ellipse([nx - nr, ny - nr, nx + nr, ny + nr], fill=(255, 107, 94) if n_i == 4 else (85, 214, 204))
    elif mode == "clock":
        cr = int(50 * s)
        cy_c = cy - int(12 * s)
        draw.ellipse([cx - cr, cy_c - cr, cx + cr, cy_c + cr], outline=(255, 198, 110), width=max(2, int(4 * s)))
        ma, ha = scene_t * 1.6, scene_t * 0.3 + 0.9
        draw.line([(cx, cy_c), (cx + math.sin(ha) * 26 * s, cy_c - math.cos(ha) * 26 * s)], fill=(248, 233, 204), width=max(2, int(3 * s)))
        draw.line([(cx, cy_c), (cx + math.sin(ma) * 38 * s, cy_c - math.cos(ma) * 38 * s)], fill=(255, 107, 94), width=max(2, int(2.5 * s)))
    else:
        xs = [cx - int(w * 0.28), cx, cx + int(w * 0.28)]
        draw.line([(xs[0], cy - int(14 * s)), (xs[2], cy - int(14 * s))], fill=(85, 214, 204), width=3)
        pkt_x = xs[0] + int((scene_t * 110 * s) % max(20, xs[2] - xs[0]))
        draw.ellipse([pkt_x - int(6 * s), cy - int(20 * s), pkt_x + int(6 * s), cy - int(8 * s)], fill=(255, 198, 110))
        nw, nh = int(102 * s), int(58 * s)
        for idx_n, nx in enumerate(xs):
            active = abs(pkt_x - nx) < int(44 * s)
            draw.rounded_rectangle([nx - nw // 2, cy - int(14 * s) - nh // 2, nx + nw // 2, cy - int(14 * s) + nh // 2], radius=int(10 * s), fill=(53, 38, 104) if active else (33, 24, 66), outline=(255, 198, 110) if active else (85, 214, 204), width=2)
            draw.text((nx, cy - int(14 * s)), kw[idx_n] if idx_n < len(kw) else "STAGE", fill=(248, 233, 204), font=fonts["small"], anchor="mm")
    draw.text((cx, y0 + h - int(24 * s)), "  •  ".join(kw)[:36], fill=(255, 198, 110), font=fonts["small"], anchor="mm")


def _extract_focus(line: str, idx: int) -> dict:
    """Derive scene-accurate stage, keywords, numeric callouts, and emotion from a script line."""
    clean = _clean_shown(line)
    low = clean.lower()
    has_kw = lambda *ks: any(re.search(rf"\b{re.escape(k)}", low) for k in ks)
    if has_kw("boardroom", "boss", "executive", "ceo", "cfo", "court", "meeting"):
        bg = "boardroom"
    elif has_kw("diner", "denny", "coffee", "restaurant", "pancake", "kitchen"):
        bg = "diner"
    elif has_kw("cafe", "espresso", "latte", "bistro", "rain", "window", "tea"):
        bg = "cafe"
    elif has_kw("street", "sidewalk", "walk", "city", "neon", "road", "night", "midnight"):
        bg = "street"
    elif has_kw("room", "bedroom", "apartment", "couch", "home", "lamp"):
        bg = "room"
    elif any(k in low for k in ("gold", "mine", "dig", "shovel", "rush", "treasure")):
        bg = "goldrush"
    elif any(k in low for k in ("space", "planet", "orbit", "satellite", "world", "earth", "universe")):
        bg = "space"
    elif any(k in low for k in ("desert", "future", "horizon", "sunset")):
        bg = "desert"
    elif any(k in low for k in ("elevator", "lift", "close button", "close-door")):
        bg = "elevator"
    elif any(k in low for k in ("gpu", "chip", "cuda", "silicon", "matrix", "core", "server", "nvidia", "tpu")):
        bg = "vault"
    elif any(k in low for k in ("whiteboard", "code", "desk", "screen", "pixel", "cable", "usb", "triangle", "vertex", "shader", "pipeline", "render")):
        bg = "tech" if any(t in low for t in ("triangle", "vertex", "shader", "pipeline", "render", "pixel")) else "office"
    else:
        bg = STAGE_ORDER[idx % len(STAGE_ORDER)]

    m_val = re.search(r"(\$[\d,\.]+\s*(?:trillion|billion|million|[kmb])?|\b(?:19|20)\d{2}\b|\b\d+(?:,\d+)*(?:\.\d+)?[x%])", clean, re.I)
    stat_val = m_val.group(0).upper().replace("TRILLION", "T").replace("BILLION", "B").replace("MILLION", "M")[:12] if m_val else f"BEAT {idx + 1}"

    raw_words = [re.sub(r"[^A-Za-z0-9$%+\-]", "", w) for w in clean.split()]
    kws = [w.upper()[:8] for w in raw_words if len(w) >= 3 and w.lower() not in _STOPWORDS]
    if len(kws) < 3:
        kws = (kws + [w.upper()[:8] for w in raw_words if w])[:3]
    head = " ".join((kws[:2] or raw_words[:2]))[:18]

    if any(k in low for k in ("$", "trillion", "billion", "rich", "profit", "won", "success", "boom")):
        mood = "rich"
    elif any(k in low for k in ("laugh", "kill", "fail", "panic", "crash", "nightmare", "chaos", "shock", "hate")):
        mood = "shock"
    elif any(k in low for k in ("why", "wait", "stare", "wonder", "mystery", "secret", "bet")):
        mood = "think"
    else:
        mood = ""

    return {"bg": bg, "stat": stat_val, "items": (kws[:3] or ["IDEA", "KEY", "RESULT"]), "head": head or f"SCENE {idx + 1}", "mood": mood}


def default_storyboard(lines: list[str], style: str = "box-world", content_mode: str = "explain") -> list[dict]:
    """Generate clean procedural 2D scenes matched accurately to each line's topic and mood."""
    icons = ["bolt", "chip", "globe", "device", "eye", "lock", "rocket", "warn", "check", "clock"]
    poses = ["shock", "point", "think", "walk", "point", "celebrate", "run", "wave"]
    story_pairs = [("think", "shock"), ("walk", "wave"), ("point", "angry"), ("shock", "rich")]
    hats = ["crown", "none", "cap", "fedora", "hair", "hardhat"]
    scenes = []
    for i, ln in enumerate(lines):
        fx = _extract_focus(ln, i)
        words = _clean_shown(ln).split()
        head = fx["head"]
        if content_mode == "story":
            chapter = "OPENING" if i == 0 else ("PAYOFF" if i >= len(lines) - 1 else ("TURNING PT" if i == len(lines) - 2 else f"SCENE {i + 1}"))
        else:
            chapter = "HOOK" if i == 0 else ("TWIST" if i >= len(lines) - 2 else f"STEP {i}")
        ic = icons[i % len(icons)]
        bg = fx["bg"]
        cam = "wide"
        if style == "stick-man" and content_mode == "story":
            speech_a = _safe_txt(" ".join(fx["items"][:2])) + ("?" if "?" in ln or i == 0 else "!")
            pa = fx["mood"] or poses[i % len(poses)]
            if i % 3 == 0:
                _, pb = story_pairs[(i // 2) % len(story_pairs)]
                speech_b = _safe_txt(fx["items"][-1]) + "!"
                cam = "wide" if i == 0 else "push"
                elems = [
                    {"kind": "screen", "x": 0.5, "y": 0.27, "label": head[:16], "value": fx["stat"], "accent": "good"},
                    {"kind": "stickman", "x": 0.24, "y": 0.585, "pose": pa, "facing": "right", "speech": speech_a[:18], "accent": "primary", "outfit": "hoodie", "hat": "crown" if fx["mood"] == "rich" else "none", "glasses": False, "mood": fx["mood"]},
                    {"kind": "stickman", "x": 0.76, "y": 0.585, "pose": pb, "facing": "left", "speech": speech_b[:18], "accent": "secondary", "outfit": "hoodie" if i % 2 == 0 else "trench", "hat": hats[(i + 2) % len(hats)]},
                ]
            elif i % 3 == 1:
                cam = "focus_right"
                elems = [
                    {"kind": "board", "x": 0.34, "y": 0.29, "label": head[:16], "items": fx["items"], "accent": "primary"},
                    {"kind": "stickman", "x": 0.74, "y": 0.585, "pose": pa, "facing": "left", "speech": speech_a[:18], "accent": "secondary", "outfit": "trench", "glasses": False, "mood": fx["mood"]},
                ]
            else:
                has_year = bool(re.match(r"^(19|20)\d{2}$", fx["stat"]))
                cam = "push" if i >= len(lines) - 1 else "focus_left"
                elems = [
                    {"kind": "calendar" if (has_year or i >= len(lines) - 2) else "screen", "x": 0.68, "y": 0.30, "label": "TIMELINE" if has_year else head[:14], "value": fx["stat"], "accent": "secondary"},
                    {"kind": "stickman", "x": 0.26, "y": 0.585, "pose": fx["mood"] or ("celebrate" if i >= len(lines) - 1 else "point"), "facing": "right", "speech": speech_a[:18], "accent": "primary", "outfit": "hoodie" if i % 2 == 0 else "jacket", "hat": "crown" if i >= len(lines) - 1 else "none", "glasses": False, "mood": fx["mood"]},
                ]
        elif style == "stick-man":
            pose = fx["mood"] or poses[i % len(poses)]
            speech = _safe_txt(" ".join(fx["items"][:2])) + ("?" if "?" in ln or i == 0 else "!")
            if i % 2 == 0:
                cam = "wide" if i == 0 else ("push" if i >= len(lines) - 1 else "focus_left")
                elems = [
                    {"kind": "stickman", "x": 0.25, "y": 0.585, "pose": pose, "facing": "right", "speech": speech[:18], "accent": "primary", "outfit": "hoodie", "glasses": (i % 4 == 2), "mood": fx["mood"]},
                    {"kind": "screen", "x": 0.68, "y": 0.31, "label": head[:16], "value": fx["stat"], "accent": "good"},
                    {"kind": "meter", "x": 0.67, "y": 0.50, "pct": 48 + (i * 15) % 48, "label": fx["items"][0][:14]},
                ]
            else:
                cam = "focus_right" if i < len(lines) - 1 else "pull"
                elems = [
                    {"kind": "board", "x": 0.34, "y": 0.30, "label": head[:16], "items": fx["items"], "accent": "secondary"},
                    {"kind": "bars", "x": 0.34, "y": 0.50, "values": [38 + (i * 7) % 25, 65 + (i * 8) % 25, 92], "labels": fx["items"]},
                    {"kind": "stickman", "x": 0.75, "y": 0.585, "pose": pose, "facing": "left", "speech": speech[:18], "accent": "secondary", "outfit": "hoodie", "hat": "none", "mood": fx["mood"]},
                ]
        elif i % 3 == 0:
            elems = [
                {"kind": "card", "x": 0.5, "y": 0.27, "w": 0.78, "h": 0.16, "label": head[:22], "sub": " ".join(words[3:8])[:34], "icon": ic, "accent": "primary"},
                {"kind": "orbit", "x": 0.5, "y": 0.50, "r": 0.15, "icon": icons[(i + 2) % len(icons)], "nodes": 4, "label": "CORE"},
            ]
        elif i % 3 == 1:
            elems = [
                {"kind": "card", "x": 0.30, "y": 0.30, "w": 0.36, "h": 0.15, "label": words[0].upper()[:12], "sub": "Input", "icon": ic, "accent": "primary"},
                {"kind": "arrow", "x1": 0.49, "y1": 0.30, "x2": 0.52, "y2": 0.30, "label": ""},
                {"kind": "card", "x": 0.72, "y": 0.30, "w": 0.36, "h": 0.15, "label": (words[-1] if words else "OUT").upper()[:12], "sub": "Result", "icon": "check", "accent": "secondary"},
                {"kind": "meter", "x": 0.5, "y": 0.51, "pct": 45 + (i * 13) % 50, "label": "IMPACT"},
            ]
        else:
            elems = [
                {"kind": "stat", "x": 0.5, "y": 0.28, "value": f"#{i + 1}", "label": head[:20], "accent": "warn"},
                {"kind": "bars", "x": 0.5, "y": 0.49, "values": [28 + (i * 7) % 30, 55 + (i * 9) % 30, 82 + (i * 5) % 15], "labels": ["RAW", "SYNC", "2D"]},
            ]
        scenes.append({"line_index": i, "chapter": chapter, "headline": head[:26], "bg": bg, "cam": cam, "elements": elems})
    return scenes


def _wrap_words(text: str, font, max_w: int, draw: ImageDraw.ImageDraw) -> list[list[str]]:
    words = text.split()
    rows, cur = [], []
    for w in words:
        test = " ".join(cur + [w])
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= max_w or not cur:
            cur.append(w)
        else:
            rows.append(cur)
            cur = [w]
    if cur:
        rows.append(cur)
    return rows[:3]


def _fit_txt(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> str:
    txt = _safe_txt(text)
    if not txt:
        return ""
    while len(txt) > 3 and draw.textbbox((0, 0), txt, font=font)[2] > max_w:
        txt = txt[:-4].rstrip() + "..."
    return txt


def _render_frame(W: int, H: int, theme: dict, style: str, scene: dict, line_text: str,
                  scene_t: float, scene_dur: float, global_prog: float, fonts: dict,
                  bg_template: Image.Image = None, scene_idx: int = 0, total_scenes: int = 1,
                  art_theme: dict = None) -> np.ndarray:
    bg_type = str(scene.get("bg") or STAGE_ORDER[scene_idx % len(STAGE_ORDER)])
    img = bg_template.copy() if bg_template is not None else _make_bg_template(W, H, theme, style, bg_type=bg_type, art_theme=art_theme)
    draw = ImageDraw.Draw(img)
    s = W / 720.0
    is_sm = (style == "stick-man")

    # Story-matched ambient atmosphere particles (rain / snow / embers / stars / circuit / dust)
    if is_sm:
        atmo = str((art_theme or {}).get("atmosphere") or ("rain" if bg_type in ("cafe", "street") else "dust")).lower()
        acc1 = _hex_rgb((art_theme or {}).get("accent"), (255, 224, 175))
        acc2 = _hex_rgb((art_theme or {}).get("accent2"), (190, 210, 245))
        rng_r = random.Random(scene_idx * 91 + 7)
        if atmo == "rain":
            for ri in range(18):
                rx = int(((rng_r.randint(20, W - 20) + scene_t * 35) % (W - 20)) + 10)
                ry = int(((rng_r.randint(80, int(H * 0.56)) + scene_t * (260 + (ri % 4) * 35)) % int(H * 0.56)) + int(H * 0.08))
                rlen = int((14 + (ri % 3) * 6) * s)
                draw.line([(rx, ry), (rx - int(3 * s), ry + rlen)], fill=_blend(acc2, (210, 228, 255), 0.55), width=max(1, int(1.5 * s)))
        elif atmo == "snow":
            for si in range(16):
                fx = int(((rng_r.randint(20, W - 20) + math.sin(scene_t * 1.4 + si) * 28) % (W - 24)) + 12)
                fy = int(((rng_r.randint(40, int(H * 0.62)) + scene_t * (48 + (si % 3) * 14)) % int(H * 0.62)) + int(H * 0.05))
                fr = max(2, int((2.2 + si % 3) * s))
                draw.ellipse([fx - fr, fy - fr, fx + fr, fy + fr], fill=(238, 246, 255))
        elif atmo == "embers":
            for ei in range(14):
                ex = int(((rng_r.randint(30, W - 30) + math.sin(scene_t * 2.2 + ei) * 22) % (W - 30)) + 15)
                ey = int(H * 0.62 - ((rng_r.randint(10, int(H * 0.48)) + scene_t * (65 + (ei % 4) * 18)) % int(H * 0.50)))
                er = max(2, int((2.0 + ei % 3) * s))
                draw.ellipse([ex - er, ey - er, ex + er, ey + er], fill=acc1 if ei % 2 == 0 else acc2)
        elif atmo == "stars":
            for si in range(18):
                sx = rng_r.randint(24, W - 24)
                sy = rng_r.randint(int(H * 0.04), int(H * 0.44))
                sr = max(1, int((1.5 + abs(math.sin(scene_t * 2.8 + si)) * 2.2) * s))
                draw.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=_blend(acc2, (255, 255, 255), 0.7))
        elif atmo == "circuit":
            for ci in range(7):
                cx_p = int(((rng_r.randint(40, W - 60)) % (W - 80)) + 40)
                cy_p = int(((rng_r.randint(int(H * 0.12), int(H * 0.52)))))
                draw.line([cx_p, cy_p, cx_p + int(34 * s), cy_p], fill=acc2 if ci % 2 == 0 else acc1, width=max(1, int(2 * s)))
                draw.ellipse([cx_p + int(30 * s), cy_p - int(3 * s), cx_p + int(36 * s), cy_p + int(3 * s)], fill=acc1)
        elif atmo != "clean":
            for pi in range(5):
                px = int(((pi * 173 + scene_idx * 89 + scene_t * (12 + pi * 3)) % (W - 80)) + 40)
                py = int(H * 0.56 - ((scene_t * (14 + pi * 4) + pi * 90) % (H * 0.36)))
                pr = max(1, int((1.5 + pi % 2) * s))
                draw.ellipse([px - pr, py - pr, px + pr, py + pr], fill=_blend(acc1, (255, 235, 200), 0.4))
    elif not is_sm:
        for pi in range(5):
            px = int(((pi * 163 + scene_idx * 97 + scene_t * (18 + pi * 5)) % (W - 80)) + 40)
            py = int(H * 0.65 - ((scene_t * (22 + pi * 7) + pi * 110) % (H * 0.45)))
            pr = int((3 + pi % 3) * s)
            draw.ellipse([px - pr, py - pr, px + pr, py + pr], fill=_blend(theme["grid"], theme["primary"], 0.45))

    pad = int(38 * s)

    # 2D Elements (bounded cleanly above the floor at y = 0.675 * H)
    art_min_x, art_max_x = int(34 * s), W - int(34 * s)
    art_min_y, art_max_y = int(185 * s), int(H * 0.665)
    elems = scene.get("elements") or []
    for idx, el in enumerate(elems[:5]):
        delay = idx * 0.12
        local_p = _ease_out_back(max(0.0, min(1.0, (scene_t - delay) / 0.40)))
        if local_p <= 0.01:
            continue
        kind = el.get("kind", "card")
        accent_key = el.get("accent", "primary")
        col = theme.get(accent_key, theme["primary"])
        bob = math.sin(scene_t * 2.5 + idx) * 4 * s

        if is_sm and kind in ("card", "arrow", "orbit", "bars", "stat", "meter", "screen", "board", "calendar"):
            continue
        if kind == "card":
            cw = min(W - int(72 * s), int(float(el.get("w", 0.76)) * W * min(1.0, 0.74 + 0.26 * local_p)))
            ch = min(int(180 * s), int(float(el.get("h", 0.16)) * H * min(1.0, 0.74 + 0.26 * local_p)))
            cx = max(art_min_x + cw // 2, min(art_max_x - cw // 2, int(float(el.get("x", 0.5)) * W)))
            cy = max(art_min_y + ch // 2, min(art_max_y - ch // 2 - int(18 * s), int(float(el.get("y", 0.34)) * H + bob)))
            x0, y0, x1, y1 = cx - cw // 2, cy - ch // 2, cx + cw // 2, cy + ch // 2
            # Drop shadow
            draw.rounded_rectangle([x0 + 6, y0 + 8, x1 + 6, y1 + 8], radius=int(20 * s), fill=_blend(theme["grid"], theme["ink"], 0.18))
            if style == "box-world-neon":
                draw.rounded_rectangle([x0 - 4, y0 - 4, x1 + 4, y1 + 4], radius=int(22 * s), outline=col, width=2)
            draw.rounded_rectangle([x0, y0, x1, y1], radius=int(20 * s), fill=theme["card"], outline=col, width=max(3, int(3.5 * s)))
            # Left accent pill & icon badge
            draw.rounded_rectangle([x0 + int(12 * s), y0 + int(16 * s), x0 + int(19 * s), y1 - int(16 * s)], radius=4, fill=col)
            badge_r = int(min(ch * 0.33, 30 * s))
            badge_cx = x0 + int(56 * s)
            draw.rounded_rectangle([badge_cx - badge_r, cy - badge_r, badge_cx + badge_r, cy + badge_r], radius=int(12 * s), fill=_blend(theme["card"], col, 0.14))
            _draw_icon(draw, str(el.get("icon", "bolt")), badge_cx, cy, int(badge_r * 0.62), col)
            tx = badge_cx + badge_r + int(16 * s)
            max_tw = max(60, x1 - tx - int(16 * s))
            lbl = _fit_txt(draw, str(el.get("label", "")), fonts["card"], max_tw)
            sub = _fit_txt(draw, str(el.get("sub", "")), fonts["small"], max_tw)
            draw.text((tx, cy - (int(12 * s) if sub else 0)), lbl, fill=theme["ink"], font=fonts["card"], anchor="lm")
            if sub:
                draw.text((tx, cy + int(16 * s)), sub, fill=theme["mute"], font=fonts["small"], anchor="lm")

        elif kind == "arrow":
            x1 = max(art_min_x, min(art_max_x, int(float(el.get("x1", 0.35)) * W)))
            y1 = max(art_min_y, min(art_max_y - int(30 * s), int(float(el.get("y1", 0.35)) * H)))
            x2 = max(art_min_x, min(art_max_x, int(float(el.get("x2", 0.65)) * W)))
            y2 = max(art_min_y, min(art_max_y - int(30 * s), int(float(el.get("y2", 0.35)) * H)))
            prog = _ease_out_cubic(max(0.0, min(1.0, (scene_t - delay) / 0.45)))
            px, py = int(x1 + (x2 - x1) * prog), int(y1 + (y2 - y1) * prog)
            draw.line([x1, y1, px, py], fill=theme["secondary"], width=max(5, int(6 * s)))
            ang = math.atan2(y2 - y1, x2 - x1)
            ah = int(12 * s)
            draw.polygon([
                (px, py),
                (int(px - ah * math.cos(ang - 0.5)), int(py - ah * math.sin(ang - 0.5))),
                (int(px - ah * math.cos(ang + 0.5)), int(py - ah * math.sin(ang + 0.5))),
            ], fill=theme["secondary"])
            dot_p = (scene_t * 1.4) % 1.0
            dx, dy = int(x1 + (x2 - x1) * dot_p), int(y1 + (y2 - y1) * dot_p)
            draw.ellipse([dx - int(7 * s), dy - int(7 * s), dx + int(7 * s), dy + int(7 * s)], fill=theme["hl"])
            if el.get("label"):
                draw.text(((x1 + x2) // 2, (y1 + y2) // 2 - int(20 * s)), _safe_txt(el["label"])[:18], fill=theme["mute"], font=fonts["small"], anchor="mm")

        elif kind == "orbit":
            cx = max(int(160 * s), min(W - int(160 * s), int(float(el.get("x", 0.5)) * W)))
            cy = max(art_min_y + int(110 * s), min(art_max_y - int(120 * s), int(float(el.get("y", 0.50)) * H)))
            rad = int(float(el.get("r", 0.14)) * W * min(1.0, local_p))
            draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], outline=theme["grid"], width=max(3, int(3 * s)))
            pulse_r = int(rad * (0.4 + 0.55 * ((scene_t * 0.9) % 1.0)))
            draw.ellipse([cx - pulse_r, cy - pulse_r, cx + pulse_r, cy + pulse_r], outline=col, width=2)
            draw.ellipse([cx - int(36 * s), cy - int(36 * s), cx + int(36 * s), cy + int(36 * s)], fill=theme["card"], outline=col, width=3)
            _draw_icon(draw, str(el.get("icon", "globe")), cx, cy, int(22 * s), col)
            nodes = max(2, min(6, int(el.get("nodes", 4))))
            for ni in range(nodes):
                ang = scene_t * 1.3 + (2 * math.pi * ni / nodes)
                nx, ny = int(cx + math.cos(ang) * rad), int(cy + math.sin(ang) * rad)
                draw.ellipse([nx - int(11 * s), ny - int(11 * s), nx + int(11 * s), ny + int(11 * s)], fill=theme["secondary"], outline=theme["card"], width=2)
            if el.get("label"):
                draw.text((cx, cy + rad + int(22 * s)), _safe_txt(el["label"])[:18], fill=theme["ink"], font=fonts["small"], anchor="mm")

        elif kind == "bars":
            cx = max(int(180 * s), min(W - int(180 * s), int(float(el.get("x", 0.5)) * W)))
            cy = max(art_min_y + int(95 * s), min(art_max_y - int(95 * s), int(float(el.get("y", 0.50)) * H)))
            vals = el.get("values") or [35, 70, 95]
            lbls = el.get("labels") or [str(i + 1) for i in range(len(vals))]
            bw = int(54 * s)
            gap = int(22 * s)
            total_w = len(vals[:4]) * bw + (len(vals[:4]) - 1) * gap
            start_x = cx - total_w // 2
            max_bh = int(140 * s)
            grow = _ease_out_cubic(max(0.0, min(1.0, (scene_t - delay) / 0.55)))
            for bi, v in enumerate(vals[:4]):
                frac = max(0.12, min(1.0, float(v) / 100.0)) * grow
                bh = int(max_bh * frac)
                bx0 = start_x + bi * (bw + gap)
                by1 = cy + max_bh // 2
                by0 = by1 - bh
                bcol = theme["primary"] if bi < len(vals[:4]) - 1 else theme["secondary"]
                draw.rounded_rectangle([bx0 + 4, by0 + 4, bx0 + bw + 4, by1 + 4], radius=int(10 * s), fill=_blend(theme["grid"], theme["ink"], 0.15))
                draw.rounded_rectangle([bx0, by0, bx0 + bw, by1], radius=int(10 * s), fill=bcol)
                if bi < len(lbls):
                    draw.text((bx0 + bw // 2, by1 + int(18 * s)), _safe_txt(lbls[bi])[:8], fill=theme["mute"], font=fonts["small"], anchor="mm")

        elif kind == "meter":
            mw, mh = int(340 * s if style == "stick-man" else 460 * s), int(30 * s)
            cx = max(art_min_x + mw // 2, min(art_max_x - mw // 2, int(float(el.get("x", 0.5)) * W)))
            cy = max(art_min_y + int(40 * s), min(art_max_y - int(45 * s), int(float(el.get("y", 0.54)) * H)))
            pct = max(5, min(100, int(el.get("pct", 80))))
            fill_p = _ease_out_cubic(max(0.0, min(1.0, (scene_t - delay) / 0.6))) * (pct / 100.0)
            draw.rounded_rectangle([cx - mw // 2, cy - mh // 2, cx + mw // 2, cy + mh // 2], radius=mh // 2, fill=theme["card"], outline=col, width=2)
            fw = max(mh, int(mw * fill_p))
            draw.rounded_rectangle([cx - mw // 2, cy - mh // 2, cx - mw // 2 + fw, cy + mh // 2], radius=mh // 2, fill=theme["good"])
            draw.text((cx, cy - int(30 * s)), f"{_safe_txt(el.get('label', 'SCORE'))[:16]} - {int(pct * _ease_out_cubic(min(1.0, scene_t / 0.6)))}%", fill=theme["ink"], font=fonts["small"], anchor="mm")

        elif kind == "stat":
            cx = max(int(140 * s), min(W - int(140 * s), int(float(el.get("x", 0.5)) * W)))
            cy = max(art_min_y + int(55 * s), min(art_max_y - int(80 * s), int(float(el.get("y", 0.30)) * H + bob)))
            draw.text((cx, cy), _safe_txt(el.get("value", "3x"))[:12], fill=col, font=fonts["big"], anchor="mm")
            if el.get("label"):
                draw.text((cx, cy + int(50 * s)), _safe_txt(el["label"])[:24], fill=theme["ink"], font=fonts["card"], anchor="mm")

        elif kind == "screen":
            sw, sh = int(310 * s * min(1.0, 0.75 + 0.25 * local_p)), int(165 * s * min(1.0, 0.75 + 0.25 * local_p))
            cx = max(art_min_x + sw // 2, min(art_max_x - sw // 2, int(float(el.get("x", 0.5)) * W)))
            cy = max(art_min_y + sh // 2, min(art_max_y - sh // 2, int(float(el.get("y", 0.30)) * H + bob)))
            x0, y0, x1, y1 = cx - sw // 2, cy - sh // 2, cx + sw // 2, cy + sh // 2
            draw.rounded_rectangle([x0 + 6, y0 + 8, x1 + 6, y1 + 8], radius=int(18 * s), fill=(10, 14, 22))
            draw.rounded_rectangle([x0, y0, x1, y1], radius=int(18 * s), fill=(212, 218, 228), outline=(15, 23, 42), width=3)
            draw.rounded_rectangle([x0 + int(16 * s), y0 + int(16 * s), x1 - int(16 * s), y1 - int(18 * s)], radius=int(12 * s), fill=(12, 22, 18), outline=(34, 197, 94), width=2)
            lbl_s = _fit_txt(draw, str(el.get("label", "STATUS")).upper(), fonts["small"], sw - int(44 * s))
            val_s = _fit_txt(draw, str(el.get("value", "OK")), fonts["head"], sw - int(44 * s))
            draw.text((cx, y0 + int(42 * s)), lbl_s, fill=(148, 243, 180), font=fonts["small"], anchor="mm")
            draw.text((cx, cy + int(18 * s)), val_s, fill=(74, 222, 128), font=fonts["head"], anchor="mm")

        elif kind == "board":
            bw, bh = int(376 * s * min(1.0, 0.75 + 0.25 * local_p)), int(175 * s * min(1.0, 0.75 + 0.25 * local_p))
            cx = max(art_min_x + bw // 2, min(art_max_x - bw // 2, int(float(el.get("x", 0.34)) * W)))
            cy = max(art_min_y + bh // 2, min(art_max_y - bh // 2, int(float(el.get("y", 0.30)) * H)))
            x0, y0, x1, y1 = cx - bw // 2, cy - bh // 2, cx + bw // 2, cy + bh // 2
            draw.rounded_rectangle([x0 + 6, y0 + 8, x1 + 6, y1 + 8], radius=int(14 * s), fill=(10, 14, 22))
            draw.rounded_rectangle([x0, y0, x1, y1], radius=int(14 * s), fill=(244, 246, 250), outline=(51, 65, 85), width=4)
            draw.text((cx, y0 + int(24 * s)), _fit_txt(draw, str(el.get("label", "PLAN")).upper(), fonts["small"], bw - int(28 * s)), fill=(15, 23, 42), font=fonts["small"], anchor="mm")
            items = (el.get("items") or ["A", "B", "C"])[:3]
            ny = y0 + int(105 * s)
            box_w = int((bw - int(36 * s)) / max(1, len(items)))
            half_bw = max(int(42 * s), box_w // 2 - int(6 * s))
            centers = [x0 + int(18 * s) + bi * box_w + box_w // 2 for bi in range(len(items))]
            if len(centers) > 1:
                draw.line([centers[0], ny, centers[-1], ny], fill=(239, 68, 68), width=3)
            for bi, item in enumerate(items):
                bx = centers[bi]
                draw.rounded_rectangle([bx - half_bw, ny - int(22 * s), bx + half_bw, ny + int(22 * s)], radius=6, fill=(255, 255, 255), outline=(79, 70, 229), width=2)
                draw.text((bx, ny), _fit_txt(draw, _safe_txt(item), fonts["small"], half_bw * 2 - int(10 * s)), fill=(15, 23, 42), font=fonts["small"], anchor="mm")
                draw.ellipse([bx - 4, ny - int(26 * s), bx + 4, ny - int(18 * s)], fill=(239, 68, 68))

        elif kind == "calendar":
            kw, kh = int(220 * s * min(1.0, 0.75 + 0.25 * local_p)), int(180 * s * min(1.0, 0.75 + 0.25 * local_p))
            cx = max(art_min_x + kw // 2, min(art_max_x - kw // 2, int(float(el.get("x", 0.68)) * W)))
            cy = max(art_min_y + kh // 2, min(art_max_y - kh // 2, int(float(el.get("y", 0.30)) * H + bob)))
            x0, y0, x1, y1 = cx - kw // 2, cy - kh // 2, cx + kw // 2, cy + kh // 2
            draw.rounded_rectangle([x0 + 6, y0 + 8, x1 + 6, y1 + 8], radius=int(14 * s), fill=(10, 14, 22))
            draw.rounded_rectangle([x0, y0, x1, y1], radius=int(14 * s), fill=(250, 250, 252), outline=(15, 23, 42), width=3)
            draw.rounded_rectangle([x0, y0, x1, y0 + int(48 * s)], radius=int(14 * s), fill=(220, 38, 38))
            draw.rectangle([x0, y0 + int(28 * s), x1, y0 + int(48 * s)], fill=(220, 38, 38))
            draw.text((cx, y0 + int(24 * s)), _safe_txt(el.get("label", "YEAR")).upper()[:10], fill=(255, 255, 255), font=fonts["small"], anchor="mm")
            draw.text((cx, cy + int(22 * s)), _safe_txt(el.get("value", "2026"))[:8], fill=(15, 23, 42), font=fonts["big"], anchor="mm")

        elif kind == "stickman":
            base_cx = int(float(el.get("x", 0.25)) * W)
            dir_s = -1 if str(el.get("facing", "right")) == "left" else 1
            enter_u = _ease_out_cubic(min(1.0, max(0.0, scene_t / 0.42)))
            cx = base_cx - int((1.0 - enter_u) * 44 * dir_s * s) if is_sm else base_cx
            cy = int((0.585 if is_sm else 0.57) * H)
            sc_mul = float(el.get("scale", 1.16 if is_sm else 1.0)) * s
            is_sec = (str(el.get("accent", "")) == "secondary")
            if is_sm and bg_type in ("cafe", "street", "tech", "room", "boardroom"):
                ry_f = cy + int(112 * sc_mul)
                refl_c = (118, 92, 58) if is_sec else (112, 54, 72)
                draw.ellipse([cx - int(22 * sc_mul), ry_f, cx + int(22 * sc_mul), ry_f + int(26 * sc_mul)], fill=_blend((38, 28, 56), refl_c, 0.35))
            _draw_stickman(
                draw, W, cx, cy, sc_mul,
                str(el.get("pose", "wave")),
                scene_t,
                str(el.get("facing", "right")),
                col, theme,
                str(el.get("speech", "")),
                fonts, pop=local_p,
                outfit=str(el.get("outfit", "hoodie")),
                hat=str(el.get("hat", "none")),
                glasses=bool(el.get("glasses", False)),
                mood=str(el.get("mood", "")),
                is_secondary=is_sec,
                art_theme=art_theme,
            )

    if is_sm:
        from . import stickman_film
        _, dmode = stickman_film._detect_shot_topic(line_text, str(scene.get("headline") or ""), bg_type, "explain", scene_idx, total_scenes)
        if bg_type in ("tech", "office", "vault", "boardroom", "goldrush"):
            _draw_dusk_topic_panel(draw, W, H, s, dmode, stickman_film._line_keywords(line_text), scene_t, scene_dur, fonts)

    # Dynamic camera framing (smooth eased crop on world layer so subtitles stay crisp)
    if is_sm:
        cam_mode = str(scene.get("cam") or "wide").lower()
        t_cam = _ease_out_cubic(min(1.0, max(0.0, scene_t / max(0.35, scene_dur))))
        if cam_mode == "push":
            zoom, focus_x, focus_y = 1.0 + 0.08 * t_cam, 0.50, 0.48
        elif cam_mode == "pull":
            zoom, focus_x, focus_y = 1.07 - 0.07 * t_cam, 0.50, 0.48
        elif cam_mode == "focus_left":
            zoom, focus_x, focus_y = 1.0 + 0.07 * t_cam, 0.50 - 0.14 * t_cam, 0.49
        elif cam_mode == "focus_right":
            zoom, focus_x, focus_y = 1.0 + 0.07 * t_cam, 0.50 + 0.14 * t_cam, 0.49
        else:
            zoom, focus_x, focus_y = 1.0 + 0.025 * t_cam, 0.50, 0.50
        if zoom > 1.002:
            cw, ch = W / zoom, H / zoom
            cx0 = max(0.0, min(W - cw, focus_x * W - cw * 0.5))
            cy0 = max(0.0, min(H - ch, focus_y * H - ch * 0.5))
            img = img.crop((int(cx0), int(cy0), int(cx0 + cw), int(cy0 + ch))).resize((W, H), Image.Resampling.BILINEAR)
            draw = ImageDraw.Draw(img)

    # HUD bar/pills/headline only on box-world (Dusk Cinema stays clean & borderless)
    if not is_sm:
        bar_h = max(6, int(10 * s))
        draw.rounded_rectangle([pad, int(26 * s), W - pad, int(26 * s) + bar_h], radius=bar_h // 2, fill=theme["grid"])
        fill_w = max(bar_h, int((W - 2 * pad) * max(0.03, min(1.0, global_prog))))
        draw.rounded_rectangle([pad, int(26 * s), pad + fill_w, int(26 * s) + bar_h], radius=bar_h // 2, fill=theme["primary"])

        chap = _safe_txt(scene.get("chapter") or "SCENE").upper()[:16]
        pill_y = int(48 * s)
        cw_pill = max(int(120 * s), draw.textbbox((0, 0), chap, font=fonts["small"])[2] + int(30 * s))
        draw.rounded_rectangle([pad, pill_y, pad + cw_pill, pill_y + int(32 * s)], radius=int(16 * s), fill=theme["card"], outline=theme["primary"], width=2)
        draw.text((pad + cw_pill // 2, pill_y + int(16 * s)), chap, fill=theme["primary"], font=fonts["small"], anchor="mm")

        cnt_txt = f"{scene_idx + 1:02d}/{max(1, total_scenes):02d}"
        draw.rounded_rectangle([W - pad - int(82 * s), pill_y, W - pad, pill_y + int(32 * s)], radius=int(16 * s), fill=theme["card"], outline=theme["grid"], width=2)
        draw.text((W - pad - int(41 * s), pill_y + int(16 * s)), cnt_txt, fill=theme["mute"], font=fonts["small"], anchor="mm")

        headline = _fit_txt(draw, str(scene.get("headline") or "").upper(), fonts["head"], W - 2 * pad)
        if headline:
            pop = _ease_out_back(min(1.0, scene_t / 0.35))
            hy = int((114 - (1 - pop) * 16) * s)
            draw.text((W // 2, hy), headline, fill=theme["ink"], font=fonts["head"], anchor="mm")
            uw = int(min(W * 0.45, draw.textbbox((0, 0), headline, font=fonts["head"])[2] * 0.7) * _ease_out_cubic(min(1.0, scene_t / 0.45)))
            if uw > 8:
                draw.rounded_rectangle([W // 2 - uw // 2, hy + int(24 * s), W // 2 + uw // 2, hy + int(29 * s)], radius=3, fill=theme["secondary"])

    # Captions: sleek Dusk Cinema lower-third pill (stick-man) or kinetic highlight (box-world)
    shown_txt = _clean_shown(line_text)
    if is_sm:
        rows = _wrap_words(shown_txt, fonts["small"], int(W * 0.80), draw)[:2]
        if rows:
            line_strs = [" ".join(r) for r in rows]
            max_lw = max(draw.textbbox((0, 0), ls, font=fonts["small"])[2] for ls in line_strs)
            bw = min(int(W * 0.88), max_lw + int(36 * s))
            lh = int(28 * s)
            bh = len(line_strs) * lh + int(18 * s)
            by0 = int(H * 0.86) - bh // 2
            bx0 = (W - bw) // 2
            pill_bg = _blend(_hex_rgb((art_theme or {}).get("floor_top"), (20, 14, 34)), (8, 10, 18), 0.55)
            draw.rounded_rectangle([bx0, by0, bx0 + bw, by0 + bh], radius=int(12 * s), fill=pill_bg, outline=_hex_rgb((art_theme or {}).get("accent"), pill_bg), width=1)
            for ri, ls in enumerate(line_strs):
                draw.text((W // 2, by0 + int(9 * s) + int((ri + 0.5) * lh)), ls, fill=(248, 233, 204), font=fonts["small"], anchor="mm")
    else:
        rows = _wrap_words(shown_txt, fonts["cap"], int(W * 0.86), draw)
        flat_words = [w for r in rows for w in r]
        active_idx = min(len(flat_words) - 1, int((scene_t / max(0.2, scene_dur)) * len(flat_words))) if flat_words else 0
        cap_y0 = int(H * 0.76)
        line_h = int(54 * s)
        wi = 0
        for ri, r in enumerate(rows):
            row_str = " ".join(r)
            rb = draw.textbbox((0, 0), row_str, font=fonts["cap"])
            rx = (W - (rb[2] - rb[0])) // 2
            ry = cap_y0 + ri * line_h
            for w in r:
                is_active = wi == active_idx
                wb = draw.textbbox((0, 0), w, font=fonts["cap"])
                ww = wb[2] - wb[0]
                wh = wb[3] - wb[1]
                if is_active:
                    draw.rounded_rectangle([rx - int(8 * s), ry - int(4 * s), rx + ww + int(8 * s), ry + wh + int(10 * s)], radius=int(10 * s), fill=theme["primary"])
                    wcol = theme["hl"]
                else:
                    wcol = (248, 250, 252)
                draw.text((rx, ry), w, fill=wcol, font=fonts["cap"], stroke_width=max(2, int(3 * s)), stroke_fill=(8, 10, 18))
                rx += draw.textbbox((0, 0), w + " ", font=fonts["cap"])[2]
                wi += 1

    return np.asarray(img, dtype=np.uint8)


def render_episode(out_dir: Path, slug: str, lines: list[str], storyboard: list[dict],
                   style: str = "box-world", quality: int = 720, fps: int = 30, cover_line: int = 0,
                   voice: str = "auto", use_remote_tts: bool = True, content_mode: str = "explain",
                   topic: str = "", art_theme: dict = None) -> dict:
    """Render full 2D animation MP4 + contact sheet (sheet.jpg) + cover (cover.jpg)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    W = 1080 if int(quality) >= 1080 else 720
    H = 1920 if W == 1080 else 1280
    fps = max(24, min(60, int(fps)))
    theme = THEMES.get(style, THEMES["box-world"])

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_s:
        tmp = Path(tmp_s)
        audio_parts = _synthesize_lines_tts(lines, tmp / "tts", voice=voice, use_remote=use_remote_tts)
        durations = [d for _, d in audio_parts]
        total_dur = sum(durations)

        # Concatenate voice lines safely regardless of sample rate/channel differences
        voice_wav = tmp / "voice.wav"
        inputs = [arg for p, _ in audio_parts for arg in ("-i", str(p))]
        streams = "".join(f"[{idx}:a]aresample=24000,aformat=channel_layouts=mono[a{idx}];" for idx in range(len(audio_parts)))
        cat = "".join(f"[a{idx}]" for idx in range(len(audio_parts))) + f"concat=n={len(audio_parts)}:v=0:a=1[outa]"
        subprocess.run([config.FFMPEG, "-y", *inputs, "-filter_complex", streams + cat, "-map", "[outa]", "-c:a", "pcm_s16le", str(voice_wav)], check=True, capture_output=True)

        s = W / 720.0
        fonts = {
            "big": _load_font("Anton-Regular.ttf", int(78 * s)),
            "head": _load_font("ArchivoBlack-Regular.ttf", int(33 * s)),
            "card": _load_font("Poppins-ExtraBold.ttf", int(24 * s)),
            "cap": _load_font("ArchivoBlack-Regular.ttf", int(34 * s)),
            "small": _load_font("Poppins-ExtraBold.ttf", int(19 * s)),
        }

        fb_scenes = default_storyboard(lines, style=style, content_mode=content_mode)
        scenes = []
        for i in range(len(lines)):
            sc = storyboard[i] if i < len(storyboard) and isinstance(storyboard[i], dict) else fb_scenes[i]
            if not sc.get("elements"):
                sc = fb_scenes[i]
            elif style == "stick-man":
                elems = [dict(e) for e in sc["elements"]]
                stickmen = [e for e in elems if e.get("kind") == "stickman"]
                if not stickmen:
                    poses = ["wave", "point", "think", "celebrate", "shock", "walk"]
                    sm = {"kind": "stickman", "x": 0.24, "y": 0.57, "pose": poses[i % len(poses)], "facing": "right", "speech": "", "accent": "primary"}
                    elems.append(sm)
                    stickmen = [sm]
                if len(stickmen) >= 2:
                    # Two-character scene: keep supporting props high & centered above the cast
                    for e in elems:
                        if e.get("kind") in ("card", "screen", "board", "calendar"):
                            e["x"] = 0.5
                            e["y"] = min(float(e.get("y", 0.27)), 0.28)
                            if e.get("kind") == "card":
                                e["w"] = min(float(e.get("w", 0.62)), 0.64)
                                e["h"] = min(float(e.get("h", 0.14)), 0.15)
                        elif e.get("kind") in ("meter", "bars", "orbit"):
                            e["x"] = 0.5
                            e["y"] = min(float(e.get("y", 0.30)), 0.32)
                else:
                    # Single character: keep cards/diagrams/props on the opposite side
                    sm_x = float(stickmen[0].get("x", 0.24))
                    opp_x = 0.67 if sm_x < 0.5 else 0.34
                    for e in elems:
                        if e.get("kind") == "card" and float(e.get("w", 0.7)) > 0.58:
                            e["w"] = 0.52
                            e["x"] = opp_x
                            if float(e.get("y", 0.35)) > 0.44:
                                e["y"] = 0.33
                        elif e.get("kind") in ("meter", "bars", "orbit", "screen", "board", "calendar") and abs(float(e.get("x", 0.5)) - sm_x) < 0.25:
                            e["x"] = opp_x
                sc = dict(sc, elements=elems)
            scenes.append(sc)

        if style == "stick-man" and (config.STICKMAN_ENGINE_DIR / "index.html").exists():
            try:
                from . import stickman_film

                return stickman_film.render_stickman_film(
                    out_dir=out_dir,
                    slug=slug,
                    lines=lines,
                    durations=durations,
                    storyboard=scenes,
                    voice_wav=voice_wav,
                    quality=quality,
                    fps=min(int(fps), 20) if fps >= 20 else fps,
                    cover_line=cover_line,
                    content_mode=content_mode,
                    topic=topic,
                    use_ai=use_remote_tts,
                    art_theme=art_theme,
                )
            except Exception as e:  # noqa: BLE001
                print(f"[stickman_film] Chromium render fallback to Pillow: {e}")

        bgm_wav = tmp / "bgm.wav"
        _make_bgm(total_dur, bgm_wav, durations=durations, scenes=scenes, style=style)
        mix_wav = tmp / "mix.wav"
        bgm_vol = "0.32" if style == "stick-man" else "0.22"
        subprocess.run(
            [config.FFMPEG, "-y", "-i", str(voice_wav), "-i", str(bgm_wav), "-filter_complex", f"[0:a]volume=1.0[v];[1:a]volume={bgm_vol}[m];[v][m]amix=inputs=2:duration=first", "-c:a", "pcm_s16le", str(mix_wav)],
            check=True,
            capture_output=True,
        )

        bg_cache: dict[str, Image.Image] = {}
        mp4_path = out_dir / f"{slug}.mp4"
        ffmpeg_log = tmp / "ffmpeg.log"
        cmd = [
            config.FFMPEG, "-y", "-loglevel", "error",
            "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
            "-i", str(mix_wav),
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-shortest",
            str(mp4_path),
        ]
        with ffmpeg_log.open("wb") as log_f:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_f)

            sheet_thumbs = []
            cover_path = out_dir / f"{slug}-cover.jpg"
            cum_t = 0.0
            total_sc = len(lines)
            for i, (ln, dur) in enumerate(zip(lines, durations)):
                bg_key = str(scenes[i].get("bg") or STAGE_ORDER[i % len(STAGE_ORDER)]) if style == "stick-man" else "_box"
                if bg_key not in bg_cache:
                    bg_cache[bg_key] = _make_bg_template(W, H, theme, style, bg_type=bg_key, art_theme=art_theme)
                cur_bg = bg_cache[bg_key]
                n_frames = max(1, int(round(dur * fps)))
                mid_f = n_frames // 2
                for fi in range(n_frames):
                    st = fi / float(fps)
                    g_prog = (cum_t + st) / max(0.1, total_dur)
                    arr = _render_frame(W, H, theme, style, scenes[i], ln, st, dur, g_prog, fonts, bg_template=cur_bg, scene_idx=i, total_scenes=total_sc, art_theme=art_theme)
                    proc.stdin.write(arr.tobytes())
                    if fi == mid_f:
                        im = Image.fromarray(arr)
                        sheet_thumbs.append((i, im.resize((270, 480))))
                        if i == min(cover_line, len(lines) - 1):
                            im.save(cover_path, quality=90)
                cum_t += dur

            proc.stdin.close()
            rc = proc.wait()
        if rc != 0:
            err_txt = ffmpeg_log.read_text(encoding="utf-8", errors="ignore")[-400:]
            raise RuntimeError(f"FFmpeg render failed: {err_txt}")

        # Build contact sheet grid (sheet.jpg)
        sheet_path = out_dir / f"{slug}-sheet.jpg"
        if sheet_thumbs:
            cols = min(4, len(sheet_thumbs))
            rows = math.ceil(len(sheet_thumbs) / cols)
            sheet = Image.new("RGB", (cols * 270, rows * 480), (15, 23, 42))
            for idx, (_, th) in enumerate(sheet_thumbs):
                r, c = divmod(idx, cols)
                sheet.paste(th, (c * 270, r * 480))
            sheet.save(sheet_path, quality=88)

    return {
        "video_path": str(mp4_path),
        "sheet_path": str(sheet_path),
        "cover_path": str(cover_path),
        "duration": round(total_dur, 2),
        "scenes": scenes,
    }
