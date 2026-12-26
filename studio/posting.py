"""Post queue & IST scheduler: handles scheduled uploads, IST rescheduling, cancel, retry, pause/resume, and views."""
import json
import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import accounts, alerts, config, ctx, workspaces

_lock = threading.RLock()
_FILE = config.DATA_DIR / "posts.json"
try:
    _posts: list[dict] = json.loads(_FILE.read_text(encoding="utf-8")) if _FILE.exists() else []
except ValueError:
    _posts = []

OPEN = ("scheduled", "posting")


def _mine() -> list[dict]:
    u = ctx.uid()
    return [p for p in _posts if p.get("user") == u]


def _save():
    with _lock:
        config.atomic_write(_FILE, json.dumps(_posts, indent=1))


def _day(t: float) -> str:
    return datetime.fromtimestamp(t, tz=config.IST).strftime("%Y-%m-%d")


def _next_slot(account_id: str, gap_min: int, cap: int, preferred_hm: str = "19:00") -> float:
    mine = [p for p in _mine() if p["account"] == account_id and p["status"] in OPEN + ("posted",)]
    now = time.time()
    last_t = max((p.get("posted_at") or p["due_at"] for p in mine), default=0)
    t = max(now + 60, last_t + gap_min * 60)
    # If preferred_hm is set and no posts yet today/future, try aligning to next occurrence
    if not mine and preferred_hm and ":" in preferred_hm:
        try:
            hh, mm = [int(x) for x in preferred_hm.split(":")[:2]]
            dt = datetime.now(config.IST).replace(hour=hh, minute=mm, second=0, microsecond=0)
            if dt.timestamp() <= now + 120:
                dt = dt + timedelta(days=1)
            t = dt.timestamp()
        except ValueError:
            pass
    for _ in range(30):
        if sum(1 for p in mine if _day(p.get("posted_at") or p["due_at"]) == _day(t)) < cap:
            break
        dt = datetime.fromtimestamp(t + 86400, tz=config.IST).replace(hour=9, minute=0, second=0, microsecond=0)
        t = dt.timestamp()
    return t


def enqueue(ws_id: str, video: dict, account_ids: list[str], now: bool = False, due_at: float = None) -> list[dict]:
    ws = workspaces.get(ws_id) or workspaces.DEFAULTS
    made = []
    with _lock:
        for aid in account_ids:
            acc = accounts.get(aid)
            if not acc:
                continue
            if any(p["workspace"] == ws_id and p["video_id"] == video["id"] and p["account"] == aid and p["status"] in OPEN + ("posted",) for p in _mine()):
                continue
            if now:
                due = time.time()
            elif due_at is not None:
                due = float(due_at)
            else:
                due = _next_slot(aid, int(ws.get("post_gap_min", 120)), int(ws.get("daily_cap", 3)), ws.get("post_time_ist", "19:00"))
            p = {
                "id": secrets.token_hex(8),
                "user": ctx.uid(),
                "workspace": ws_id,
                "video_id": video["id"],
                "account": aid,
                "account_name": acc["name"],
                "platform": acc["platform"],
                "status": "scheduled",
                "due_at": due,
                "created": time.time(),
                "title": video.get("title") or "2D Animation Short",
                "tries": 0,
                "url": "",
                "remote_id": "",
                "error": None,
                "views": None,
            }
            _posts.append(p)
            made.append(p)
        _save()
    ctx.bump()
    return made


def list_posts() -> list[dict]:
    return [dict(p) for p in _mine()]


def cancel(pid: str):
    with _lock:
        p = next((p for p in _mine() if p["id"] == pid), None)
        if not p or p["status"] != "scheduled":
            raise ValueError("Only waiting scheduled posts can be cancelled.")
        p["status"] = "cancelled"
        _save()
    ctx.bump()


def retry(pid: str):
    with _lock:
        p = next((p for p in _mine() if p["id"] == pid), None)
        if not p or p["status"] not in ("failed", "cancelled"):
            raise ValueError("Only failed or cancelled posts can be retried.")
        p.update(status="scheduled", due_at=time.time(), tries=0, error=None)
        _save()
    ctx.bump()


def reschedule(pid: str, due_at: float) -> dict:
    with _lock:
        p = next((p for p in _mine() if p["id"] == pid), None)
        if not p or p["status"] != "scheduled":
            raise ValueError("Only waiting scheduled posts can be rescheduled.")
        val = float(due_at)
        if val <= time.time():
            raise ValueError("Scheduled time must be in the future (IST).")
        p["due_at"] = val
        _save()
    ctx.bump()
    return dict(p)


def _post(p: dict):
    from . import pipeline

    ws = workspaces.get(p["workspace"]) or dict(workspaces.DEFAULTS, name="Default")
    video = pipeline.get_video(p["workspace"], p["video_id"])
    acc = accounts.get(p["account"])
    try:
        if not video or not Path(video["video_path"]).exists():
            raise RuntimeError("Rendered 2D video file is missing.")
        if not acc:
            raise RuntimeError("Connected app/account was removed.")
        path = Path(video["video_path"])
        cover = Path(video["cover_path"]) if video.get("cover_path") else None
        title = video.get("title") or "2D Animation"
        desc = video.get("description") or title
        tags = video.get("tags") or []
        footer = ws.get("post_footer", "")
        full_desc = "\n\n".join(x for x in (desc, footer) if x)
        if acc["platform"] == "youtube":
            rid, url = accounts.youtube_upload(acc, path, title, full_desc + "\n\n#Shorts", tags, ws.get("privacy", "public"), cover)
        elif acc["platform"] == "instagram":
            rid, url = accounts.instagram_upload(acc, path, f"{title}\n\n{full_desc}", p["workspace"])
        elif acc["platform"] == "tiktok":
            rid, url = accounts.tiktok_upload(acc, path, f"{title}\n\n{full_desc}", ws.get("privacy", "public"))
        elif acc["platform"] == "webhook":
            rid, url = accounts.webhook_upload(acc, path, title, full_desc, tags, p["workspace"], meta=video.get("meta"))
        else:
            raise RuntimeError("Unsupported platform.")
        p.update(status="posted", posted_at=time.time(), remote_id=rid, url=url, error=None)
        workspaces.log(p["workspace"], f"Published to {acc['name']}: {title}")
        alerts.notify(f"Published '{title}' to {acc['name']}", kind="post")
    except Exception as e:  # noqa: BLE001
        p["tries"] += 1
        p["error"] = str(e)[-300:]
        if p["tries"] < 3 and video and acc:
            p.update(status="scheduled", due_at=time.time() + 600)
        else:
            p["status"] = "failed"
            workspaces.log(p["workspace"], f"Upload failed on {p['account_name']}: {p['error']}")
            alerts.notify(f"Upload failed on {p['account_name']}: {p['error'][:160]}", kind="bad")
    _save()
    ctx.bump()


def _run_loop():
    while True:
        time.sleep(10)
        due = [p for p in list(_posts) if p["status"] == "scheduled" and p["due_at"] <= time.time()]
        for p in due:
            try:
                with ctx.as_user(p.get("user") or config.LOCAL_USER):
                    if accounts.settings()["paused"]:
                        continue
                    with _lock:
                        if p["status"] != "scheduled":
                            continue
                        p["status"] = "posting"
                    _post(p)
            except Exception:  # noqa: BLE001
                pass


def _stats_loop():
    while True:
        time.sleep(1800)
        try:
            with ctx.as_user(config.LOCAL_USER):
                recent = [p for p in _mine() if p["status"] == "posted" and time.time() - p.get("posted_at", 0) < 14 * 86400]
                for aid in {p["account"] for p in recent if p["platform"] == "youtube"}:
                    acc = accounts.get(aid)
                    if acc:
                        views = accounts.youtube_views(acc, [p["remote_id"] for p in recent if p["account"] == aid and p.get("remote_id")])
                        for p in recent:
                            if p["account"] == aid and p.get("remote_id") in views:
                                p["views"] = views[p["remote_id"]]
                for p in recent:
                    if p["platform"] == "instagram" and p.get("remote_id"):
                        acc = accounts.get(p["account"])
                        if acc:
                            v = accounts.instagram_views(acc, p["remote_id"])
                            if v is not None:
                                p["views"] = v
                _save()
        except Exception:  # noqa: BLE001
            pass


def overview() -> dict:
    from . import pipeline

    today = _day(time.time())
    mine_posts = _mine()
    all_ws = workspaces.all_workspaces()
    all_vids = pipeline.all_videos()
    rows = []
    for ws in all_ws:
        vids = [v for v in all_vids if v["workspace"] == ws["id"]]
        ps = [p for p in mine_posts if p["workspace"] == ws["id"]]
        views = sum(p.get("views") or 0 for p in ps)
        running = pipeline.active_for(ws["id"])
        rows.append(
            {
                "id": ws["id"],
                "name": ws["name"],
                "niche": ws.get("niche", ""),
                "state": "running" if running else ("scheduled" if ws.get("auto_run") else "idle"),
                "autopost": bool(ws.get("autopost") and ws.get("accounts")),
                "videos_today": sum(1 for v in vids if _day(v.get("created", 0)) == today),
                "videos_total": len(vids),
                "posted_today": sum(1 for p in ps if p["status"] == "posted" and _day(p.get("posted_at", 0)) == today),
                "posted_total": sum(1 for p in ps if p["status"] == "posted"),
                "queued": sum(1 for p in ps if p["status"] in OPEN),
                "failed": sum(1 for p in ps if p["status"] == "failed"),
                "views": views,
            }
        )
    names = {w["id"]: w["name"] for w in all_ws}
    queue = sorted((p for p in mine_posts if p["status"] in OPEN), key=lambda p: p["due_at"])
    done = sorted((p for p in mine_posts if p["status"] in ("posted", "failed", "cancelled")), key=lambda p: -(p.get("posted_at") or p["due_at"]))[:20]
    show = [{**{k: v for k, v in p.items() if k != "user"}, "workspace_name": names.get(p["workspace"], "Workspace")} for p in queue + done]

    days = [_day(time.time() - 86400 * i) for i in range(13, -1, -1)]
    made, posted_d, views_d = {d: 0 for d in days}, {d: 0 for d in days}, {d: 0 for d in days}
    for v in all_vids:
        d = _day(v.get("created", 0))
        if d in made:
            made[d] += 1
    for p in mine_posts:
        if p["status"] == "posted":
            d = _day(p.get("posted_at", 0))
            if d in posted_d:
                posted_d[d] += 1
                views_d[d] += p.get("views") or 0
    daily = [{"day": d, "videos": made[d], "posted": posted_d[d], "views": views_d[d]} for d in days]
    return {
        "paused": accounts.settings()["paused"],
        "workspaces": rows,
        "posts": show,
        "daily": daily,
        "alerts": alerts.configured(),
        "running_count": sum(1 for r in rows if r["state"] == "running"),
    }


_started = False


def start():
    global _started
    if _started:
        return
    _started = True
    with _lock:
        for p in _posts:
            if p["status"] == "posting":
                p.update(status="failed", error="Studio closed during upload. Click Retry to send again.")
        _save()
    threading.Thread(target=_run_loop, daemon=True).start()
    threading.Thread(target=_stats_loop, daemon=True).start()
