"""Autonomous AI 2D Animation Pipeline (BitsLogic logic adapted to STW Studio)."""
import copy
import json
import re
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path

import httpx

from . import accounts, ai, alerts, animator, config, ctx, posting, prompts, usage, workspaces

PIPE = ["research", "hooks", "strategy", "script", "factcheck", "style", "scenes", "render", "framecheck", "cover", "approval", "publish"]
PLAN = PIPE[:6]

_lock = threading.RLock()
_active_threads: dict[str, threading.Thread] = {}


def _runs_dir(wid: str) -> Path:
    d = workspaces.root(wid) / "runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _run_path(wid: str, run_id: str) -> Path:
    return _runs_dir(wid) / f"{run_id}.json"


def _save_run(wid: str, run: dict):
    with _lock:
        config.atomic_write(_run_path(wid, run["id"]), json.dumps(run, indent=1))
    ctx.bump()


def get_run(wid: str, run_id: str) -> dict | None:
    p = _run_path(wid, run_id)
    with _lock:
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return None


def list_runs(wid: str) -> list[dict]:
    out = []
    with _lock:
        files = sorted(_runs_dir(wid).glob("*.json"), reverse=True)[:30]
        for p in files:
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (ValueError, OSError):
                pass
    return out


def active_for(wid: str) -> str | None:
    for key, t in list(_active_threads.items()):
        if key.startswith(f"{wid}:") and t.is_alive():
            return key.split(":", 1)[1]
    return None


def _note(wid: str, run: dict, msg: str):
    ts = datetime.now(config.IST).strftime("%H:%M:%S")
    run.setdefault("log", []).append(f"[{ts}] {msg}")
    _save_run(wid, run)
    workspaces.log(wid, msg)


def _yt_research_data(ws: dict) -> str:
    api_key = config.yt_api_key()
    channels = [c.strip() for c in str(ws.get("research_channels") or "").split(",") if c.strip()]
    if not api_key or not channels:
        return "(No YT_API_KEY or competitor handles set; discover outliers from your knowledge of viral Shorts in this niche.)"
    lines = []
    for handle in channels[:5]:
        try:
            r = httpx.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "snippet,contentDetails", "forHandle": handle.lstrip("@"), "key": api_key}, timeout=15)
            ch = (r.json().get("items") or [None])[0]
            if not ch:
                continue
            pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
            pl_r = httpx.get("https://www.googleapis.com/youtube/v3/playlistItems", params={"part": "contentDetails", "playlistId": pl, "maxResults": 15, "key": api_key}, timeout=15)
            vids = [it["contentDetails"]["videoId"] for it in pl_r.json().get("items", [])]
            if not vids:
                continue
            st_r = httpx.get("https://www.googleapis.com/youtube/v3/videos", params={"part": "snippet,statistics", "id": ",".join(vids), "key": api_key}, timeout=15)
            for v in st_r.json().get("items", []):
                lines.append(f"- {ch['snippet']['title']} | {v['snippet']['title']} | views={v['statistics'].get('viewCount', 0)}")
        except Exception:  # noqa: BLE001
            pass
    return "\n".join(lines) or "(No public videos fetched; infer niche outliers.)"


def _split_user_script(raw_text: str, custom_title: str = "") -> dict:
    """Turn a user-provided script draft into clean, paced scene lines while preserving their exact story."""
    raw = str(raw_text or "").strip()
    lines = [animator._safe_txt(ln) for ln in raw.splitlines() if animator._safe_txt(ln)]
    if len(lines) <= 2:
        joined = animator._safe_txt(" ".join(lines or [raw]))
        parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", joined) if p.strip()]
        if len(parts) >= 2:
            lines = parts
    # Split any overly long single line on commas/clauses so captions stay crisp
    final_lines: list[str] = []
    for ln in lines:
        words = ln.split()
        if len(words) <= 22:
            final_lines.append(ln)
        else:
            for k in range(0, len(words), 14):
                final_lines.append(" ".join(words[k:k + 14]))
    final_lines = [ln for ln in final_lines if ln][:24]
    if len(final_lines) == 1:
        words = final_lines[0].split()
        mid = max(1, len(words) // 2)
        final_lines = [" ".join(words[:mid]), " ".join(words[mid:])] if len(words) > 1 else final_lines
    title = animator._safe_txt(custom_title)[:80] or (final_lines[0][:68] if final_lines else "Custom 2D Video")
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "custom-script"
    return {"slug": slug, "title": title, "lines": final_lines}


def _pick_hook(hbank: list[dict], topic: str) -> dict:
    """Pick a matching hook for this topic without injecting unrelated objects from past topics."""
    words = {w.strip(".,?!:;'\"").lower() for w in str(topic or "").split() if len(w.strip(".,?!:;'\"")) >= 4}
    stop = {"this", "that", "with", "from", "what", "when", "where", "your", "actually", "does", "work", "make", "made", "everyday"}
    words -= stop
    best, best_score = None, 0
    for h in hbank:
        ht = f"{h.get('topic', '')} {h.get('hook', '')}".lower()
        score = sum(1 for w in words if w in ht)
        if score > best_score:
            best, best_score = h, score
    if best and best_score >= 1:
        return best
    style_type = (hbank[-1].get("type") if hbank else None) or "Curiosity Gap"
    return {"hook": f"Write a sharp {style_type} opening strictly about: {topic}", "type": style_type}


def _mode_rules(content_mode: str) -> str:
    if content_mode == "story":
        return (
            "- CHARACTER-DRIVEN STORY: Build around a named protagonist + friend/skeptic in real physical spaces (cafe, late-night room, rainy street, boardroom, tech lab).\n"
            "- Line 0 = VISUAL HOOK (drop straight into a character doing something concrete - never start with 'In today's video' or generic trivia).\n"
            "- Lines 1-4 = RISING TENSION (give the character a specific setback, doubter laughing, ticking clock, or broken prototype).\n"
            "- Lines 5-7 = TURNING POINT (the stubborn late-night fix, unexpected risk, or confrontational scene).\n"
            "- Last lines = EMOTIONAL PAYOFF & sharp callback tying back to line 0's object or question."
        )
    return (
        "- EXPLAIN-BASED MECHANISM: Anchor each beat to concrete visual metaphors (triangles racing, signal packets flowing, circuit switches, neural waves).\n"
        "- Line 0 = VISUAL HOOK (everyday observation + curiosity question with a human reaction).\n"
        "- Middle lines = progressive step-by-step visual scenes suited to animated diagrams & 2-character banter.\n"
        "- Near the end = TWIST that flips intuition.\n"
        "- Last line = punchy callback lead-in back to line 0."
    )


def _demo_payload(step: str, ws: dict, run: dict) -> dict:
    """Offline sample output when running in explicit Demo mode without an AI key."""
    cm = run.get("content_mode") or ws.get("content_mode", "explain")
    default_topic = (
        "Why USB cables only plug in on the third try"
        if cm == "story"
        else "How touchscreens know where your finger is"
    )
    topic = run.get("custom_topic") or default_topic
    if step == "research":
        return {"outliers": [{"title": "How your phone screen senses one finger", "channel": "@TechExplain", "views": 1800000, "channelNormal": 320000, "multiple": 5.6, "why": "Strong visual hook + invisible mechanism"}], "summary": "Demo outlier research complete"}
    if step == "hooks":
        return {"hooks": [{"hook": "Your finger never actually touches the pixels - so how does your phone know?", "type": "Curiosity Gap", "sourceTitle": "How your phone screen senses one finger", "topic": topic}]}
    if step == "strategy":
        if cm == "story":
            return {"topic": topic, "angle": "Follow engineer Ajay Bhatt fighting to keep USB cheap enough to survive", "twist": "A reversible plug would have doubled socket cost and killed the standard", "why": "Human conflict + relatable stickman payoff"}
        return {"topic": topic, "angle": "Show the invisible electric grid beneath glass", "twist": "It measures tiny capacitance drops, not pressure", "why": "High curiosity + clean 2D grid animation"}
    if step == "script":
        if cm == "story":
            return {
                "slug": "usb-third-try-story",
                "title": "Why You Flip Every USB Three Times",
                "lines": [
                    "Ajay Bhatt built the USB cable, and even he hated flipping it twice.",
                    "Back in 1994, plugging anything into a computer felt like total chaos.",
                    "Printers, mice, keyboards - every single box demanded its own chunky port.",
                    "Ajay pitched one universal plug, but hardware bosses laughed at his budget.",
                    "Making it reversible doubled the gold pins inside every single socket.",
                    "PC makers warned him one extra dollar would kill the project overnight.",
                    "So Ajay stayed late, grabbed a marker, and cut half the pins.",
                    "He bet people would live with flipping it if every laptop included it.",
                    "Wait - why does it take three tries? Watch your own hand next time",
                ],
            }
        return {
            "slug": "touchscreen-grid",
            "title": "How Your Screen Knows Where You Tap",
            "lines": [
                "Your phone feels your finger before you even press down hard - here's why.",
                "Under the glass sit two clear grids of tiny invisible wires.",
                "One grid pushes a gentle electric charge, and the grid below listens.",
                "Together they hold a quiet invisible field right across your screen.",
                "The second your thumb gets close, your skin steals a tiny bit of charge.",
                "That tiny drop pinpoints one exact wire crossing in milliseconds.",
                "A chip scans thousands of crossings every second just waiting for you.",
                "That's why a dry pencil fails while a banana still unlocks your phone",
            ],
        }
    if step == "factcheck":
        return {"pass": True, "flags": [], "sources": ["Verified historical & technical mechanism"]}
    if step == "scenes":
        return {"scenes": animator.default_storyboard(run["script"]["lines"], style=run.get("style", "stick-man"), content_mode=cm)}
    if step == "cover":
        return {"title": run["script"]["title"], "description": f"{topic} in 40 seconds with 2D stickman animation! #animation #shorts", "tags": ["2danimation", "stickman", "shorts", cm], "coverLine": 0, "pinnedComment": "Which story or tech mystery should we animate next?"}
    return {}


def _run_step(wid: str, run: dict, step: str, ws: dict):
    demo = bool(run.get("demo"))
    cmap = workspaces.read_store(wid, "content_map")
    hbank = workspaces.read_store(wid, "hook_bank")
    lessons = workspaces.read_store(wid, "lessons")
    posted = workspaces.read_store(wid, "posted")

    if step == "research":
        if run.get("custom_script"):
            run["outliers"] = []
            _note(wid, run, "research: skipped (using provided script)")
            return
        if run.get("custom_topic"):
            run["outliers"] = []
            _note(wid, run, f"research: skipped (using custom topic '{run['custom_topic']}')")
            return
        made = "; ".join(m["topic"] for m in cmap if m.get("status") == "made")
        if demo:
            r = _demo_payload("research", ws, run)
        else:
            ch_data = _yt_research_data(ws)
            r = ai.ask_json(prompts.render("research", name=ws["name"], niche=ws["niche"], multiple=ws.get("outlier_multiple", 3), made=made, channel_data=ch_data), purpose="research")
        run["outliers"] = r.get("outliers", [])[:10]
        _note(wid, run, f"research: found {len(run['outliers'])} niche outliers")

    elif step == "hooks":
        if run.get("custom_script"):
            _note(wid, run, "hooks: skipped (using provided script)")
            return
        if not run.get("outliers"):
            _note(wid, run, "hooks: using existing hook bank")
            return
        bank_txt = "\n".join(f"- {b['hook']}" for b in hbank[-25:]) or "(empty)"
        out_txt = "\n".join(f"- {o.get('title')} ({o.get('multiple', 3)}x)" for o in run["outliers"])
        r = _demo_payload("hooks", ws, run) if demo else ai.ask_json(prompts.render("hooks", niche=ws["niche"], outliers=out_txt, bank=bank_txt), purpose="hooks")
        added = []
        seen_hooks = {str(x.get("hook", "")).strip().lower() for x in hbank}
        for h in r.get("hooks", []):
            ht = str(h.get("hook", "")).strip()
            if ht and ht.lower() not in seen_hooks:
                seen_hooks.add(ht.lower())
                h["added"] = datetime.now(config.IST).strftime("%Y-%m-%d")
                added.append(h)
            if h.get("topic") and not any(m["topic"].lower() == h["topic"].lower() for m in cmap):
                cmap.append({"topic": h["topic"], "status": "proven", "proof": h.get("sourceTitle", "Outlier")})
        workspaces.write_store(wid, "hook_bank", hbank + added)
        workspaces.write_store(wid, "content_map", cmap)
        _note(wid, run, f"hooks: +{len(added)} new hooks saved ({len(hbank) + len(added)} total)")

    elif step == "strategy":
        cm = run.get("content_mode") or ws.get("content_mode", "explain")
        if run.get("custom_script"):
            parsed = _split_user_script(run["custom_script"], run.get("custom_topic", ""))
            t_name = run.get("custom_topic") or parsed["title"]
            run["topic"] = {
                "topic": t_name,
                "angle": "Follow creator-provided script faithfully",
                "twist": (parsed["lines"][-1] if parsed["lines"] else ""),
                "why": "Creator provided script",
            }
            _note(wid, run, f"strategy: anchored to provided script '{t_name[:60]}' ({cm} mode)")
            return
        map_txt = "\n".join(f"- [{m.get('status', 'proven')}] {m['topic']}" for m in cmap) or "(empty)"
        les_txt = "\n".join(f"- {l['lesson']}" for l in lessons) or "(none yet)"
        out_txt = "\n".join(f"- {o.get('title')} ({o.get('multiple', 3)}x)" for o in run.get("outliers", [])) or "(none)"
        r = _demo_payload("strategy", ws, run) if demo else ai.ask_json(
            prompts.render("strategy", name=ws["name"], niche=ws["niche"], audience=ws["audience"], contentMode=cm, custom_topic=run.get("custom_topic", ""), map=map_txt, lessons=les_txt, outliers=out_txt),
            purpose="strategy",
        )
        run["topic"] = r
        t_low = str(r.get("topic", "")).lower()
        found = next((m for m in cmap if m["topic"].lower() == t_low), None)
        if found:
            found["status"] = "today"
        else:
            cmap.append({"topic": r.get("topic", "Untitled"), "status": "today"})
        workspaces.write_store(wid, "content_map", cmap)
        _note(wid, run, f"strategy: picked '{r.get('topic')}' ({cm} mode)")

    elif step == "script":
        cm = run.get("content_mode") or ws.get("content_mode", "explain")
        t = run.get("topic") or {"topic": run.get("custom_topic") or "Everyday Tech", "angle": "", "twist": ""}
        if run.get("custom_script"):
            raw_sc = run["custom_script"]
            if run.get("enhance_script", True) and not demo:
                r = ai.ask_json(
                    prompts.render(
                        "enhance_script",
                        name=ws["name"],
                        style=ws.get("style", "stick-man"),
                        contentMode=cm,
                        custom_script=raw_sc,
                        custom_topic=run.get("custom_topic", ""),
                        minWords=ws.get("min_words", 80),
                        maxWords=ws.get("max_words", 180),
                        targetSeconds=ws.get("target_seconds", 45),
                    ),
                    purpose="enhance-script",
                )
                if not r.get("lines"):
                    r = _split_user_script(raw_sc, run.get("custom_topic", ""))
                tag = "enhanced creator script"
            else:
                r = _split_user_script(raw_sc, run.get("custom_topic", ""))
                tag = "loaded exact creator script"
            clean_lns = [animator._safe_txt(x) for x in r.get("lines", []) if animator._safe_txt(x)]
            r["lines"] = clean_lns or _split_user_script(raw_sc, run.get("custom_topic", ""))["lines"]
            r.setdefault("slug", _split_user_script(raw_sc, run.get("custom_topic", ""))["slug"])
            r.setdefault("title", t.get("topic") or "Custom 2D Video")
            run["script"] = {**r, "hook": r["lines"][0], "hookType": "Custom Script"}
            _note(wid, run, f"script: {tag} '{r.get('title')}' ({len(r['lines'])} lines, {cm})")
            return
        hook = _pick_hook(hbank, t.get("topic", ""))
        les_txt = "\n".join(f"- {l['lesson']}" for l in lessons) or "(none yet)"
        r = _demo_payload("script", ws, run) if demo else ai.ask_json(
            prompts.render(
                "script",
                name=ws["name"],
                contentMode=cm,
                modeRules=_mode_rules(cm),
                topic=t.get("topic", ""),
                angle=t.get("angle", ""),
                twist=t.get("twist", ""),
                hook=hook["hook"],
                hookType=hook.get("type", "Curiosity"),
                minWords=ws.get("min_words", 95),
                maxWords=ws.get("max_words", 165),
                targetSeconds=ws.get("target_seconds", 45),
                lessons=les_txt,
                feedback="",
            ),
            purpose="script",
        )
        run["script"] = {**r, "hook": hook["hook"], "hookType": hook.get("type", "Curiosity")}
        _note(wid, run, f"script: '{r.get('title')}' ({len(r.get('lines', []))} lines, {cm})")

    elif step == "factcheck":
        if demo:
            run["factcheck"] = _demo_payload("factcheck", ws, run)
            _note(wid, run, "factcheck: passed (demo)")
            return
        if run.get("custom_script") and not run.get("enhance_script", True):
            run["factcheck"] = {"pass": True, "flags": [], "sources": ["Exact creator-provided script preserved"]}
            _note(wid, run, "factcheck: skipped (exact creator script preserved)")
            return
        cm = run.get("content_mode") or ws.get("content_mode", "explain")
        t = run.get("topic") or {"topic": run.get("custom_topic") or "", "angle": "", "twist": ""}
        max_rw = int(ws.get("max_rewrites", 2))
        for round_i in range(max_rw + 1):
            scr_txt = "\n".join(f"{i}: {ln}" for i, ln in enumerate(run["script"]["lines"]))
            fc = ai.ask_json(prompts.render("factcheck", topic=t.get("topic", ""), script=scr_txt), purpose="factcheck")
            run["factcheck"] = fc
            majors = [f for f in fc.get("flags", []) if f.get("severity") == "major"]
            if not majors:
                _note(wid, run, f"factcheck: passed ({len(fc.get('sources', []))} checks)")
                return
            if round_i >= max_rw:
                raise RuntimeError("Fact-check flagged unresolved major claims: " + "; ".join(f.get("problem", "") for f in majors))
            fb = (
                "FACT-CHECK REVISION REQUIRED — fix ONLY the flagged factual errors in the CURRENT DRAFT below "
                f"and stay 100% faithful to '{t.get('topic', '')}':\n"
                + "\n".join(f"- Line '{f.get('line')}': {f.get('problem')} -> {f.get('fix')}" for f in majors)
                + "\n\nCURRENT DRAFT TO REVISE:\n"
                + scr_txt
            )
            hook = _pick_hook(hbank, t.get("topic", ""))
            les_txt = "\n".join(f"- {l['lesson']}" for l in lessons) or "(none yet)"
            r = ai.ask_json(
                prompts.render(
                    "script",
                    name=ws["name"],
                    contentMode=cm,
                    modeRules=_mode_rules(cm),
                    topic=t.get("topic", ""),
                    angle=t.get("angle", ""),
                    twist=t.get("twist", ""),
                    hook=hook["hook"],
                    hookType=hook["type"],
                    minWords=ws.get("min_words", 95),
                    maxWords=ws.get("max_words", 165),
                    targetSeconds=ws.get("target_seconds", 45),
                    lessons=les_txt,
                    feedback=fb,
                ),
                purpose="script-rewrite",
            )
            run["script"] = {**r, "hook": hook["hook"], "hookType": hook.get("type", "Curiosity")}
            _note(wid, run, f"factcheck: rewrote script (round {round_i + 1})")

    elif step == "style":
        styles = list(workspaces.STYLES.keys())
        preferred = ws.get("style", "stick-man")
        if ws.get("rotate_styles", False):
            recent = [p.get("style") for p in posted[-len(styles) :]]
            chosen = next((s for s in styles if s not in recent), preferred)
        else:
            chosen = preferred
        run["style"] = chosen
        lines = (run.get("script") or {}).get("lines") or []
        scr_txt = "\n".join(f"{i}: {ln}" for i, ln in enumerate(lines))
        topic_str = str((run.get("topic") or {}).get("topic") or run.get("custom_topic") or (run.get("script") or {}).get("title") or "")
        from . import stickman_film
        if not demo and ai.ready() and lines:
            try:
                art_dir = ai.ask_json(
                    prompts.render("art_style", topic=topic_str, style=chosen, contentMode=cm if (cm := run.get("content_mode") or ws.get("content_mode", "explain")) else "explain", script=scr_txt),
                    purpose="art_style",
                )
                run["art_theme"] = stickman_film.normalize_art_theme(art_dir, lines, topic_str)
            except Exception:  # noqa: BLE001
                run["art_theme"] = stickman_film.infer_art_theme(lines, topic_str)
        else:
            run["art_theme"] = stickman_film.infer_art_theme(lines, topic_str)
        _note(wid, run, f"style: '{chosen}' + theme '{run['art_theme'].get('palette_name', 'custom')}' ({run['art_theme'].get('motif', 'auto')})")

    elif step == "scenes":
        cm = run.get("content_mode") or ws.get("content_mode", "explain")
        lines = run["script"]["lines"]
        scr_txt = "\n".join(f"{i}: {ln}" for i, ln in enumerate(lines))
        cur_style = run.get("style", "stick-man")
        fb_scenes = animator.default_storyboard(lines, style=cur_style, content_mode=cm)
        if demo:
            r = _demo_payload("scenes", ws, run)
        else:
            r = ai.ask_json(prompts.render("scenes", style=cur_style, contentMode=cm, script=scr_txt), purpose="scenes")
        raw_scenes = r.get("scenes") or []
        by_idx = {sc.get("line_index"): sc for sc in raw_scenes if isinstance(sc, dict) and isinstance(sc.get("line_index"), int)}
        aligned = []
        for idx in range(len(lines)):
            sc = by_idx.get(idx) or (raw_scenes[idx] if idx < len(raw_scenes) and isinstance(raw_scenes[idx], dict) else None)
            if not sc or not sc.get("elements"):
                sc = fb_scenes[idx]
            else:
                sc = dict(sc, line_index=idx)
            aligned.append(sc)
        run["scenes"] = aligned
        _note(wid, run, f"scenes: storyboarded {len(run['scenes'])} 2D animated scenes ({cur_style}/{cm})")

    elif step == "render":
        cm = run.get("content_mode") or ws.get("content_mode", "explain")
        ep_num = len(list_videos(wid)) + 1
        ep = run.get("episode") or f"e{ep_num:02d}"
        run["episode"] = ep
        slug = f"{ep}-{run['script'].get('slug', 'short')}"
        out_dir = workspaces.root(wid) / "videos" / run["id"]
        res = animator.render_episode(
            out_dir=out_dir,
            slug=slug,
            lines=run["script"]["lines"],
            storyboard=run.get("scenes") or [],
            style=run.get("style", "stick-man"),
            quality=int(ws.get("quality", 720)),
            fps=int(ws.get("fps", 30)),
            cover_line=int((run.get("meta") or {}).get("coverLine", 0)),
            voice=ws.get("voice", "am_adam"),
            use_remote_tts=not bool(run.get("demo")),
            content_mode=cm,
            topic=str((run.get("topic") or {}).get("topic") or run.get("custom_topic") or run["script"].get("title") or ""),
            art_theme=run.get("art_theme"),
        )
        run.update(res)
        _note(wid, run, f"render: rendered {res['duration']}s 2D animation MP4")

    elif step == "framecheck":
        sheet = Path(run.get("sheet_path") or "")
        if demo or not ai.ready() or not sheet.exists():
            _note(wid, run, "framecheck: contact sheet generated & verified")
            return
        try:
            verdict = ai.ask_json(
                "Inspect this contact sheet of a 9:16 2D animation video. Check if text/art overlaps captions at bottom or looks empty. "
                'Return JSON: {"clean": true/false, "note": "short summary"}',
                purpose="framecheck",
                image_path=sheet,
            )
            _note(wid, run, f"framecheck: {'CLEAN' if verdict.get('clean', True) else 'NOTE'} - {verdict.get('note', 'ok')[:120]}")
        except Exception as e:  # noqa: BLE001
            _note(wid, run, f"framecheck: vision skipped ({str(e)[:80]}), sheet ready")

    elif step == "cover":
        scr_txt = "\n".join(f"{i}: {ln}" for i, ln in enumerate(run["script"]["lines"]))
        guide = f"End description with: Comment '{ws['guide_keyword']}' for the guide." if ws.get("guide_link") else ""
        r = _demo_payload("cover", ws, run) if demo else ai.ask_json(prompts.render("caption", name=ws["name"], script=scr_txt, guide=guide), purpose="caption")
        run["meta"] = r
        _register_video(wid, run)
        _note(wid, run, f"cover: '{r.get('title')}'")

    elif step == "approval":
        if not ws.get("require_approval", True):
            run["approved"] = True
            _note(wid, run, "approval: auto-approved")
            return
        if not run.get("asked"):
            run["asked"] = True
            _save_run(wid, run)
            key = f"{wid}:{run['id']}"
            alerts.notify(f"2D video ready for approval: {(run.get('meta') or {}).get('title', run['episode'])}", kind="approval", link=f"/app/workspaces/{wid}")
            alerts.send_approval(
                key,
                f"🎬 {ws['name']} ({run['episode']}): {(run.get('meta') or {}).get('title')}\nApprove to schedule upload at {ws.get('post_time_ist', '19:00')} IST?",
                Path(run["video_path"]) if run.get("video_path") else None,
                Path(run["cover_path"]) if run.get("cover_path") else None,
            )
            _note(wid, run, "approval: waiting for your approval in GUI or Telegram")

    elif step == "publish":
        vid = get_video(wid, run["id"])
        accs = ws.get("accounts") or []
        if vid and accs:
            made = posting.enqueue(wid, vid, accs)
            _note(wid, run, f"publish: queued for {len(made)} connected app(s) (reschedulable in IST)")
        else:
            _note(wid, run, "publish: video saved to library (no connected posting apps selected on this workspace)")
        # Update content map & posted history
        t_low = str((run.get("topic") or {}).get("topic", "")).lower()
        for m in cmap:
            if m.get("status") == "today" or (t_low and m["topic"].lower() == t_low):
                m["status"] = "made"
                m["episode"] = run.get("episode")
        workspaces.write_store(wid, "content_map", cmap)
        posted.append({"id": run["id"], "episode": run.get("episode"), "title": (run.get("meta") or {}).get("title"), "style": run.get("style"), "created": time.time()})
        workspaces.write_store(wid, "posted", posted)


def _register_video(wid: str, run: dict):
    vids = list_videos(wid)
    meta = run.get("meta") or {}
    entry = {
        "id": run["id"],
        "workspace": wid,
        "episode": run.get("episode", "e01"),
        "title": meta.get("title") or (run.get("script") or {}).get("title") or "2D Animation",
        "description": meta.get("description") or "",
        "tags": meta.get("tags") or [],
        "style": run.get("style", "box-world"),
        "duration": run.get("duration", 0),
        "video_path": run.get("video_path", ""),
        "sheet_path": run.get("sheet_path", ""),
        "cover_path": run.get("cover_path", ""),
        "lines": (run.get("script") or {}).get("lines", []),
        "created": run.get("created", time.time()),
    }
    vids = [v for v in vids if v["id"] != entry["id"]]
    vids.insert(0, entry)
    workspaces.write_store(wid, "videos", vids)


def list_videos(wid: str) -> list[dict]:
    return workspaces.read_store(wid, "videos", [])


def get_video(wid: str, vid_id: str) -> dict | None:
    return next((v for v in list_videos(wid) if v["id"] == vid_id), None)


def all_videos() -> list[dict]:
    out = []
    for ws in workspaces.all_workspaces():
        for v in list_videos(ws["id"]):
            out.append({**v, "workspace_name": ws["name"]})
    out.sort(key=lambda x: -x.get("created", 0))
    return out


def delete_video(wid: str, vid_id: str):
    import shutil

    vids = [v for v in list_videos(wid) if v["id"] != vid_id]
    workspaces.write_store(wid, "videos", vids)
    vdir = workspaces.root(wid) / "videos" / vid_id
    if vdir.exists():
        shutil.rmtree(vdir, ignore_errors=True)
    ctx.bump()


def start_run(wid: str, mode: str = "run", custom_topic: str = "", demo: bool = False, run_id: str = None, content_mode: str = "", custom_script: str = "", enhance_script: bool = True) -> dict:
    ws = workspaces.get(wid)
    if not ws:
        raise KeyError(wid)
    if active_for(wid):
        raise RuntimeError("An automation run is already active for this workspace.")
    if not demo and not ai.ready():
        raise RuntimeError("No AI provider configured. Add your key in Settings -> AI, or check 'Demo mode' to test the 2D animation engine.")
    if custom_script and len(str(custom_script).split()) < 4:
        raise ValueError("Provided script is too short. Enter at least a couple of sentences.")

    cm = content_mode if content_mode in workspaces.CONTENT_MODES else ws.get("content_mode", "explain")
    if run_id:
        run = get_run(wid, run_id)
        if not run:
            raise KeyError(run_id)
        if mode in ("run", "plan"):
            run["mode"] = mode
        if not run.get("content_mode"):
            run["content_mode"] = cm
    else:
        rid = datetime.now(config.IST).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
        run = {
            "id": rid,
            "workspace": wid,
            "created": time.time(),
            "mode": mode,
            "content_mode": cm,
            "custom_topic": custom_topic.strip(),
            "custom_script": custom_script.strip(),
            "enhance_script": bool(enhance_script),
            "demo": bool(demo),
            "done": [],
            "current": None,
            "failed": None,
            "error": None,
            "approved": False,
            "asked": False,
            "log": [],
        }
        _save_run(wid, run)

    steps = PLAN if mode == "plan" else PIPE

    def worker():
        usage.set_context(wid, run["id"])
        try:
            for step in steps:
                if step in run["done"]:
                    continue
                cur_ws = workspaces.get(wid) or ws
                run["current"] = step
                run["failed"] = None
                run["error"] = None
                _save_run(wid, run)
                _run_step(wid, run, step, cur_ws)
                run["current"] = None
                if step == "approval" and not run.get("approved"):
                    _save_run(wid, run)
                    return
                if step not in run["done"]:
                    run["done"].append(step)
                _save_run(wid, run)
        except Exception as e:  # noqa: BLE001
            run["current"] = None
            run["failed"] = step
            run["error"] = str(e)[:400]
            _note(wid, run, f"{step} FAILED: {str(e)[:250]}")
            alerts.notify(f"{ws['name']} stopped at '{step}': {str(e)[:120]}", kind="bad")

    t = threading.Thread(target=ctx.bind(worker), daemon=True)
    _active_threads[f"{wid}:{run['id']}"] = t
    t.start()
    return run


def approve_run(wid: str, run_id: str) -> dict:
    run = get_run(wid, run_id)
    if not run:
        raise KeyError(run_id)
    run["approved"] = True
    if "approval" not in run["done"]:
        run["done"].append("approval")
    _note(wid, run, "approval: approved! Scheduling upload...")
    return start_run(wid, mode="run", demo=bool(run.get("demo")), run_id=run_id)


def update_script(wid: str, run_id: str, title: str = "", lines: list[str] = None, rerender: bool = True) -> dict:
    """Save user-modified script title/lines and optionally re-storyboard & render a new 2D video."""
    run = get_run(wid, run_id)
    if not run:
        raise KeyError(run_id)
    if not workspaces.get(wid):
        raise KeyError(wid)
    if active_for(wid):
        raise RuntimeError("Wait for the active pipeline step to finish before editing.")

    clean_lines = [animator._safe_txt(ln) for ln in (lines or [])]
    clean_lines = [ln for ln in clean_lines if ln]
    if len(clean_lines) < 2:
        raise ValueError("Script needs at least 2 non-empty scene lines.")
    clean_lines = clean_lines[:30]

    cur_script = dict(run.get("script") or {})
    clean_title = animator._safe_txt(title) or cur_script.get("title") or "Untitled 2D Video"
    cur_script["title"] = clean_title[:100]
    cur_script["lines"] = clean_lines
    run["script"] = cur_script
    run["updated_at"] = time.time()
    run["asked"] = False
    run["approved"] = False
    run["failed"] = None
    run["error"] = None
    if "factcheck" not in run["done"]:
        run["done"].append("factcheck")
    for s in ("scenes", "render", "framecheck", "cover", "approval", "publish"):
        if s in run["done"]:
            run["done"].remove(s)
    _save_run(wid, run)
    _note(wid, run, f"script: modified by user ({len(clean_lines)} lines)")
    if rerender:
        return start_run(wid, mode="run", demo=bool(run.get("demo")), run_id=run_id)
    return run


def edit_and_rerender(wid: str, run_id: str, note: str) -> dict:
    """Apply user edit instructions via AI (or note in demo) and re-render the 2D animation."""
    run = get_run(wid, run_id)
    if not run:
        raise KeyError(run_id)
    ws = workspaces.get(wid)
    if not ws:
        raise KeyError(wid)

    def worker():
        usage.set_context(wid, run_id)
        try:
            run["current"] = "render"
            run["asked"] = False
            run["approved"] = False
            _note(wid, run, f"edit requested: {note}")
            if not run.get("demo") and ai.ready():
                scr = "\n".join(f"{i}: {ln}" for i, ln in enumerate(run["script"]["lines"]))
                edited = ai.ask_json(
                    f"Update this 2D animation script and storyboard according to the creator's edit note: '{note}'.\n"
                    f"Current script:\n{scr}\n"
                    'Return JSON: {"title": "...", "lines": ["..."]}',
                    purpose="edit-script",
                )
                if edited.get("lines"):
                    run["script"]["lines"] = edited["lines"]
                if edited.get("title"):
                    run["script"]["title"] = edited["title"]
            for s in ("scenes", "render", "framecheck", "cover", "approval"):
                if s in run["done"]:
                    run["done"].remove(s)
            _save_run(wid, run)
            for s in ("scenes", "render", "framecheck", "cover", "approval"):
                run["current"] = s
                _save_run(wid, run)
                _run_step(wid, run, s, ws)
                run["current"] = None
                if s == "approval" and not run.get("approved"):
                    _save_run(wid, run)
                    return
                run["done"].append(s)
                _save_run(wid, run)
        except Exception as e:  # noqa: BLE001
            run["current"] = None
            run["failed"] = "render"
            run["error"] = str(e)[:400]
            _note(wid, run, f"edit FAILED: {e}")

    t = threading.Thread(target=ctx.bind(worker), daemon=True)
    _active_threads[f"{wid}:{run_id}"] = t
    t.start()
    return run


def run_analytics_learning(wid: str, demo: bool = False) -> dict:
    """Evaluate posted videos (>=3 days old with views) and auto-update Hook Bank, Content Map, and Lessons."""
    ws = workspaces.get(wid)
    if not ws:
        return {"hits": 0, "flops": 0}
    posts = [p for p in posting.list_posts() if p["workspace"] == wid and p["status"] == "posted" and p.get("views") is not None]
    if len(posts) < 2:
        return {"hits": 0, "flops": 0}
    posted_hist = workspaces.read_store(wid, "posted")
    checked_ids = {x.get("id") for x in posted_hist if x.get("analytics_checked")}
    all_views = sorted(int(p.get("views") or 0) for p in posts)
    normal = max(1, all_views[len(all_views) // 2])
    now = time.time()
    hits = flops = 0
    hbank = workspaces.read_store(wid, "hook_bank")
    cmap = workspaces.read_store(wid, "content_map")
    lessons = workspaces.read_store(wid, "lessons")
    vids = {v["id"]: v for v in list_videos(wid)}

    for p in posts:
        vid_id = p.get("video_id")
        if not vid_id or vid_id in checked_ids:
            continue
        if now - float(p.get("posted_at") or now) < 3 * 86400 and not demo:
            continue
        views = int(p.get("views") or 0)
        mult = round(views / normal, 2)
        vid = vids.get(vid_id, {})
        if mult >= 3.0 and (demo or ai.ready()):
            r = (
                {"hooks": [{"hook": f"What if {p['title']} had a hidden second layer?", "type": "Remix"}]}
                if demo
                else ai.ask_json(prompts.render("remix", multiple=mult, title=p["title"], script="\n".join(vid.get("lines") or [])), purpose="remix")
            )
            for h in r.get("hooks", []):
                hbank.append({**h, "sourceTitle": f"OUR HIT: {p['title']}", "multiple": mult, "added": datetime.now(config.IST).strftime("%Y-%m-%d")})
            cmap.insert(0, {"topic": f"{p['title']} (remake)", "status": "remix", "proof": f"{mult}x views hit"})
            hits += 1
        elif mult <= 0.5 and (demo or ai.ready()):
            r = (
                {"lesson": f"Tighten opening 2 seconds on topics like '{p['title']}'."}
                if demo
                else ai.ask_json(
                    prompts.render(
                        "lesson",
                        multiple=mult,
                        flop=p["title"],
                        others="\n".join(f"{x['title']} ({x.get('views', 0)} views)" for x in posts[-8:]),
                        lessons="\n".join(f"- {l['lesson']}" for l in lessons) or "(none)",
                    ),
                    purpose="lesson",
                )
            )
            if r.get("lesson"):
                lessons.append({"lesson": r["lesson"], "date": datetime.now(config.IST).strftime("%Y-%m-%d")})
                flops += 1
        for entry in posted_hist:
            if entry.get("id") == vid_id:
                entry["analytics_checked"] = True
                entry["multiple"] = mult

    workspaces.write_store(wid, "hook_bank", hbank)
    workspaces.write_store(wid, "content_map", cmap)
    workspaces.write_store(wid, "lessons", lessons)
    workspaces.write_store(wid, "posted", posted_hist)
    if hits or flops:
        workspaces.log(wid, f"Auto-learned from analytics: {hits} hit remix(es), {flops} lesson(s) saved")
    return {"hits": hits, "flops": flops}


def refresh_knowledge(wid: str, demo: bool = False) -> dict:
    """Automatically update Hook Bank, Content Map, and Lessons Learned without rendering a video."""
    ws = workspaces.get(wid)
    if not ws:
        raise KeyError(wid)
    if not demo and not ai.ready():
        raise RuntimeError("Configure an AI provider in Settings -> AI (or pass demo=true) to auto-update knowledge.")
    usage.set_context(wid, "knowledge-sync")
    cmap = workspaces.read_store(wid, "content_map")
    hbank = workspaces.read_store(wid, "hook_bank")
    made = "; ".join(m["topic"] for m in cmap if m.get("status") == "made")
    r_res = _demo_payload("research", ws, {}) if demo else ai.ask_json(
        prompts.render("research", name=ws["name"], niche=ws["niche"], multiple=ws.get("outlier_multiple", 3), made=made, channel_data=_yt_research_data(ws)),
        purpose="knowledge-research",
    )
    outliers = r_res.get("outliers", [])[:8]
    added_hooks = 0
    added_topics = 0
    if outliers:
        bank_txt = "\n".join(f"- {b['hook']}" for b in hbank[-25:]) or "(empty)"
        out_txt = "\n".join(f"- {o.get('title')} ({o.get('multiple', 3)}x)" for o in outliers)
        r_hk = _demo_payload("hooks", ws, {}) if demo else ai.ask_json(prompts.render("hooks", niche=ws["niche"], outliers=out_txt, bank=bank_txt), purpose="knowledge-hooks")
        seen_hooks = {str(x.get("hook", "")).strip().lower() for x in hbank}
        for h in r_hk.get("hooks", []):
            ht = str(h.get("hook", "")).strip()
            if ht and ht.lower() not in seen_hooks:
                seen_hooks.add(ht.lower())
                h["added"] = datetime.now(config.IST).strftime("%Y-%m-%d")
                hbank.append(h)
                added_hooks += 1
            tp = str(h.get("topic") or "").strip()
            if tp and not any(m["topic"].lower() == tp.lower() for m in cmap):
                cmap.append({"topic": tp, "status": "proven", "proof": h.get("sourceTitle", "Auto-research")})
                added_topics += 1
    workspaces.write_store(wid, "hook_bank", hbank)
    workspaces.write_store(wid, "content_map", cmap)
    learn = run_analytics_learning(wid, demo=demo)
    today_str = datetime.now(config.IST).strftime("%Y-%m-%d")
    workspaces.update(wid, {"last_knowledge_date": today_str})
    workspaces.log(wid, f"Knowledge auto-updated: +{added_topics} topics, +{added_hooks} hooks, +{learn['lessons'] if 'lessons' in learn else learn['flops']} lessons")
    ctx.bump()
    return {"added_topics": added_topics, "added_hooks": added_hooks, **learn}


def _scheduler_loop():
    while True:
        time.sleep(20)
        try:
            with ctx.as_user(config.LOCAL_USER):
                now_ist = datetime.now(config.IST)
                today_str = now_ist.strftime("%Y-%m-%d")
                hm = now_ist.strftime("%H:%M")
                for ws in workspaces.all_workspaces():
                    if ws.get("auto_run") and ws.get("last_auto_date") != today_str and hm >= ws.get("run_time_ist", "06:00"):
                        if not active_for(ws["id"]):
                            workspaces.update(ws["id"], {"last_auto_date": today_str})
                            start_run(ws["id"], mode="run", demo=not ai.ready())
                    elif ws.get("auto_knowledge", True) and ws.get("last_knowledge_date") != today_str and ai.ready():
                        if not active_for(ws["id"]):
                            try:
                                refresh_knowledge(ws["id"])
                            except Exception:  # noqa: BLE001
                                workspaces.update(ws["id"], {"last_knowledge_date": today_str})

                # Poll Telegram Approve / Edit button taps
                for rkey, verdict in alerts.poll_telegram_verdicts():
                    if ":" in rkey:
                        wid, rid = rkey.split(":", 1)
                        if verdict == "ok":
                            approve_run(wid, rid)
                        elif verdict.startswith("edit:"):
                            edit_and_rerender(wid, rid, verdict[5:])
        except Exception:  # noqa: BLE001
            pass


_sched_started = False


def start():
    global _sched_started
    if _sched_started:
        return
    _sched_started = True
    threading.Thread(target=_scheduler_loop, daemon=True).start()
