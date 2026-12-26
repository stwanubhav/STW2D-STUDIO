"""Automation workspaces (channels): each stores config, knowledge banks (hooks, content map, lessons), runs, videos, and logs."""
import copy
import json
import re
import threading
import time
from pathlib import Path

from . import config, ctx

_lock = threading.RLock()
_mem: dict = {}

STYLES = {
    "stick-man": "Stick Man Animation",
    "box-world": "Box World (Clean 2D)",
    "box-world-neon": "Box World Neon",
    "box-world-chapters": "Box World Chapters",
}

CONTENT_MODES = {
    "explain": "Explain-Based (How & Why)",
    "story": "Story-Based (Character Narrative)",
}

DEFAULTS = {
    "name": "",
    "channel_handle": "",
    "niche": "hidden reasons behind everyday technology, explained simply with 2D animations",
    "audience": "curious people 16-35 who love fast visual explainers",
    "style": "stick-man",
    "content_mode": "explain",
    "rotate_styles": False,
    "quality": 720,
    "fps": 30,
    "target_seconds": 45,
    "min_words": 95,
    "max_words": 165,
    "max_rewrites": 2,
    "max_fix_rounds": 1,
    "voice": "am_adam",
    "research_channels": "",
    "research_searches": "why does technology work this way, hidden reason everyday tech, how does it actually work",
    "outlier_multiple": 3.0,
    "auto_run": False,
    "run_time_ist": "06:00",
    "last_auto_date": "",
    "auto_knowledge": True,
    "last_knowledge_date": "",
    "require_approval": True,
    "autopost": False,
    "accounts": [],
    "post_time_ist": "19:00",
    "post_gap_min": 120,
    "daily_cap": 3,
    "privacy": "public",
    "post_footer": "",
    "guide_keyword": "GUIDE",
    "guide_link": "",
    "auto_reply": False,
    "voice_sample": "Friendly, concise, slightly nerdy. Max 2 sentences.",
}

NUMERIC = {
    "quality": (480, 1080),
    "fps": (24, 60),
    "target_seconds": (15, 90),
    "min_words": (40, 220),
    "max_words": (60, 260),
    "max_rewrites": (0, 5),
    "max_fix_rounds": (0, 3),
    "post_gap_min": (5, 1440),
    "daily_cap": (1, 25),
}


def _root() -> Path:
    d = config.user_dir(ctx.uid()) / "workspaces"
    d.mkdir(parents=True, exist_ok=True)
    return d


def root(wid: str) -> Path:
    if not re.fullmatch(r"[\w\-]{1,60}", wid or ""):
        raise ValueError("Invalid workspace id")
    return _root() / wid


def _clean(data: dict) -> dict:
    out = {}
    for k in DEFAULTS:
        if k not in data or data[k] is None:
            continue
        v = data[k]
        if k in ("rotate_styles", "auto_run", "auto_knowledge", "require_approval", "autopost", "auto_reply"):
            v = bool(v)
        elif k in NUMERIC:
            lo, hi = NUMERIC[k]
            v = max(lo, min(hi, int(float(v))))
        elif k == "outlier_multiple":
            v = max(1.2, min(20.0, float(v)))
        elif k == "accounts":
            v = [str(x) for x in v][:20] if isinstance(v, list) else []
        elif k == "style":
            v = v if v in STYLES else "stick-man"
        elif k == "content_mode":
            v = v if v in CONTENT_MODES else "explain"
        elif k == "privacy":
            v = v if v in ("public", "unlisted", "private") else "public"
        elif k in ("run_time_ist", "post_time_ist"):
            s = str(v).strip()
            v = s if re.fullmatch(r"\d{2}:\d{2}", s) else DEFAULTS[k]
        else:
            v = str(v).strip()[:600]
        out[k] = v
    return out


def _mine() -> dict:
    u = ctx.uid()
    got = _mem.get(u)
    if got is None:
        got = {}
        for f in sorted(_root().glob("*/workspace.json")):
            try:
                w = {**DEFAULTS, **json.loads(f.read_text(encoding="utf-8"))}
                got[w.get("id") or f.parent.name] = w
            except Exception:  # noqa: BLE001
                pass
        with _lock:
            got = _mem.setdefault(u, got)
    return got


def all_workspaces() -> list[dict]:
    return [copy.deepcopy(w) for w in _mine().values()]


def get(wid: str):
    if not wid or not re.fullmatch(r"[\w\-]{1,60}", str(wid)):
        return None
    w = _mine().get(str(wid))
    return copy.deepcopy(w) if w else None


def _write(w: dict):
    with _lock:
        d = root(w["id"])
        for sub in ("runs", "videos"):
            (d / sub).mkdir(parents=True, exist_ok=True)
        config.atomic_write(d / "workspace.json", json.dumps(w, indent=1))
        _mine()[w["id"]] = copy.deepcopy(w)
    ctx.bump()


def create(data: dict) -> dict:
    w = {**DEFAULTS, **_clean(data)}
    if not w["name"]:
        raise ValueError("Give the automation workspace a name.")
    slug = re.sub(r"[^a-z0-9]+", "-", w["name"].lower()).strip("-")[:40] or "automation"
    wid, n = slug, 2
    while root(wid).exists():
        wid, n = f"{slug}-{n}", n + 1
    w.update(id=wid, created=time.time())
    _write(w)
    # Seed starter content map topics if empty
    seed_knowledge(wid)
    log(wid, f"Automation workspace '{w['name']}' created")
    return w


def update(wid: str, data: dict) -> dict:
    w = get(wid)
    if not w:
        raise KeyError(wid)
    w.update(_clean(data))
    _write(w)
    return w


def delete(wid: str):
    import shutil

    with _lock:
        d = root(wid)
        if not d.exists():
            raise KeyError(wid)
        shutil.rmtree(d, ignore_errors=True)
        _mine().pop(wid, None)
    ctx.bump()


def _store_path(wid: str, name: str) -> Path:
    return root(wid) / f"{name}.json"


def read_store(wid: str, name: str, default=None):
    p = _store_path(wid, name)
    if not p.exists():
        return [] if default is None else copy.deepcopy(default)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return [] if default is None else copy.deepcopy(default)


def write_store(wid: str, name: str, data):
    with _lock:
        config.atomic_write(_store_path(wid, name), json.dumps(data, indent=1))
    ctx.bump()


def seed_knowledge(wid: str):
    if not read_store(wid, "content_map"):
        write_store(
            wid,
            "content_map",
            [
                {"topic": "How touchscreens know exactly where your finger is", "status": "proven", "proof": "14M views benchmark"},
                {"topic": "Why barcodes actually read the white spaces, not the black lines", "status": "proven", "proof": "10M views benchmark"},
                {"topic": "How undersea fiber cables survive sharks and crushing ocean pressure", "status": "proven", "proof": "8.3M views benchmark"},
                {"topic": "The Year 2038 clock bug hidden inside millions of devices", "status": "proven", "proof": "8.3M views benchmark"},
            ],
        )
    if not read_store(wid, "hook_bank"):
        write_store(
            wid,
            "hook_bank",
            [
                {"hook": "You use this every single day, yet almost nobody knows the trick hiding inside it.", "type": "Curiosity Gap", "multiple": 4.2},
                {"hook": "Most people think this works one way—until you zoom in 1,000 times.", "type": "Myth Bust", "multiple": 3.8},
            ],
        )


def log(wid: str, msg: str):
    if not wid or not root(wid).exists():
        return
    p = root(wid) / "log.jsonl"
    with _lock:
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), "msg": msg}) + "\n")
        try:
            if p.stat().st_size > 1_000_000:
                keep = p.read_text(encoding="utf-8", errors="ignore").splitlines()[-400:]
                p.write_text("\n".join(keep) + "\n", encoding="utf-8")
        except OSError:
            pass
    ctx.bump()


def read_log(wid: str, n: int = 50) -> list[dict]:
    p = root(wid) / "log.jsonl"
    if not p.exists():
        return []
    lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()[-n:]
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out
