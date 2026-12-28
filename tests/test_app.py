"""End-to-end verification test for STW 2D Studio using a temporary data directory."""
import os
import sys
import tempfile
import time
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="stw2d_test_")
os.environ["STW_DATA"] = TMP

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from studio.server import app  # noqa: E402


def main():
    with TestClient(app) as client:
        # 1. Health & UI
        r = client.get("/healthz")
        assert r.status_code == 200 and r.json()["ok"] is True, r.text
        assert r.json()["ffmpeg"] is True, "FFmpeg must be available"

        r = client.get("/")
        assert r.status_code == 200 and "STW 2D Studio" in r.text

        # 2. Connect a custom webhook app
        r = client.post("/api/webhooks", json={"name": "Test n8n", "app_kind": "n8n", "url": "https://example.com/hook"})
        assert r.status_code == 200, r.text
        acc_id = r.json()["id"]

        # 3. Create automation workspace linked to connected app
        r = client.post("/api/workspaces", json={"name": "Tech 2D Lab"})
        assert r.status_code == 200, r.text
        wid = r.json()["id"]

        r = client.put(f"/api/workspaces/{wid}", json={"accounts": [acc_id], "autopost": True, "require_approval": True, "style": "stick-man", "rotate_styles": False})
        assert r.status_code == 200, r.text

        # 4. Run 2D animation pipeline (demo mode exercises real TTS + Pillow + FFmpeg render!)
        r = client.post(f"/api/workspaces/{wid}/runs", json={"mode": "run", "custom_topic": "How touchscreens work", "demo": True})
        assert r.status_code == 200, r.text
        rid = r.json()["id"]

        # Wait up to 150s for pipeline to reach approval gate
        run = None
        for _ in range(150):
            sync = client.get("/api/sync?v=-1").json()
            ws = next(w for w in sync["workspaces"] if w["id"] == wid)
            run = next(x for x in ws["runs"] if x["id"] == rid)
            if run.get("failed"):
                raise AssertionError(f"Pipeline failed at {run['failed']}: {run.get('error')}")
            if run.get("asked") and "cover" in run.get("done", []):
                break
            time.sleep(1)
        assert run and run.get("asked"), f"Pipeline did not reach approval: {run}"
        assert run.get("style") == "stick-man", f"Expected stick-man style, got {run.get('style')}"

        # Verify MP4, contact sheet, and cover were rendered and served
        assert client.get(f"/media/{wid}/{rid}/video.mp4").status_code == 200
        assert client.get(f"/media/{wid}/{rid}/sheet.jpg").status_code == 200
        assert client.get(f"/media/{wid}/{rid}/cover.jpg").status_code == 200

        # 5. Approve run -> schedules upload in post queue
        r = client.post(f"/api/workspaces/{wid}/runs/{rid}/approve")
        assert r.status_code == 200, r.text

        post = None
        for _ in range(15):
            ov = client.get("/api/overview").json()
            if ov["posts"]:
                post = ov["posts"][0]
                break
            time.sleep(0.5)
        assert post and post["status"] == "scheduled", f"Post not scheduled: {post}"

        # 6. Test IST Reschedule, Cancel, Retry, Pause
        future_ts = time.time() + 7200
        r = client.post(f"/api/posts/{post['id']}/reschedule", json={"due_at": future_ts})
        assert r.status_code == 200, r.text

        r = client.post(f"/api/posts/{post['id']}/cancel")
        assert r.status_code == 200, r.text
        r = client.post(f"/api/posts/{post['id']}/retry")
        assert r.status_code == 200, r.text

        r = client.post("/api/pause", json={"paused": True})
        assert r.status_code == 200 and r.json()["paused"] is True

        # 7. Prompt edit & reset + render with name= kwarg
        from studio import prompts
        rendered = prompts.render("research", name="Tech 2D Lab", niche="tech", multiple=3, made="", channel_data="")
        assert "Tech 2D Lab" in rendered
        r = client.put("/api/prompts/script", json={"content": "Custom script prompt"})
        assert r.status_code == 200
        r = client.delete("/api/prompts/script")
        assert r.status_code == 200 and "Write a tight" in r.json()["content"]

        # 8. AI Usage summary (verify recorded rows serialize cleanly)
        from studio import usage
        usage.set_context(wid, rid)
        usage.record(120, 45, "script")
        r = client.get("/api/usage")
        assert r.status_code == 200, r.text
        u_json = r.json()
        assert u_json["calls_total"] >= 1 and len(u_json["recent"]) >= 1
        assert isinstance(u_json["recent"][0]["t"], float)

        # 9. AI _post_json retry on transient connection reset
        from studio import ai
        import httpx
        attempts = {"n": 0}
        class FakeResp:
            status_code = 200
            def raise_for_status(self): pass
            def json(self): return {"ok": True}
        class FakeClient:
            def __init__(self, *a, **k): pass
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def post(self, *a, **k):
                attempts["n"] += 1
                if attempts["n"] < 2:
                    raise httpx.RemoteProtocolError("WinError 10054 simulated")
                return FakeResp()
        orig_client = httpx.Client
        httpx.Client = FakeClient
        try:
            assert ai._post_json("https://example.com", json_body={})["ok"] is True
            assert attempts["n"] == 2
        finally:
            httpx.Client = orig_client

        # 10. Knowledge auto-update endpoint
        r = client.post(f"/api/workspaces/{wid}/knowledge/refresh", json={"demo": True})
        assert r.status_code == 200, r.text
        k_data = client.get(f"/api/workspaces/{wid}/knowledge").json()
        assert len(k_data["hook_bank"]) >= 3 and len(k_data["content_map"]) >= 4

        # 11. TTS settings & Server info endpoints
        r = client.put("/api/tts", json={"url": "https://stwdevloper-texttospeech.hf.space", "api_key": "test_key", "voice": "am_adam", "enabled": True})
        assert r.status_code == 200 and r.json()["voice"] == "am_adam" and r.json()["ready"] is True

        r = client.get("/api/server-info")
        assert r.status_code == 200
        sv = r.json()
        assert "cpu" in sv and "ram" in sv and "storage" in sv and "gpus" in sv
        assert sv["ram"]["total_gb"] > 0 and sv["storage"]["total_gb"] > 0
        assert 0.0 <= sv["cpu"]["usage_pct"] <= 100.0
        for g in sv["gpus"]:
            assert g.get("name")
            if g.get("utilization_pct") is not None:
                assert 0.0 <= g["utilization_pct"] <= 100.0
        # Brief and snapshot share the 1s sample window so sidebar & Server page match
        sync_sv = client.get("/api/sync?v=-1").json()["server"]
        assert abs(sync_sv["cpu_pct"] - sv["cpu"]["usage_pct"]) <= 5.0

        # 12. Stick-man enforcement + story vs explain content modes (full run + MP4)
        st = client.get("/api/status").json()
        assert "story" in st.get("content_modes", {}) and "explain" in st.get("content_modes", {})
        r = client.put(f"/api/workspaces/{wid}", json={"style": "stick-man", "rotate_styles": False, "content_mode": "story"})
        assert r.status_code == 200 and r.json()["style"] == "stick-man" and r.json()["rotate_styles"] is False

        r = client.post(f"/api/workspaces/{wid}/runs", json={"mode": "run", "demo": True, "content_mode": "story"})
        assert r.status_code == 200, r.text
        s_rid = r.json()["id"]
        s_run = None
        for _ in range(180):
            sync_s = client.get("/api/sync?v=-1").json()
            ws_s = next(w for w in sync_s["workspaces"] if w["id"] == wid)
            rr = next(x for x in ws_s["runs"] if x["id"] == s_rid)
            if rr.get("failed"):
                raise AssertionError(f"Story run failed: {rr}")
            if "cover" in rr.get("done", []):
                s_run = rr
                break
            time.sleep(0.5)
        assert s_run and s_run["style"] == "stick-man", f"Expected stick-man style, got: {s_run}"
        assert s_run["content_mode"] == "story"
        assert "Ajay Bhatt" in s_run["script"]["lines"][0]
        assert len([e for e in s_run["scenes"][0]["elements"] if e["kind"] == "stickman"]) >= 2
        assert client.get(f"/media/{wid}/{s_rid}/video.mp4").status_code == 200

        # 13. Hook isolation & factcheck surgical rewrite loop
        from studio import pipeline
        sample_bank = [
            {"hook": "The elevator sensor detects your hand silently.", "type": "Myth Bust", "topic": "Elevator Door Sensor"},
            {"hook": "A graphics card splits one huge picture into thousands of tiny tiles.", "type": "Curiosity Gap", "topic": "Graphics Card GPU Cores"},
        ]
        assert "elevator" in pipeline._pick_hook(sample_bank, "Why Elevators Never Close On You")["hook"].lower()
        assert "elevator" not in pipeline._pick_hook(sample_bank[:1], "The Swarm Secret in Your Graphics Card")["hook"].lower()
        assert "graphics card" in pipeline._pick_hook(sample_bank, "How a Graphics Card Renders Games")["hook"].lower()

        captured_prompts = []
        orig_ask = ai.ask_json
        def fake_ask(prompt_txt, purpose="", **kw):
            captured_prompts.append((purpose, prompt_txt))
            if purpose == "factcheck" and len([p for p, _ in captured_prompts if p == "factcheck"]) == 1:
                return {"pass": False, "flags": [{"line": "0: line zero", "problem": "bad claim", "fix": "fix zero", "severity": "major"}], "sources": []}
            if purpose == "script-rewrite":
                return {"slug": "gpu-fixed", "title": "How GPUs Work", "lines": ["line zero fixed", "line one"]}
            return {"pass": True, "flags": [], "sources": ["Verified GPU parallelism"]}
        ai.ask_json = fake_ask
        try:
            test_run = {
                "id": "fc-test",
                "demo": False,
                "content_mode": "explain",
                "topic": {"topic": "Graphics Card Swarm Rendering", "angle": "Parallelism", "twist": "Thousands of small cores"},
                "script": {"slug": "gpu", "title": "GPU", "lines": ["line zero", "line one"], "hook": sample_bank[0]["hook"], "hookType": "Myth Bust"},
                "log": [],
            }
            ws_obj = client.get(f"/api/sync?v=-1").json()["workspaces"][0]
            pipeline._run_step(wid, test_run, "factcheck", ws_obj)
            rw_prompt = next(pt for pu, pt in captured_prompts if pu == "script-rewrite")
            assert "CURRENT DRAFT TO REVISE:" in rw_prompt and "0: line zero" in rw_prompt
            assert "elevator" not in rw_prompt.lower()
            assert test_run["script"]["lines"][0] == "line zero fixed"
        finally:
            ai.ask_json = orig_ask

        # 14. Modify Script directly + scene accuracy + re-render
        custom_lines = [
            "Back in 1993 inside a diner, three engineers sketched a wild chip idea.",
            "Hardware executives in the boardroom doubted graphics silicon could compute AI.",
            "By 2026 their CUDA gamble built a $3 trillion technology empire.",
        ]
        r = client.put(
            f"/api/workspaces/{wid}/runs/{s_rid}/script",
            json={"title": "Edited Founder Story", "lines": custom_lines, "rerender": True},
        )
        assert r.status_code == 200, r.text
        mod_run = None
        for _ in range(120):
            sync_m = client.get("/api/sync?v=-1").json()
            ws_m = next(w for w in sync_m["workspaces"] if w["id"] == wid)
            rm = next(x for x in ws_m["runs"] if x["id"] == s_rid)
            if rm.get("failed"):
                raise AssertionError(f"Edited script re-render failed: {rm}")
            if "cover" in rm.get("done", []) and not rm.get("current"):
                mod_run = rm
                break
            time.sleep(0.5)
        assert mod_run and mod_run["script"]["title"] == "Edited Founder Story"
        assert len(mod_run["script"]["lines"]) == 3
        assert mod_run["scenes"][0]["bg"] == "diner"
        assert mod_run["scenes"][1]["bg"] == "boardroom"
        assert client.get(f"/media/{wid}/{s_rid}/video.mp4").status_code == 200

        # 15. Creator-provided script upfront (AI enhance unit check + full exact MP4 run)
        # 15a. AI enhance_script flow keeps user story & aligns 1-to-1 scenes
        enh_calls = []
        orig_ask = ai.ask_json
        def fake_enhance_ask(prompt_txt, purpose="", **kw):
            enh_calls.append((purpose, prompt_txt))
            if purpose == "enhance-script":
                return {
                    "slug": "diner-chip-story",
                    "title": "The Diner Napkin Chip Bet",
                    "lines": [
                        "In 1993 three founders sat at Denny's sketching graphics chips.",
                        "Everyone in Silicon Valley laughed at their tiny 3D startup.",
                        "Today those graphics chips power the global AI boom.",
                    ],
                }
            if purpose == "scenes":
                return {
                    "scenes": [
                        {"line_index": 0, "bg": "diner", "chapter": "1993", "headline": "DENNYS SKETCH", "elements": [{"kind": "stickman", "x": 0.25, "pose": "think", "facing": "right"}]},
                        {"line_index": 2, "bg": "vault", "chapter": "TODAY", "headline": "AI BOOM", "elements": [{"kind": "stickman", "x": 0.75, "pose": "rich", "facing": "left"}]},
                    ]
                }
            return {"pass": True, "flags": [], "sources": ["Verified"]}
        ai.ask_json = fake_enhance_ask
        try:
            cs_run = {
                "id": "cs-ai-test",
                "demo": False,
                "content_mode": "story",
                "custom_topic": "Denny's Bet",
                "custom_script": "Three friends at a diner in 1993 drew a graphics chip idea on a napkin.\nSilicon Valley laughed at them.\nNow that chip powers AI.",
                "enhance_script": True,
                "style": "stick-man",
                "log": [],
            }
            ws_obj = client.get("/api/sync?v=-1").json()["workspaces"][0]
            for st_name in ("research", "hooks", "strategy", "script", "scenes"):
                pipeline._run_step(wid, cs_run, st_name, ws_obj)
            assert any(pu == "enhance-script" and "napkin" in pt.lower() for pu, pt in enh_calls)
            assert len(cs_run["script"]["lines"]) == 3
            assert len(cs_run["scenes"]) == 3  # padded missing line_index=1 cleanly!
            assert cs_run["scenes"][0]["bg"] == "diner" and cs_run["scenes"][2]["bg"] == "vault"
        finally:
            ai.ask_json = orig_ask

        # 15b. Full API run with custom_script + MP4 generation matching exact user lines
        user_draft = "In a quiet diner back in 1993, Jensen drew a bold GPU dream.\nHardware bosses doubted graphics chips could ever change the world.\nBy 2026 those chips sparked a $5 trillion revolution."
        r = client.post(
            f"/api/workspaces/{wid}/runs",
            json={"mode": "run", "demo": True, "content_mode": "story", "custom_script": user_draft, "enhance_script": False},
        )
        assert r.status_code == 200, r.text
        c_rid = r.json()["id"]
        c_run = None
        for _ in range(120):
            sync_c = client.get("/api/sync?v=-1").json()
            ws_c = next(w for w in sync_c["workspaces"] if w["id"] == wid)
            rc = next(x for x in ws_c["runs"] if x["id"] == c_rid)
            if rc.get("failed"):
                raise AssertionError(f"Custom script run failed: {rc}")
            if "cover" in rc.get("done", []) and not rc.get("current"):
                c_run = rc
                break
            time.sleep(0.5)
        assert c_run and c_run["script"]["lines"][0].startswith("In a quiet diner back in 1993")
        assert len(c_run["scenes"]) == 3
        assert c_run["scenes"][0]["bg"] == "diner"
        assert client.get(f"/media/{wid}/{c_rid}/video.mp4").status_code == 200

        # 16. Real stickman-skill HTML5 Canvas engine + Playwright + AI film.js + SciPy Foley checks
        from studio import animator, config as stw_cfg, stickman_film
        assert (stw_cfg.SFX_DIR / "dooropen-2.ogg").exists()
        assert (stw_cfg.STICKMAN_ENGINE_DIR / "core.js").exists()
        assert (stw_cfg.STICKMAN_ENGINE_DIR / "sets" / "topic_sets.js").exists()
        assert stickman_film._detect_shot_topic("GPU launches tiny triangles", "How GPUs Render Graphics", "", "explain", 0, 4) == ("tech", "triangle")
        assert stickman_film._detect_shot_topic("First the silicon cores push through the pipeline", "GPU", "", "explain", 1, 4) == ("tech", "pipeline")
        assert stickman_film._detect_shot_topic("Elevator close button stays disconnected", "Elevators", "", "explain", 0, 3)[0] == "elevator"
        assert stickman_film._detect_shot_topic("Satellites orbit the sunset planet in space", "Space", "", "explain", 0, 3)[0] == "cosmos"
        dusk_lines = [
            "Maya sat by the rainy cafe window holding two warm cups.",
            "Her friend walked down the midnight street under neon signs.",
            "They turned that quiet apartment idea into a $5M breakthrough!",
        ]
        dusk_sb = animator.default_storyboard(dusk_lines, style="stick-man", content_mode="story")
        assert dusk_sb[0]["bg"] == "cafe" and dusk_sb[1]["bg"] == "street" and dusk_sb[2]["bg"] == "room"
        dusk_out = Path(TMP) / "dusk_check"
        dusk_res = animator.render_episode(dusk_out, "dusk-test", dusk_lines, dusk_sb, style="stick-man", quality=720, fps=20, use_remote_tts=False, content_mode="story")
        assert dusk_res.get("engine") == "stickman-skill", f"Expected Chromium engine, got {dusk_res}"
        assert Path(dusk_res["video_path"]).exists() and Path(dusk_res["sheet_path"]).exists()

        # 16b. AI Director bespoke film.js validation & render
        orig_ask2, orig_ready2 = ai.ask_json, ai.ready
        def fake_film_ai(prompt_txt, **kw):
            js_code, meta = stickman_film.build_story_film_js(dusk_lines, [2.0, 2.0, 2.0], dusk_sb, content_mode="story", width=720, height=1280, fps=20)
            return {"world": "street", "mood": "warm", "music": True, "film_js": js_code}
        ai.ask_json = fake_film_ai
        ai.ready = lambda: True
        try:
            ai_out = Path(TMP) / "ai_film_check"
            ai_out.mkdir(parents=True, exist_ok=True)
            tts_wav = ai_out / "vo.wav"
            import wave, numpy as np
            with wave.open(str(tts_wav), "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(24000)
                wf.writeframes(np.zeros(24000 * 6, dtype=np.int16).tobytes())
            ai_res = stickman_film.render_stickman_film(
                ai_out, "ai-film", dusk_lines, [2.0, 2.0, 2.0], dusk_sb, tts_wav,
                quality=720, fps=20, content_mode="story", topic="Midnight Street Story", use_ai=True,
            )
            assert ai_res.get("engine") == "stickman-skill-ai"
            assert Path(ai_res["video_path"]).exists()
            from PIL import Image
            assert float(np.asarray(Image.open(ai_res["cover_path"])).std()) > 20.0

            # 16c. Blank/black AI film_js must be rejected by pixel validator and auto-recovered
            def blank_film_ai(prompt_txt, **kw):
                return {"world": "room", "mood": "warm", "music": True, "film_js": "FILM={dur:6,cuts:[0,40,80,120],cam(){return {x:960,y:540,z:1,b:[0,0,0]}},draw(){comp([]);},plants(){return {};}};"}
            ai.ask_json = blank_film_ai
            rec_res = stickman_film.render_stickman_film(
                ai_out, "recovered-film", dusk_lines, [2.0, 2.0, 2.0], dusk_sb, tts_wav,
                quality=720, fps=20, content_mode="explain", topic="How GPUs work", use_ai=True,
            )
            assert rec_res.get("engine") == "stickman-skill", f"Blank AI film should recover to procedural engine, got {rec_res}"
            assert float(np.asarray(Image.open(rec_res["cover_path"])).std()) > 20.0

            # 16d. Pure-CPU Pillow Dusk Cinema fallback (zero GPU / zero browser needed)
            cpu_out = Path(TMP) / "cpu_pillow_fallback"
            orig_eng_dir = stw_cfg.STICKMAN_ENGINE_DIR
            stw_cfg.STICKMAN_ENGINE_DIR = Path(TMP) / "nonexistent_engine"
            try:
                cpu_lines = ["Your GPU launches tiny triangles.", "Silicon cores push through the pipeline.", "Close button in the elevator lobby."]
                cpu_sb = animator.default_storyboard(cpu_lines, style="stick-man", content_mode="explain")
                cpu_res = animator.render_episode(cpu_out, "cpu-fallback", cpu_lines, cpu_sb, style="stick-man", quality=720, fps=24, use_remote_tts=False, content_mode="explain")
                assert Path(cpu_res["video_path"]).exists() and Path(cpu_res["sheet_path"]).exists()
                assert float(np.asarray(Image.open(cpu_res["cover_path"])).std()) > 15.0
                # Verify pure-NumPy audio & SFX work cleanly when SciPy is absent
                orig_scipy = stickman_film.HAS_SCIPY
                stickman_film.HAS_SCIPY = False
                try:
                    test_arr = stickman_film._lp(np.ones(128, dtype=np.float32), 1200)
                    assert len(test_arr) == 128
                finally:
                    stickman_film.HAS_SCIPY = orig_scipy
            finally:
                stw_cfg.STICKMAN_ENGINE_DIR = orig_eng_dir
        finally:
            ai.ask_json = orig_ask2
            ai.ready = orig_ready2

        # 17. Dynamic AI Art Style & Bespoke Per-Story Themes (Playwright + Pure-CPU Pillow)
        ocean_theme = {
            "palette_name": "Deep Ocean Abyss",
            "motif": "ocean",
            "atmosphere": "snow",
            "lighting": "bioluminescent teal depths",
            "sky_top": "#061529",
            "sky_bot": "#0e3b5c",
            "wall_top": "#0a2440",
            "wall_bot": "#134768",
            "floor_top": "#081d33",
            "accent": "#38bdf8",
            "accent2": "#2dd4bf",
            "hero_cloth": "#38bdf8",
            "hero_skin": "#e0f2fe",
            "partner_cloth": "#2dd4bf",
            "partner_skin": "#082f49",
        }
        forge_theme = {
            "palette_name": "Volcanic Ember Forge",
            "motif": "factory",
            "atmosphere": "embers",
            "lighting": "molten copper furnace",
            "sky_top": "#2b0c0c",
            "sky_bot": "#8c2614",
            "wall_top": "#290e0c",
            "wall_bot": "#5e1f14",
            "floor_top": "#220c09",
            "accent": "#fb923c",
            "accent2": "#facc15",
            "hero_cloth": "#fb923c",
            "hero_skin": "#fef3c7",
            "partner_cloth": "#ef4444",
            "partner_skin": "#450a0a",
        }
        # 17a. Pipeline "style" step calls AI art_style prompt & normalizes custom theme
        style_calls = []
        orig_ask3, orig_ready3 = ai.ask_json, ai.ready
        ai.ready = lambda: True
        def art_style_ai(prompt_txt, **kw):
            style_calls.append(kw.get("purpose", ""))
            if kw.get("purpose") == "art_style":
                return ocean_theme
            return {}
        ai.ask_json = art_style_ai
        try:
            st_run = {
                "id": "st-art-test",
                "demo": False,
                "content_mode": "story",
                "custom_topic": "Mariana Trench Mystery",
                "script": {"title": "Deep Sea Secret", "lines": ["Beneath miles of dark ocean water lies a glowing trench.", "A lone diver followed the sonar signal."]},
                "style": "stick-man",
                "log": [],
            }
            ws_obj3 = client.get("/api/sync?v=-1").json()["workspaces"][0]
            pipeline._run_step(wid, st_run, "style", ws_obj3)
            assert "art_style" in style_calls
            assert st_run.get("art_theme", {}).get("motif") == "ocean"
            assert st_run.get("art_theme", {}).get("sky_top") == "#061529"
        finally:
            ai.ask_json = orig_ask3
            ai.ready = orig_ready3

        # Distinct heuristic fallback themes per topic
        inf_ocean = stickman_film.infer_art_theme(["Deep beneath the ocean waves a submarine found ruins."], "Ocean Ruins")
        inf_mtn = stickman_film.infer_art_theme(["High on an alpine glacier mountain peak in winter."], "Everest Climb")
        assert inf_ocean["motif"] != inf_mtn["motif"] and inf_ocean["sky_top"] != inf_mtn["sky_top"]

        # 17b. Visual color/theme separation across two stories in Pure-CPU Pillow & Playwright Canvas
        from PIL import Image
        cpu_t1_out = Path(TMP) / "cpu_ocean_theme"
        cpu_t2_out = Path(TMP) / "cpu_forge_theme"
        orig_eng_dir2 = stw_cfg.STICKMAN_ENGINE_DIR
        stw_cfg.STICKMAN_ENGINE_DIR = Path(TMP) / "nonexistent_engine_2"
        try:
            l_ocean = ["Sonar pings echoed through the deep ocean trench.", "Bioluminescent creatures lit the dark sea floor."]
            sb_ocean = animator.default_storyboard(l_ocean, style="stick-man", content_mode="story")
            res_o = animator.render_episode(cpu_t1_out, "ocean-cpu", l_ocean, sb_ocean, style="stick-man", quality=720, fps=24, use_remote_tts=False, content_mode="story", topic="Deep Ocean", art_theme=ocean_theme)

            l_forge = ["Molten steel poured inside the blazing industrial foundry.", "Sparks flew as the massive turbine roared to life."]
            sb_forge = animator.default_storyboard(l_forge, style="stick-man", content_mode="story")
            res_f = animator.render_episode(cpu_t2_out, "forge-cpu", l_forge, sb_forge, style="stick-man", quality=720, fps=24, use_remote_tts=False, content_mode="story", topic="Molten Forge", art_theme=forge_theme)

            arr_o = np.asarray(Image.open(res_o["cover_path"]), dtype=np.float32)
            arr_f = np.asarray(Image.open(res_f["cover_path"]), dtype=np.float32)
            # Ocean must be markedly bluer than red; Forge must be markedly redder than blue
            assert arr_o[:, :, 2].mean() > arr_o[:, :, 0].mean() + 8.0, f"Ocean Pillow frame not blue-dominant: {arr_o.mean(axis=(0,1))}"
            assert arr_f[:, :, 0].mean() > arr_f[:, :, 2].mean() + 12.0, f"Forge Pillow frame not red-dominant: {arr_f.mean(axis=(0,1))}"
        finally:
            stw_cfg.STICKMAN_ENGINE_DIR = orig_eng_dir2

        # Playwright themed procedural renders
        pw_o_out = Path(TMP) / "pw_ocean_theme"
        pw_f_out = Path(TMP) / "pw_forge_theme"
        pw_o_out.mkdir(parents=True, exist_ok=True)
        pw_wav = pw_o_out / "pw_theme_test.wav"
        import wave
        with wave.open(str(pw_wav), "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(24000)
            wf.writeframes(np.zeros(24000 * 4, dtype=np.int16).tobytes())
        res_pwo = stickman_film.render_stickman_film(pw_o_out, "ocean-pw", l_ocean, [2.0, 2.0], sb_ocean, pw_wav, quality=720, fps=12, content_mode="story", topic="Deep Ocean", use_ai=False, art_theme=ocean_theme)
        res_pwf = stickman_film.render_stickman_film(pw_f_out, "forge-pw", l_forge, [2.0, 2.0], sb_forge, pw_wav, quality=720, fps=12, content_mode="story", topic="Molten Forge", use_ai=False, art_theme=forge_theme)
        pwo_arr = np.asarray(Image.open(res_pwo["cover_path"]), dtype=np.float32)
        pwf_arr = np.asarray(Image.open(res_pwf["cover_path"]), dtype=np.float32)
        assert pwo_arr[:, :, 2].mean() > pwo_arr[:, :, 0].mean() + 6.0, f"Ocean Playwright frame not blue-dominant: {pwo_arr.mean(axis=(0,1))}"
        assert pwf_arr[:, :, 0].mean() > pwf_arr[:, :, 2].mean() + 10.0, f"Forge Playwright frame not red-dominant: {pwf_arr.mean(axis=(0,1))}"

        print("ALL TESTS PASSED: workspace, 2D MP4 render, contact sheet, approval, webhook app, IST reschedule, prompts, AI usage, retries, knowledge, TTS, server-info, stick-man story mode, hook/factcheck fix, direct script edit + re-render, custom-script AI enhance + video, Real stickman-skill AI, and per-story dynamic Art Themes!")


if __name__ == "__main__":
    main()
