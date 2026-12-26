"""Discord & Telegram notifications plus Telegram inline Approve/Edit gate (inspired by BitsLogic + STW Cut)."""
import json
import threading
import time
from pathlib import Path

import httpx

from . import accounts, ctx, notices

_tg_offset = 0
_tg_lock = threading.Lock()


def configured() -> bool:
    s = accounts.settings()
    return bool(s["discord_webhook"] or (s["telegram_token"] and s["telegram_chat"]))


def has_telegram() -> bool:
    s = accounts.settings()
    return bool(s["telegram_token"] and s["telegram_chat"])


def send(text: str) -> list[str]:
    s = accounts.settings()
    problems = []
    if s["discord_webhook"]:
        try:
            r = httpx.post(s["discord_webhook"], json={"content": text[:1900], "allowed_mentions": {"parse": []}}, timeout=15)
            if r.status_code >= 400:
                problems.append(f"Discord returned {r.status_code}")
        except Exception as e:  # noqa: BLE001
            problems.append(f"Discord: {str(e)[:80]}")
    if s["telegram_token"] and s["telegram_chat"]:
        try:
            r = httpx.post(
                f"https://api.telegram.org/bot{s['telegram_token']}/sendMessage",
                json={"chat_id": s["telegram_chat"], "text": text[:3900]},
                timeout=15,
            )
            if r.status_code >= 400:
                problems.append(f"Telegram returned {r.status_code}")
        except Exception:  # noqa: BLE001
            problems.append("Telegram: could not connect")
    return problems


def notify(text: str, kind: str = "info", link: str = ""):
    try:
        notices.add(ctx.uid(), kind, text[:1].upper() + text[1:160], "", link)
    except Exception:  # noqa: BLE001
        pass
    if configured():
        threading.Thread(target=ctx.bind(send), args=("STW 2D Studio: " + text,), daemon=True).start()


def send_approval(run_key: str, text: str, video_path: Path = None, cover_path: Path = None):
    """Send 2D animation video/cover to Telegram with Approve / Edit buttons."""
    if not has_telegram():
        return
    s = accounts.settings()
    tok, chat = s["telegram_token"], s["telegram_chat"]
    keyboard = json.dumps({"inline_keyboard": [[{"text": "✅ Approve & Schedule", "callback_data": f"ok:{run_key}"}, {"text": "✏️ Edit", "callback_data": f"edit:{run_key}"}]]})
    base = f"https://api.telegram.org/bot{tok}"
    try:
        if video_path and video_path.exists() and video_path.stat().st_size < 49_000_000:
            with video_path.open("rb") as f:
                httpx.post(f"{base}/sendVideo", data={"chat_id": chat, "caption": text[:1000], "reply_markup": keyboard}, files={"video": (video_path.name, f, "video/mp4")}, timeout=60)
        elif cover_path and cover_path.exists():
            with cover_path.open("rb") as f:
                httpx.post(f"{base}/sendPhoto", data={"chat_id": chat, "caption": text[:1000], "reply_markup": keyboard}, files={"photo": (cover_path.name, f, "image/jpeg")}, timeout=30)
        else:
            httpx.post(f"{base}/sendMessage", json={"chat_id": chat, "text": text[:3900], "reply_markup": json.loads(keyboard)}, timeout=20)
    except Exception:  # noqa: BLE001
        pass


def poll_telegram_verdicts() -> list[tuple[str, str]]:
    """Return list of (run_key, 'ok' | 'edit:<note>') from Telegram callback queries / text replies."""
    global _tg_offset
    if not has_telegram():
        return []
    s = accounts.settings()
    tok, chat = s["telegram_token"], str(s["telegram_chat"])
    out = []
    with _tg_lock:
        try:
            r = httpx.get(f"https://api.telegram.org/bot{tok}/getUpdates", params={"offset": _tg_offset, "timeout": 0}, timeout=10)
            if r.status_code != 200:
                return []
            for u in r.json().get("result", []):
                _tg_offset = max(_tg_offset, u["update_id"] + 1)
                cq = u.get("callback_query")
                if cq and cq.get("data"):
                    data = cq["data"]
                    if data.startswith("ok:"):
                        out.append((data[3:], "ok"))
                        httpx.post(f"https://api.telegram.org/bot{tok}/answerCallbackQuery", json={"callback_query_id": cq["id"], "text": "Approved!"}, timeout=10)
                    elif data.startswith("edit:"):
                        httpx.post(f"https://api.telegram.org/bot{tok}/answerCallbackQuery", json={"callback_query_id": cq["id"]}, timeout=10)
                        send("Reply with the edit instructions (include #run_id or we apply to the latest waiting video).")
                msg = u.get("message")
                if msg and str(msg.get("chat", {}).get("id")) == chat and msg.get("text") and not msg["text"].startswith("/"):
                    out.append(("LATEST", "edit:" + msg["text"].strip()))
        except Exception:  # noqa: BLE001
            pass
    return out


def fetch_telegram_chat_id(token: str) -> str:
    r = httpx.get(f"https://api.telegram.org/bot{token.strip()}/getUpdates", timeout=15)
    r.raise_for_status()
    ids = [str(u["message"]["chat"]["id"]) for u in r.json().get("result", []) if u.get("message", {}).get("chat", {}).get("id")]
    if not ids:
        raise ValueError("Send any message to your bot on Telegram first, then click Detect Chat ID again.")
    return ids[-1]
