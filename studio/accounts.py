"""Connected apps (YouTube, Instagram, TikTok OAuth + Custom Webhooks / n8n / Zapier) and app settings."""
import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx

from . import config, ctx

_lock = threading.RLock()
_states: dict = {}

SECRET_KEYS = ("discord_webhook", "telegram_token")
SETTING_DEFAULTS = {
    "discord_webhook": "",
    "telegram_token": "",
    "telegram_chat": "",
    "paused": False,
    "digest_hour": 8,
    "last_digest": "",
}

YT_SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.force-ssl https://www.googleapis.com/auth/youtube.readonly"
IG = "https://graph.instagram.com"
IG_UPLOAD = "https://rupload.facebook.com/ig-api-upload/v21.0"
IG_SCOPES = "instagram_business_basic,instagram_business_content_publish"
TT = "https://open.tiktokapis.com/v2"
TT_SCOPES = "user.info.basic,video.publish"
PLATFORM_NAMES = {"youtube": "YouTube", "instagram": "Instagram", "tiktok": "TikTok", "webhook": "Webhook / App"}

APPS = {
    "google": ("Client ID", "Client secret", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"),
    "instagram": ("Instagram app ID", "Instagram app secret", "STW_IG_APP_ID", "STW_IG_APP_SECRET"),
    "tiktok": ("Client key", "Client secret", "STW_TIKTOK_CLIENT_KEY", "STW_TIKTOK_CLIENT_SECRET"),
}
APP_FOR = {"youtube": "google", "instagram": "instagram", "tiktok": "tiktok"}
_apps_seen = {"at": None, "data": {}}
_settings_mem: dict = {}


def _dir() -> Path:
    d = config.user_dir(ctx.uid()) / "accounts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read(name: str, default):
    f = _dir() / name
    if not f.exists():
        return default
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return default


def _write(name: str, data):
    with _lock:
        d = _dir()
        tmp = d / (name + ".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(d / name)
        if name == "settings.json":
            _settings_mem[ctx.uid()] = {**SETTING_DEFAULTS, **data}
    ctx.bump()


def _apps_file() -> Path:
    return config.DATA_DIR / "apps.json"


def _apps_saved() -> dict:
    f = _apps_file()
    try:
        at = f.stat().st_mtime_ns
    except OSError:
        at = 0
    if _apps_seen["at"] != at:
        try:
            data = json.loads(f.read_text(encoding="utf-8")) if at else {}
        except (OSError, ValueError):
            data = {}
        _apps_seen.update(at=at, data=data if isinstance(data, dict) else {})
    return _apps_seen["data"]


def app_keys(name: str) -> tuple[str, str]:
    saved = _apps_saved().get(name) or {}
    if saved.get("id") and saved.get("secret"):
        return saved["id"], saved["secret"]
    if name == "google":
        return config.google_client()
    _, _, id_env, secret_env = APPS[name]
    return (config.env(id_env) or "").strip(), (config.env(secret_env) or "").strip()


def can_connect(platform: str) -> bool:
    return platform in APP_FOR and all(app_keys(APP_FOR[platform]))


def redirect_for(platform: str) -> str:
    return f"{config.PUBLIC_URL}/oauth/{platform}/callback"


def apps_public() -> dict:
    out = {}
    for platform, name in APP_FOR.items():
        cid, secret = app_keys(name)
        out[platform] = {
            "ready": bool(cid and secret),
            "id_label": APPS[name][0],
            "secret_label": APPS[name][1],
            "id_hint": cid[:6] + "…" if len(cid) > 10 else cid,
            "redirect": redirect_for(platform),
            "https": config.PUBLIC_URL.startswith("https://"),
        }
    return out


def save_app(platform: str, cid: str, secret: str) -> dict:
    if platform not in APP_FOR:
        raise ValueError("Unknown platform.")
    name = APP_FOR[platform]
    cid, secret = str(cid or "").strip()[:200], str(secret or "").strip()[:300]
    old = _apps_saved().get(name) or {}
    if not cid and not secret:
        raise ValueError(f"Paste the {APPS[name][0]} and {APPS[name][1]}.")
    cid = cid or old.get("id", "")
    if not re.fullmatch(r"[\w.\-]{4,200}", cid):
        raise ValueError(f"Invalid {APPS[name][0]} format.")
    secret = secret or (old.get("secret") if old.get("id") == cid else "")
    if not secret:
        raise ValueError(f"Paste the {APPS[name][1]} too.")
    with _lock:
        data = dict(_apps_saved())
        data[name] = {"id": cid, "secret": secret}
        tmp = _apps_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(_apps_file())
        _apps_seen["at"] = None
    ctx.bump()
    return apps_public()


def _new_state(platform: str) -> str:
    state = secrets.token_urlsafe(16)
    for k in [k for k, v in list(_states.items()) if time.time() - v[1] > 900]:
        _states.pop(k, None)
    _states[state] = (ctx.uid(), time.time(), platform)
    return state


def _take_state(state: str, platform: str):
    got = _states.pop(state or "", None)
    if not got or got[0] != ctx.uid() or got[2] != platform or time.time() - got[1] > 900:
        raise ValueError("Sign-in session expired. Click Connect again.")


def connect_url(platform: str) -> str:
    if platform not in APP_FOR:
        raise ValueError("Unknown platform.")
    if not can_connect(platform):
        raise ValueError(f"Set up {PLATFORM_NAMES[platform]} client credentials first.")
    cid, _ = app_keys(APP_FOR[platform])
    state, redirect = _new_state(platform), redirect_for(platform)
    if platform == "youtube":
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
            {"client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": YT_SCOPES, "access_type": "offline", "prompt": "consent", "state": state}
        )
    if platform == "instagram":
        return "https://www.instagram.com/oauth/authorize?" + urlencode(
            {"client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": IG_SCOPES, "state": state}
        )
    return "https://www.tiktok.com/v2/auth/authorize/?" + urlencode(
        {"client_key": cid, "redirect_uri": redirect, "response_type": "code", "scope": TT_SCOPES, "state": state}
    )


def connect_finish(platform: str, code: str, state: str) -> dict:
    _take_state(state, platform)
    code = (code or "").split("#")[0]
    if not code:
        raise ValueError("No authorization code received.")
    return {"youtube": _youtube_finish, "instagram": _instagram_finish, "tiktok": _tiktok_finish}[platform](code)


def _link_key() -> bytes:
    f = config.DATA_DIR / "link.key"
    if not f.exists():
        with _lock:
            if not f.exists():
                f.write_bytes(secrets.token_bytes(32))
    return f.read_bytes()


def video_link(ws_id: str, file_name: str, seconds: int = 3600) -> str:
    body = json.dumps([ctx.uid(), ws_id, file_name, int(time.time() + seconds)], separators=(",", ":")).encode()
    b = base64.urlsafe_b64encode(body).decode().rstrip("=")
    sig = base64.urlsafe_b64encode(hmac.new(_link_key(), b.encode(), hashlib.sha256).digest()[:18]).decode().rstrip("=")
    return f"{config.PUBLIC_URL}/pub/{b}.{sig}.mp4"


def read_video_link(token: str):
    try:
        b, sig = token.split(".")
        want = base64.urlsafe_b64encode(hmac.new(_link_key(), b.encode(), hashlib.sha256).digest()[:18]).decode().rstrip("=")
        if not hmac.compare_digest(sig, want):
            return None
        uid, ws_id, name, until = json.loads(base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)))
        if time.time() > until or not re.fullmatch(r"[\w.\-]+\.mp4", name):
            return None
        return uid, ws_id, name
    except (ValueError, TypeError):
        return None


def settings() -> dict:
    u = ctx.uid()
    if u not in _settings_mem:
        _settings_mem[u] = {**SETTING_DEFAULTS, **_read("settings.json", {})}
    return dict(_settings_mem[u])


def save_settings(patch: dict) -> dict:
    with _lock:
        s = settings()
        for k, v in patch.items():
            if k not in SETTING_DEFAULTS:
                continue
            if k == "paused":
                v = bool(v)
            elif k == "digest_hour":
                v = max(0, min(23, int(v)))
            else:
                v = str(v).strip()[:300]
                if k == "discord_webhook" and v and not v.startswith("https://discord.com/api/webhooks/"):
                    raise ValueError("Invalid Discord webhook URL.")
                if k in SECRET_KEYS and v == "":
                    continue
            s[k] = v
        _write("settings.json", s)
        return s


def public_settings() -> dict:
    s = settings()
    return {k: (bool(v) if k in SECRET_KEYS else v) for k, v in s.items()}


def _all() -> list[dict]:
    return [a for a in _read("accounts.json", []) if a.get("platform") in PLATFORM_NAMES]


def get(aid: str):
    return next((a for a in _all() if a["id"] == aid), None)


def list_accounts() -> list[dict]:
    return [
        {
            "id": a["id"],
            "platform": a["platform"],
            "label": a.get("app_kind") or PLATFORM_NAMES[a["platform"]],
            "name": a["name"],
            "added": a["added"],
            "detail": a.get("detail", ""),
        }
        for a in _all()
    ]


def _put(acc: dict):
    with _lock:
        rest = [a for a in _all() if a["id"] != acc["id"]]
        _write("accounts.json", rest + [acc])


def remove(aid: str):
    with _lock:
        _write("accounts.json", [a for a in _all() if a["id"] != aid])


def add_webhook(name: str, url: str, app_kind: str = "Custom Webhook", header_name: str = "", header_value: str = "") -> dict:
    name = (name or "").strip()[:80]
    url = (url or "").strip()[:500]
    if not name:
        raise ValueError("Give this connected app a name.")
    if not re.match(r"^https?://", url, re.I):
        raise ValueError("Webhook URL must start with http:// or https://")
    acc = {
        "id": f"wh_{secrets.token_hex(6)}",
        "platform": "webhook",
        "app_kind": (app_kind or "Webhook").strip()[:40],
        "name": name,
        "url": url,
        "header_name": (header_name or "").strip()[:80],
        "header_value": (header_value or "").strip()[:300],
        "added": time.time(),
        "detail": f"{app_kind or 'Webhook'} -> {url[:48]}",
    }
    _put(acc)
    return acc


def _check(r, what: str):
    if r.status_code >= 400:
        raise RuntimeError(f"{what} failed ({r.status_code}): {r.text[:300]}")
    return r


def _youtube_finish(code: str) -> dict:
    cid, secret = app_keys("google")
    tok = _check(
        httpx.post(
            "https://oauth2.googleapis.com/token",
            data={"code": code, "client_id": cid, "client_secret": secret, "redirect_uri": redirect_for("youtube"), "grant_type": "authorization_code"},
            timeout=30,
        ),
        "Google sign-in",
    ).json()
    if "refresh_token" not in tok:
        raise ValueError("Google did not return a refresh token. Revoke app access and reconnect.")
    ch = _check(
        httpx.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "snippet", "mine": "true"}, headers={"Authorization": f"Bearer {tok['access_token']}"}, timeout=30),
        "Reading YouTube channel",
    ).json()
    if not ch.get("items"):
        raise ValueError("No YouTube channel found on that Google account.")
    item = ch["items"][0]
    acc = {
        "id": f"yt_{item['id']}",
        "platform": "youtube",
        "name": item["snippet"]["title"],
        "added": time.time(),
        "refresh_token": tok["refresh_token"],
        "access_token": tok["access_token"],
        "expires": time.time() + tok.get("expires_in", 3600) - 60,
    }
    _put(acc)
    return acc


def _yt_token(acc: dict) -> str:
    if acc.get("expires", 0) > time.time():
        return acc["access_token"]
    cid, secret = app_keys("google")
    tok = _check(
        httpx.post(
            "https://oauth2.googleapis.com/token",
            data={"client_id": cid, "client_secret": secret, "refresh_token": acc["refresh_token"], "grant_type": "refresh_token"},
            timeout=30,
        ),
        "Refreshing YouTube token",
    ).json()
    acc.update(access_token=tok["access_token"], expires=time.time() + tok.get("expires_in", 3600) - 60)
    _put(acc)
    return acc["access_token"]


def youtube_upload(acc: dict, path: Path, title: str, description: str, tags: list, privacy: str, cover_path: Path = None):
    token = _yt_token(acc)
    meta = {
        "snippet": {"title": re.sub(r"[<>]", "", title)[:100] or "2D Short", "description": re.sub(r"[<>]", "", description)[:4900], "tags": (tags or [])[:15], "categoryId": "28"},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    size = path.stat().st_size
    start = _check(
        httpx.post(
            "https://www.googleapis.com/upload/youtube/v3/videos",
            params={"uploadType": "resumable", "part": "snippet,status"},
            json=meta,
            headers={"Authorization": f"Bearer {token}", "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
            timeout=60,
        ),
        "Starting YouTube upload",
    )
    with path.open("rb") as f:
        done = _check(
            httpx.put(start.headers["Location"], content=f.read(), headers={"Authorization": f"Bearer {token}", "Content-Type": "video/mp4"}, timeout=900),
            "Uploading to YouTube",
        ).json()
    if cover_path and cover_path.exists():
        try:
            httpx.post(
                f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={done['id']}",
                content=cover_path.read_bytes(),
                headers={"Authorization": f"Bearer {token}", "Content-Type": "image/jpeg"},
                timeout=30,
            )
        except Exception:  # noqa: BLE001
            pass
    return done["id"], f"https://www.youtube.com/shorts/{done['id']}"


def youtube_views(acc: dict, ids: list) -> dict:
    out = {}
    for i in range(0, len(ids), 50):
        r = _check(
            httpx.get("https://www.googleapis.com/youtube/v3/videos", params={"part": "statistics", "id": ",".join(ids[i : i + 50])}, headers={"Authorization": f"Bearer {_yt_token(acc)}"}, timeout=30),
            "Reading YouTube views",
        ).json()
        for it in r.get("items", []):
            out[it["id"]] = int(it["statistics"].get("viewCount", 0))
    return out


def _instagram_finish(code: str) -> dict:
    cid, secret = app_keys("instagram")
    short = _check(
        httpx.post(
            "https://api.instagram.com/oauth/access_token",
            data={"client_id": cid, "client_secret": secret, "grant_type": "authorization_code", "redirect_uri": redirect_for("instagram"), "code": code},
            timeout=30,
        ),
        "Instagram sign-in",
    ).json()
    if isinstance(short.get("data"), list) and short["data"]:
        short = short["data"][0]
    long = _check(
        httpx.get(f"{IG}/access_token", params={"grant_type": "ig_exchange_token", "client_secret": secret, "access_token": short["access_token"]}, timeout=30),
        "Exchanging Instagram token",
    ).json()
    me = _check(httpx.get(f"{IG}/me", params={"fields": "user_id,username,account_type"}, headers={"Authorization": f"Bearer {long['access_token']}"}, timeout=30), "Reading Instagram profile").json()
    acc = {
        "id": f"ig_{me['user_id']}",
        "platform": "instagram",
        "name": "@" + me["username"],
        "added": time.time(),
        "user_id": str(me["user_id"]),
        "token": long["access_token"],
        "token_time": time.time(),
        "detail": str(me.get("account_type") or ""),
    }
    _put(acc)
    return acc


def _ig_token(acc: dict) -> str:
    if time.time() - acc.get("token_time", 0) > 7 * 86400:
        try:
            r = _check(httpx.get(f"{IG}/refresh_access_token", params={"grant_type": "ig_refresh_token"}, headers={"Authorization": f"Bearer {acc['token']}"}, timeout=30), "Refreshing Instagram").json()
            acc.update(token=r["access_token"], token_time=time.time())
            _put(acc)
        except Exception:  # noqa: BLE001
            pass
    return acc["token"]


def instagram_upload(acc: dict, path: Path, caption: str, ws_id: str = ""):
    token = _ig_token(acc)
    auth = {"Authorization": f"Bearer {token}"}
    uid = acc["user_id"]
    if config.PUBLIC_URL.startswith("https://") and ws_id:
        box = _check(
            httpx.post(f"{IG}/{uid}/media", data={"media_type": "REELS", "video_url": video_link(ws_id, path.name), "caption": caption[:2200], "share_to_feed": "true"}, headers=auth, timeout=60),
            "Starting Instagram Reel",
        ).json()
    else:
        box = _check(
            httpx.post(f"{IG}/{uid}/media", data={"media_type": "REELS", "upload_type": "resumable", "caption": caption[:2200], "share_to_feed": "true"}, headers=auth, timeout=60),
            "Starting Instagram upload",
        ).json()
        with path.open("rb") as f:
            _check(
                httpx.post(f"{IG_UPLOAD}/{box['id']}", content=f.read(), headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(path.stat().st_size)}, timeout=900),
                "Uploading to Instagram",
            )
    for _ in range(90):
        st = _check(httpx.get(f"{IG}/{box['id']}", params={"fields": "status_code,status"}, headers=auth, timeout=30), "Checking Instagram upload").json()
        if st.get("status_code") in ("FINISHED", "PUBLISHED"):
            break
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram rejected video: {st.get('status', st['status_code'])}")
        time.sleep(6)
    pub = _check(httpx.post(f"{IG}/{uid}/media_publish", data={"creation_id": box["id"]}, headers=auth, timeout=60), "Publishing Instagram Reel").json()
    link = ""
    try:
        link = httpx.get(f"{IG}/{pub['id']}", params={"fields": "permalink"}, headers=auth, timeout=30).json().get("permalink", "")
    except Exception:  # noqa: BLE001
        pass
    return pub["id"], link


def instagram_views(acc: dict, media_id: str):
    r = httpx.get(f"{IG}/{media_id}/insights", params={"metric": "views"}, headers={"Authorization": f"Bearer {_ig_token(acc)}"}, timeout=30)
    if r.status_code != 200:
        return None
    data = r.json().get("data", [])
    return int(data[0]["values"][0]["value"]) if data else None


def _tt_tokens(form: dict) -> dict:
    cid, secret = app_keys("tiktok")
    r = httpx.post(f"{TT}/oauth/token/", data={"client_key": cid, "client_secret": secret, **form}, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"TikTok auth failed: {r.text[:250]}")
    return r.json()


def _tiktok_finish(code: str) -> dict:
    tok = _tt_tokens({"code": code, "grant_type": "authorization_code", "redirect_uri": redirect_for("tiktok")})
    acc = {
        "id": f"tt_{tok['open_id']}",
        "platform": "tiktok",
        "name": "TikTok account",
        "added": time.time(),
        "open_id": tok["open_id"],
        "access_token": tok["access_token"],
        "refresh_token": tok["refresh_token"],
        "expires": time.time() + int(tok.get("expires_in", 7200)) - 120,
    }
    _put(acc)
    return acc


def tiktok_upload(acc: dict, path: Path, caption: str, privacy: str = "public"):
    if acc.get("expires", 0) <= time.time():
        tok = _tt_tokens({"grant_type": "refresh_token", "refresh_token": acc["refresh_token"]})
        acc.update(access_token=tok["access_token"], refresh_token=tok.get("refresh_token", acc["refresh_token"]), expires=time.time() + int(tok.get("expires_in", 7200)) - 120)
        _put(acc)
    token = acc["access_token"]
    size = path.stat().st_size
    r = httpx.post(
        f"{TT}/post/publish/video/init/",
        json={"post_info": {"title": caption[:2200], "privacy_level": "SELF_ONLY" if privacy == "private" else "PUBLIC_TO_EVERYONE"}, "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": size, "total_chunk_count": 1}},
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"},
        timeout=60,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"TikTok init failed: {r.text[:250]}")
    box = r.json().get("data") or {}
    up = httpx.put(box["upload_url"], content=path.read_bytes(), headers={"Content-Type": "video/mp4", "Content-Length": str(size), "Content-Range": f"bytes 0-{size-1}/{size}"}, timeout=900)
    if up.status_code not in (200, 201, 206):
        raise RuntimeError(f"TikTok upload failed: {up.text[:250]}")
    return box.get("publish_id", ""), ""


def webhook_upload(acc: dict, path: Path, title: str, description: str, tags: list, ws_id: str, meta: dict = None):
    headers = {"Content-Type": "application/json"}
    if acc.get("header_name") and acc.get("header_value"):
        headers[acc["header_name"]] = acc["header_value"]
    payload = {
        "event": "video.publish",
        "title": title,
        "description": description,
        "tags": tags or [],
        "workspace_id": ws_id,
        "video_url": video_link(ws_id, path.name),
        "file_name": path.name,
        "file_size_bytes": path.stat().st_size,
        "meta": meta or {},
        "sent_at": time.time(),
    }
    r = httpx.post(acc["url"], json=payload, headers=headers, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"Webhook returned {r.status_code}: {r.text[:200]}")
    return f"wh_{int(time.time())}", acc["url"]
