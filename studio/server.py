"""FastAPI web server for STW 2D Studio."""
import asyncio
import os
import re
import shutil
import subprocess
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from . import accounts, ai, alerts, config, ctx, notices, pipeline, posting, prompts, sysinfo, tts, usage, workspaces

WEB = config.ROOT / "web"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if os.name == "nt":
        loop = asyncio.get_running_loop()
        orig_handler = loop.get_exception_handler()

        def _win_quiet_handler(lp, context):
            exc = context.get("exception")
            msg = str(context.get("message") or "")
            if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)) and (
                "_ProactorBasePipeTransport" in msg or getattr(exc, "winerror", None) in (10053, 10054)
            ):
                return
            if orig_handler:
                orig_handler(lp, context)
            else:
                lp.default_exception_handler(context)

        loop.set_exception_handler(_win_quiet_handler)
    posting.start()
    pipeline.start()
    yield


app = FastAPI(title="STW 2D Studio", lifespan=lifespan)


def _html_page() -> HTMLResponse:
    p = WEB / "index.html"
    return HTMLResponse(p.read_text(encoding="utf-8"))


@app.get("/")
@app.get("/app")
@app.get("/app/{rest:path}")
def spa_root(rest: str = ""):
    return _html_page()


@app.get("/brand/{name}")
def brand_asset(name: str):
    if not re.fullmatch(r"[\w.\-]+\.svg", name):
        raise HTTPException(404)
    p = WEB / "brand" / name
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="image/svg+xml")


@app.get("/healthz")
def healthz():
    return {"ok": True, "ffmpeg": config.has_ffmpeg()}


@app.get("/api/status")
def api_status():
    return {
        "ffmpeg": config.has_ffmpeg(),
        "ai": usage.brief(),
        "styles": workspaces.STYLES,
        "content_modes": workspaces.CONTENT_MODES,
        "voices": tts.KOKORO_VOICES,
        "tts": tts.public_info(),
        "pipe": pipeline.PIPE,
        "connect": {p: accounts.can_connect(p) for p in ("youtube", "instagram", "tiktok")},
        "public_url": config.PUBLIC_URL,
    }


@app.get("/api/sync")
def api_sync(v: int = -1):
    cur = ctx.version()
    sv = sysinfo.brief()
    if v == cur:
        return {"v": cur, "changed": False, "server": sv}
    ws_list = workspaces.all_workspaces()
    for w in ws_list:
        w["runs"] = pipeline.list_runs(w["id"])
        w["log"] = workspaces.read_log(w["id"], 40)
        w["active_run"] = pipeline.active_for(w["id"])
    return {
        "v": cur,
        "changed": True,
        "workspaces": ws_list,
        "videos": pipeline.all_videos(),
        "accounts": accounts.list_accounts(),
        "ai": usage.brief(),
        "server": sv,
        "unread": notices.unread(),
        "overview": posting.overview(),
        "connect": {p: accounts.can_connect(p) for p in ("youtube", "instagram", "tiktok")},
    }


@app.get("/api/server-info")
def api_server_info():
    return sysinfo.snapshot()


@app.get("/api/overview")
def api_overview():
    return posting.overview()


@app.get("/api/usage")
def api_usage():
    names = {w["id"]: w["name"] for w in workspaces.all_workspaces()}
    return usage.summary(names)


@app.get("/api/notifications")
def api_notifications():
    return {"items": notices.list_recent(), "unread": notices.unread()}


@app.post("/api/notifications/read")
def api_notifications_read():
    notices.mark_all_read()
    return {"ok": True}


# ---------------- Workspaces & AI Pipeline ----------------
@app.get("/api/workspaces")
def api_list_workspaces():
    return workspaces.all_workspaces()


@app.post("/api/workspaces")
def api_create_workspace(body: dict = Body(...)):
    try:
        return workspaces.create(body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.put("/api/workspaces/{wid}")
def api_update_workspace(wid: str, body: dict = Body(...)):
    try:
        return workspaces.update(wid, body)
    except KeyError:
        raise HTTPException(404, "Workspace not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/workspaces/{wid}")
def api_delete_workspace(wid: str):
    try:
        workspaces.delete(wid)
        return {"ok": True}
    except KeyError:
        raise HTTPException(404, "Workspace not found")


@app.get("/api/workspaces/{wid}/knowledge")
def api_get_knowledge(wid: str):
    if not workspaces.get(wid):
        raise HTTPException(404, "Workspace not found")
    return {
        "hook_bank": workspaces.read_store(wid, "hook_bank"),
        "content_map": workspaces.read_store(wid, "content_map"),
        "lessons": workspaces.read_store(wid, "lessons"),
    }


@app.put("/api/workspaces/{wid}/knowledge")
def api_put_knowledge(wid: str, body: dict = Body(...)):
    if not workspaces.get(wid):
        raise HTTPException(404, "Workspace not found")
    for key in ("hook_bank", "content_map", "lessons"):
        if key in body and isinstance(body[key], list):
            workspaces.write_store(wid, key, body[key])
    return {"ok": True}


@app.post("/api/workspaces/{wid}/knowledge/refresh")
def api_refresh_knowledge(wid: str, body: dict = Body(default={})):
    try:
        return pipeline.refresh_knowledge(wid, demo=bool(body.get("demo", False)))
    except KeyError:
        raise HTTPException(404, "Workspace not found")
    except RuntimeError as e:
        raise HTTPException(400, str(e))


@app.post("/api/workspaces/{wid}/runs")
def api_start_run(wid: str, body: dict = Body(default={})):
    try:
        return pipeline.start_run(
            wid,
            mode=str(body.get("mode") or "run"),
            custom_topic=str(body.get("custom_topic") or ""),
            demo=bool(body.get("demo", False)),
            content_mode=str(body.get("content_mode") or ""),
            custom_script=str(body.get("custom_script") or ""),
            enhance_script=bool(body.get("enhance_script", True)),
        )
    except KeyError:
        raise HTTPException(404, "Workspace not found")
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/workspaces/{wid}/runs/{rid}/approve")
def api_approve_run(wid: str, rid: str):
    try:
        return pipeline.approve_run(wid, rid)
    except KeyError:
        raise HTTPException(404, "Run not found")
    except RuntimeError as e:
        raise HTTPException(400, str(e))


@app.post("/api/workspaces/{wid}/runs/{rid}/edit")
def api_edit_run(wid: str, rid: str, body: dict = Body(...)):
    note = str(body.get("note") or "").strip()
    if not note:
        raise HTTPException(400, "Describe what to change.")
    try:
        return pipeline.edit_and_rerender(wid, rid, note)
    except KeyError:
        raise HTTPException(404, "Run not found")


@app.put("/api/workspaces/{wid}/runs/{rid}/script")
def api_update_script(wid: str, rid: str, body: dict = Body(...)):
    lines = body.get("lines")
    if not isinstance(lines, list):
        raise HTTPException(400, "Script lines list is required.")
    try:
        return pipeline.update_script(
            wid,
            rid,
            title=str(body.get("title") or ""),
            lines=[str(x) for x in lines],
            rerender=bool(body.get("rerender", True)),
        )
    except KeyError:
        raise HTTPException(404, "Run not found")
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/workspaces/{wid}/runs/{rid}/resume")
def api_resume_run(wid: str, rid: str):
    try:
        run = pipeline.get_run(wid, rid)
        if not run:
            raise KeyError(rid)
        return pipeline.start_run(wid, mode=run.get("mode", "run"), demo=bool(run.get("demo")), run_id=rid)
    except KeyError:
        raise HTTPException(404, "Run not found")
    except RuntimeError as e:
        raise HTTPException(400, str(e))


# ---------------- Videos & Media ----------------
@app.get("/api/videos")
def api_videos():
    return pipeline.all_videos()


@app.delete("/api/videos/{wid}/{vid}")
def api_delete_video(wid: str, vid: str):
    pipeline.delete_video(wid, vid)
    return {"ok": True}


@app.get("/media/{wid}/{vid}/{kind}")
def media_serve(wid: str, vid: str, kind: str, download: int = 0):
    v = pipeline.get_video(wid, vid)
    r = pipeline.get_run(wid, vid)
    src = v or r
    if not src:
        raise HTTPException(404)
    key_map = {"video.mp4": "video_path", "sheet.jpg": "sheet_path", "cover.jpg": "cover_path"}
    if kind not in key_map:
        raise HTTPException(404)
    p = Path(src.get(key_map[kind]) or "")
    if not p.exists():
        raise HTTPException(404)
    headers = {"Content-Disposition": f'attachment; filename="{p.name}"'} if download else {}
    return FileResponse(p, headers=headers)


@app.get("/pub/{token}.mp4")
def pub_video(token: str):
    got = accounts.read_video_link(token)
    if not got:
        raise HTTPException(404)
    _uid, ws_id, name = got
    vdir = workspaces.root(ws_id) / "videos"
    matches = list(vdir.glob(f"*/{name}"))
    if not matches:
        raise HTTPException(404)
    return FileResponse(matches[0], media_type="video/mp4")


# ---------------- Post Queue & IST Reschedule ----------------
def _parse_schedule_time(val) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s:
        return None
    if s.replace(".", "", 1).isdigit():
        return float(s)
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=config.IST)
    return dt.timestamp()


@app.post("/api/posts")
def api_add_posts(body: dict = Body(...)):
    wid = str(body.get("workspace") or "")
    vid_id = str(body.get("video_id") or "")
    vid = pipeline.get_video(wid, vid_id)
    if not vid:
        raise HTTPException(404, "Video not found")
    schedule_at = body.get("schedule_at") or body.get("due_at")
    due_at = None
    if schedule_at is not None:
        due_at = _parse_schedule_time(schedule_at)
        if due_at is not None and due_at <= time.time():
            raise HTTPException(400, "Scheduled time must be in the future (IST).")
    accs = [str(a) for a in (body.get("accounts") or [])][:20]
    made = posting.enqueue(wid, vid, accs, now=bool(body.get("now")), due_at=due_at)
    if not made:
        raise HTTPException(400, "Pick at least one connected app that does not already have this video queued.")
    return {"queued": len(made)}


@app.post("/api/posts/{pid}/{action}")
def api_post_action(pid: str, action: str, body: dict = Body(default={})):
    try:
        if action == "cancel":
            posting.cancel(pid)
        elif action == "retry":
            posting.retry(pid)
        elif action == "reschedule":
            sched = body.get("schedule_at") or body.get("due_at")
            if sched is None:
                raise ValueError("Scheduled date and time is required.")
            posting.reschedule(pid, _parse_schedule_time(sched))
        else:
            raise HTTPException(404)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/pause")
def api_pause(body: dict = Body(...)):
    s = accounts.save_settings({"paused": bool(body.get("paused"))})
    return {"paused": s["paused"]}


# ---------------- AI Settings ----------------
@app.get("/api/ai")
def api_get_ai():
    return ai.public_info()


@app.put("/api/ai")
def api_put_ai(body: dict = Body(...)):
    try:
        return ai.save_settings(
            str(body.get("provider") or "gemini"),
            str(body.get("key") or ""),
            str(body.get("models") or ""),
            str(body.get("base_url") or ""),
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/ai/test")
def api_test_ai():
    try:
        return ai.test_connection()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))


@app.post("/api/ai/models")
def api_ai_models(body: dict = Body(default={})):
    try:
        return {"models": ai.list_remote_models(body.get("provider"), body.get("key", ""), body.get("base_url", ""))}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))


# ---------------- Voiceover / TTS Settings ----------------
@app.get("/api/tts")
def api_get_tts():
    return tts.public_info()


@app.put("/api/tts")
def api_put_tts(body: dict = Body(...)):
    return tts.save_settings(
        url=str(body.get("url") or "https://stwdevloper-texttospeech.hf.space"),
        api_key=str(body.get("api_key") or ""),
        voice=str(body.get("voice") or "am_adam"),
        speed=float(body.get("speed") or 1.0),
        lang=str(body.get("lang") or "auto"),
        enabled=bool(body.get("enabled", True)),
    )


@app.post("/api/tts/test")
def api_test_tts():
    try:
        return tts.test_connection()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))


# ---------------- Connected Apps, Webhooks & Alerts ----------------
@app.get("/api/accounts")
def api_accounts():
    return accounts.list_accounts()


@app.delete("/api/accounts/{aid}")
def api_delete_account(aid: str):
    accounts.remove(aid)
    return {"ok": True}


@app.post("/api/webhooks")
def api_add_webhook(body: dict = Body(...)):
    try:
        return accounts.add_webhook(
            str(body.get("name") or ""),
            str(body.get("url") or ""),
            str(body.get("app_kind") or "Custom Webhook"),
            str(body.get("header_name") or ""),
            str(body.get("header_value") or ""),
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/apps")
def api_apps():
    return accounts.apps_public()


@app.put("/api/apps")
def api_save_app(body: dict = Body(...)):
    try:
        return accounts.save_app(str(body.get("platform") or ""), body.get("client_id"), body.get("client_secret"))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/oauth/{platform}/start")
def oauth_start(platform: str):
    try:
        return RedirectResponse(accounts.connect_url(platform), 303)
    except ValueError as e:
        return RedirectResponse(f"/app/settings/apps?connect_error={e}", 303)


@app.get("/oauth/{platform}/callback")
def oauth_callback(platform: str, code: str = "", state: str = "", error: str = ""):
    if error:
        return RedirectResponse(f"/app/settings/apps?connect_error={error}", 303)
    try:
        acc = accounts.connect_finish(platform, code, state)
        return RedirectResponse(f"/app/settings/apps?connected={platform}&name={acc['name']}", 303)
    except Exception as e:  # noqa: BLE001
        return RedirectResponse(f"/app/settings/apps?connect_error={e}", 303)


@app.get("/api/alerts")
def api_get_alerts():
    return accounts.public_settings()


@app.put("/api/alerts")
def api_put_alerts(body: dict = Body(...)):
    try:
        accounts.save_settings(body)
        return accounts.public_settings()
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/alerts/test")
def api_test_alerts():
    if not alerts.configured():
        raise HTTPException(400, "Save a Discord webhook or Telegram bot details first.")
    probs = alerts.send("Test message from STW 2D Studio: your notifications are working.")
    if probs:
        raise HTTPException(400, "; ".join(probs))
    return {"ok": True}


@app.post("/api/alerts/telegram-id")
def api_telegram_id(body: dict = Body(default={})):
    tok = str(body.get("token") or accounts.settings().get("telegram_token") or "").strip()
    if not tok:
        raise HTTPException(400, "Paste your Telegram bot token first.")
    try:
        return {"chat_id": alerts.fetch_telegram_chat_id(tok)}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))


# ---------------- Prompts & Storage ----------------
@app.get("/api/prompts")
def api_get_prompts():
    return prompts.all_prompts()


@app.put("/api/prompts/{name}")
def api_put_prompt(name: str, body: dict = Body(...)):
    try:
        prompts.save(name, str(body.get("content") or ""))
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/prompts/{name}")
def api_reset_prompt(name: str):
    try:
        prompts.reset(name)
        return {"ok": True, "content": prompts.get(name)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/storage")
def api_storage():
    total, used, free = shutil.disk_usage(config.DATA_DIR)
    folder_bytes = sum(f.stat().st_size for f in config.DATA_DIR.rglob("*") if f.is_file())
    return {
        "path": str(config.DATA_DIR),
        "used_gb": round(folder_bytes / 1e9, 3),
        "free_gb": round(free / 1e9, 2),
        "total_gb": round(total / 1e9, 2),
        "drive": str(config.DATA_DIR.drive or config.DATA_DIR),
    }


@app.post("/api/storage/open")
def api_storage_open():
    if os.name == "nt":
        os.startfile(str(config.DATA_DIR))
    elif shutil.which("open"):
        subprocess.Popen(["open", str(config.DATA_DIR)])
    return {"ok": True}


import time  # noqa: E402
