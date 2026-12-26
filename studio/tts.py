"""Neural Text-to-Speech client (Kokoro-82M / Piper Hugging Face Gradio Space) with offline fallback."""
import json
import shutil
import threading
import wave
from pathlib import Path

from . import config, ctx

KOKORO_VOICES = [
    "am_adam", "am_michael", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_onyx", "am_puck",
    "af_heart", "af_bella", "af_sarah", "af_nova", "af_sky", "af_alloy", "af_aoede", "af_jessica", "af_kore", "af_nicole", "af_river",
    "bf_emma", "bf_alice", "bf_isabella", "bf_lily",
    "bm_george", "bm_daniel", "bm_fable", "bm_lewis",
]

_lock = threading.Lock()
_saved = {"at": None, "data": {}}


def _file() -> Path:
    return config.DATA_DIR / "tts.json"


def _from_disk() -> dict:
    f = _file()
    try:
        at = f.stat().st_mtime_ns
    except OSError:
        at = 0
    if _saved["at"] != at:
        try:
            data = json.loads(f.read_text(encoding="utf-8")) if at else {}
        except (OSError, ValueError):
            data = {}
        _saved.update(at=at, data=data if isinstance(data, dict) else {})
    return _saved["data"]


def settings() -> dict:
    d = _from_disk()
    return {
        "enabled": bool(d.get("enabled", bool(d.get("url") or config.env("STW_TTS_URL")))),
        "url": (d.get("url") or config.env("STW_TTS_URL") or "https://stwdevloper-texttospeech.hf.space").strip().rstrip("/"),
        "api_key": (d.get("api_key") or config.env("STW_TTS_KEY") or "").strip(),
        "voice": (d.get("voice") or config.env("STW_TTS_VOICE") or "am_adam").strip(),
        "speed": float(d.get("speed") or 1.0),
        "lang": (d.get("lang") or "auto").strip(),
    }


def ready() -> bool:
    s = settings()
    return bool(s["enabled"] and s["url"] and s["api_key"])


def public_info() -> dict:
    s = settings()
    k = s["api_key"]
    return {
        "enabled": s["enabled"],
        "ready": ready(),
        "url": s["url"],
        "has_key": bool(k),
        "key_hint": k[-4:] if len(k) >= 4 else "",
        "voice": s["voice"],
        "speed": s["speed"],
        "lang": s["lang"],
        "voices": KOKORO_VOICES,
    }


def save_settings(url: str, api_key: str, voice: str = "am_adam", speed: float = 1.0, lang: str = "auto", enabled: bool = True) -> dict:
    old = _from_disk()
    new_key = (api_key or "").strip() or old.get("api_key", "")
    v = (voice or "am_adam").strip()
    if v not in KOKORO_VOICES and v != "sapi":
        v = "am_adam"
    sp = max(0.5, min(2.0, float(speed or 1.0)))
    lg = lang if lang in ("auto", "en-us", "en-gb") else "auto"
    data = {
        "enabled": bool(enabled),
        "url": (url or "https://stwdevloper-texttospeech.hf.space").strip().rstrip("/"),
        "api_key": new_key,
        "voice": v,
        "speed": sp,
        "lang": lg,
    }
    with _lock:
        config.atomic_write(_file(), json.dumps(data, indent=1))
        _saved["at"] = None
    ctx.bump()
    return public_info()


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate() or 24000)


def synthesize_batch(texts: list[str], out_dir: Path, voice: str = "", speed: float = None) -> list[Path | None]:
    """Call the Kokoro-82M Gradio /tts endpoint for each line, returning WAV paths (or None on line fallback)."""
    s = settings()
    if not ready() or voice == "sapi":
        return [None] * len(texts)
    use_voice = voice if voice in KOKORO_VOICES else s["voice"]
    use_speed = float(speed if speed is not None else s["speed"])
    use_speed = max(0.5, min(2.0, use_speed))

    from gradio_client import Client

    client = Client(s["url"], verbose=False)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path | None] = []
    for i, txt in enumerate(texts):
        dst = out_dir / f"line_{i:02d}.wav"
        ok = False
        for _attempt in range(2):
            try:
                res = client.predict(
                    text=txt,
                    voice=use_voice,
                    speed=use_speed,
                    lang=s["lang"],
                    output_format="wav",
                    api_key=s["api_key"],
                    api_name="/tts",
                )
                src_file = res[0] if isinstance(res, (list, tuple)) else res
                if src_file and Path(src_file).exists():
                    shutil.copy2(src_file, dst)
                    if dst.stat().st_size > 200:
                        ok = True
                        break
            except Exception:  # noqa: BLE001
                pass
        paths.append(dst if ok else None)
    return paths


def test_connection(text: str = "Welcome to STW 2D Studio. Neural voiceover is ready.") -> dict:
    s = settings()
    if not s["url"] or not s["api_key"]:
        raise ValueError("Enter the TTS Space URL and API Key first.")
    from gradio_client import Client

    client = Client(s["url"], verbose=False)
    res = client.predict(
        text=text,
        voice=s["voice"],
        speed=s["speed"],
        lang=s["lang"],
        output_format="wav",
        api_key=s["api_key"],
        api_name="/tts",
    )
    meta = res[1] if isinstance(res, (list, tuple)) and len(res) > 1 else "Success"
    return {"ok": True, "voice": s["voice"], "status": str(meta)}
