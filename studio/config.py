"""Application configuration loaded from .env, environment variables, and storage.json."""
import json
import os
import shutil
from datetime import timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IST = timezone(timedelta(hours=5, minutes=30))


def _load_dotenv():
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()
env = os.environ.get

STORAGE_FILE = Path(env("STW_STORAGE_FILE") or ROOT / "storage.json")


def _data_folder() -> tuple[Path, str]:
    if env("STW_DATA"):
        return Path(env("STW_DATA")).resolve(), "env"
    try:
        chosen = json.loads(STORAGE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        chosen = {}
    if not chosen.get("path"):
        return (ROOT / "data").resolve(), "default"
    new = Path(chosen["path"]).resolve()
    new.mkdir(parents=True, exist_ok=True)
    if chosen.get("move_from"):
        old = Path(chosen["move_from"]).resolve()
        if old.is_dir() and old != new:
            for item in list(old.iterdir()):
                dst = new / item.name
                if not dst.exists():
                    try:
                        shutil.move(str(item), str(dst))
                    except OSError:
                        pass
            STORAGE_FILE.write_text(json.dumps({"path": str(new)}, indent=1), encoding="utf-8")
    return new, "chosen"


DATA_DIR, DATA_SOURCE = _data_folder()
DATA_DIR.mkdir(parents=True, exist_ok=True)

HOST = env("STW_HOST") or "127.0.0.1"
PORT = int(env("STW_PORT") or env("PORT") or "8765")
PUBLIC_URL = (env("STW_PUBLIC_URL") or f"http://{HOST}:{PORT}").rstrip("/")
LOCAL_USER = "owner"
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"
FONTS_DIR = ROOT / "studio" / "fonts"
SFX_DIR = ROOT / "studio" / "sfx"
STICKMAN_ENGINE_DIR = ROOT / "studio" / "stickman_engine"


def user_dir(uid: str = LOCAL_USER) -> Path:
    d = DATA_DIR / "users" / uid
    d.mkdir(parents=True, exist_ok=True)
    return d


def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def google_client() -> tuple[str, str]:
    return (env("GOOGLE_CLIENT_ID") or env("YT_CLIENT_ID") or "").strip(), (
        env("GOOGLE_CLIENT_SECRET") or env("YT_CLIENT_SECRET") or ""
    ).strip()


def yt_api_key() -> str:
    return (env("YT_API_KEY") or "").strip()


def atomic_write(path: Path, text: str):
    """Write text atomically with Windows-safe retry when readers/AV briefly lock the target."""
    import secrets
    import time

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.stem}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(text, encoding="utf-8")
    for i in range(8):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if i == 7:
                break
            time.sleep(0.02 * (i + 1))
    # Last resort if target stays momentarily locked by an external reader on Windows
    try:
        path.write_text(text, encoding="utf-8")
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
