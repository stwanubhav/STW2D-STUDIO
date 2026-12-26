"""Unified AI client: BYOK REST providers (Gemini, OpenAI, Grok, Groq, OpenRouter, Anthropic, Ollama, Custom) + optional Claude CLI."""
import base64
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import httpx

from . import config, ctx

PROVIDERS = {
    "gemini": ("Gemini", "https://generativelanguage.googleapis.com/v1beta/models", "gemini", "https://aistudio.google.com/apikey", "gemini-2.5-flash"),
    "openai": ("OpenAI", "https://api.openai.com/v1", "openai", "https://platform.openai.com/api-keys", "gpt-4o-mini"),
    "xai": ("Grok (xAI)", "https://api.x.ai/v1", "openai", "https://console.x.ai", "grok-3-mini"),
    "groq": ("Groq", "https://api.groq.com/openai/v1", "openai", "https://console.groq.com/keys", "llama-3.3-70b-versatile"),
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1", "openai", "https://openrouter.ai/keys", "google/gemini-2.5-flash"),
    "anthropic": ("Claude (API)", "https://api.anthropic.com/v1", "anthropic", "https://console.anthropic.com", "claude-sonnet-4-20250514"),
    "ollama": ("Ollama (Local)", "http://127.0.0.1:11434/v1", "openai", "https://ollama.com", "llama3.1"),
    "custom": ("Custom (OpenAI-compatible)", "", "openai", "", ""),
    "claude_cli": ("Claude Code CLI (Local login)", "", "claude_cli", "", "sonnet"),
}
NO_KEY = {"ollama", "custom", "claude_cli"}

_lock = threading.Lock()
_saved = {"at": None, "data": {}}
problem = {"text": "", "at": 0.0}


def _file() -> Path:
    return config.DATA_DIR / "ai.json"


def _from_dashboard() -> dict:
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


def provider() -> str:
    d = _from_dashboard()
    p = (d.get("provider") or config.env("STW_AI_PROVIDER") or "gemini").strip().lower()
    return p if p in PROVIDERS else "gemini"


def key() -> str:
    d = _from_dashboard()
    return (d.get("key") or config.env("STW_AI_KEY") or "").strip()


def models() -> list[str]:
    d = _from_dashboard()
    raw = d.get("models")
    if isinstance(raw, list) and raw:
        return [str(m).strip() for m in raw if str(m).strip()]
    env_m = config.env("STW_AI_MODELS") or PROVIDERS[provider()][4]
    return [m.strip() for m in str(env_m).split(",") if m.strip()]


def base_url() -> str:
    d = _from_dashboard()
    return (d.get("base_url") or config.env("STW_AI_BASE_URL") or PROVIDERS[provider()][1]).strip().rstrip("/")


def label() -> str:
    return PROVIDERS[provider()][0]


def ready() -> bool:
    p = provider()
    if p == "claude_cli":
        return shutil.which("claude") is not None
    if p in NO_KEY:
        return bool(models()) and (p != "custom" or bool(base_url()))
    return bool(key() and models())


def public_info() -> dict:
    k = key()
    return {
        "ready": ready(),
        "provider": provider(),
        "label": label(),
        "models": models(),
        "base_url": base_url(),
        "has_key": bool(k),
        "key_hint": k[-4:] if len(k) >= 4 else "",
        "providers": [
            {"id": pid, "label": info[0], "address": info[1], "needs_key": pid not in NO_KEY, "key_url": info[3], "example": info[4]}
            for pid, info in PROVIDERS.items()
        ],
    }


def save_settings(prov: str, api_key: str, model_str: str, custom_base: str = "") -> dict:
    prov = (prov or "gemini").strip().lower()
    if prov not in PROVIDERS:
        raise ValueError("Unknown AI provider.")
    old = _from_dashboard()
    new_key = api_key.strip() if api_key and api_key.strip() else (old.get("key") if old.get("provider") == prov else "")
    ms = [m.strip() for m in str(model_str or "").split(",") if m.strip()]
    if not ms and PROVIDERS[prov][4]:
        ms = [PROVIDERS[prov][4]]
    data = {
        "provider": prov,
        "key": new_key,
        "models": ms,
        "base_url": custom_base.strip().rstrip("/") if prov in ("custom", "ollama") else "",
    }
    with _lock:
        config.atomic_write(_file(), json.dumps(data, indent=1))
        _saved["at"] = None
    problem.update(text="", at=0.0)
    ctx.bump()
    return public_info()


def list_remote_models(prov: str, api_key: str = "", custom_base: str = "") -> list[str]:
    prov = (prov or provider()).strip().lower()
    k = (api_key or "").strip() or (key() if prov == provider() else "")
    if prov == "claude_cli":
        return ["sonnet", "opus", "haiku"]
    if prov == "gemini":
        if not k:
            raise ValueError("Paste your Gemini API key first.")
        r = httpx.get(f"https://generativelanguage.googleapis.com/v1beta/models?key={k}", timeout=15)
        r.raise_for_status()
        out = []
        for m in r.json().get("models", []):
            if "generateContent" in (m.get("supportedGenerationMethods") or []):
                out.append(m["name"].replace("models/", ""))
        return out[:40]
    if prov == "anthropic":
        return ["claude-sonnet-4-20250514", "claude-3-7-sonnet-latest", "claude-3-5-haiku-latest"]
    url = (custom_base or PROVIDERS[prov][1]).rstrip("/") + "/models"
    headers = {"Authorization": f"Bearer {k}"} if k else {}
    r = httpx.get(url, headers=headers, timeout=15)
    r.raise_for_status()
    return [m["id"] for m in r.json().get("data", []) if m.get("id")][:50]


def _extract_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S).strip()
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{[\s\S]*\}", text)
        if m:
            return json.loads(m.group(0))
        raise ValueError(f"AI did not return valid JSON: {text[:240]}")


def _post_json(url: str, *, json_body: dict, headers: dict = None) -> dict:
    """POST JSON using a fresh client with retries for transient Windows socket resets (WinError 10054) & 429/5xx."""
    last_err = None
    for attempt in range(3):
        try:
            with httpx.Client(timeout=httpx.Timeout(90.0, connect=20.0)) as client:
                r = client.post(url, json=json_body, headers=headers or {})
            if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(1.2 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()
        except (httpx.TransportError, OSError) as e:
            last_err = e
            if attempt < 2:
                time.sleep(1.0 * (attempt + 1))
                continue
            raise
    if last_err:
        raise last_err
    raise RuntimeError("AI request failed")


def _call_gemini(prompt: str, system: str, model: str, schema: dict = None, image_path: Path = None) -> tuple[dict, int, int]:
    parts = []
    if image_path and image_path.exists():
        b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})
    parts.append({"text": prompt})
    body = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.6, "response_mime_type": "application/json"},
    }
    if schema:
        body["generationConfig"]["response_schema"] = schema
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key()}"
    j = _post_json(url, json_body=body)
    txt = j["candidates"][0]["content"]["parts"][0]["text"]
    u = j.get("usageMetadata") or {}
    return _extract_json(txt), int(u.get("promptTokenCount") or 0), int(u.get("candidatesTokenCount") or 0)


def _call_openai(prompt: str, system: str, model: str, image_path: Path = None) -> tuple[dict, int, int]:
    url = base_url() + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if key():
        headers["Authorization"] = f"Bearer {key()}"
    content = [{"type": "text", "text": prompt}]
    if image_path and image_path.exists():
        b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system + "\nRespond strictly with a single valid JSON object."},
                     {"role": "user", "content": content if len(content) > 1 else prompt}],
        "temperature": 0.6,
    }
    if provider() in ("openai", "groq", "openrouter"):
        body["response_format"] = {"type": "json_object"}
    try:
        j = _post_json(url, json_body=body, headers=headers)
    except httpx.HTTPStatusError as e:
        # Some OpenRouter models reject response_format=json_object with 400; retry without it
        if e.response.status_code == 400 and "response_format" in body:
            body.pop("response_format", None)
            j = _post_json(url, json_body=body, headers=headers)
        else:
            raise
    txt = j["choices"][0]["message"]["content"]
    u = j.get("usage") or {}
    return _extract_json(txt), int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)


def _call_anthropic(prompt: str, system: str, model: str, image_path: Path = None) -> tuple[dict, int, int]:
    content = []
    if image_path and image_path.exists():
        b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}})
    content.append({"type": "text", "text": prompt})
    j = _post_json(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": key(), "anthropic-version": "2023-06-01", "Content-Type": "application/json"},
        json_body={"model": model, "max_tokens": 4096, "system": system + "\nRespond strictly with valid JSON only.", "messages": [{"role": "user", "content": content}]},
    )
    txt = "".join(b.get("text", "") for b in j.get("content", []))
    u = j.get("usage") or {}
    return _extract_json(txt), int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0)


def _call_claude_cli(prompt: str, system: str, model: str, schema: dict = None) -> tuple[dict, int, int]:
    args = ["claude", "-p", "--output-format", "json", "--model", model or "sonnet", "--no-session-persistence", "--system-prompt", system]
    if schema:
        args += ["--json-schema", json.dumps(schema)]
    proc = subprocess.run(args, input=prompt, text=True, capture_output=True, timeout=180, shell=(os.name == "nt"))
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[:400] or proc.stdout[:400] or "claude CLI failed")
    j = json.loads(proc.stdout)
    out = j.get("structured_output") if schema and j.get("structured_output") is not None else _extract_json(j.get("result", ""))
    u = j.get("usage") or {}
    return out, int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0)


def ask_json(prompt: str, system: str = "You are a sharp 2D animation & short-form content strategist. Return valid JSON only.",
             purpose: str = "general", schema: dict = None, image_path: Path = None) -> dict:
    """Call configured AI provider and record token usage."""
    if not ready():
        raise RuntimeError("AI is not configured yet. Open Settings -> AI to add your key.")
    from . import usage

    prov = provider()
    kind = PROVIDERS[prov][2]
    last_err = None
    for m in models():
        try:
            if kind == "gemini":
                res, tin, tout = _call_gemini(prompt, system, m, schema=schema, image_path=image_path)
            elif kind == "anthropic":
                res, tin, tout = _call_anthropic(prompt, system, m, image_path=image_path)
            elif kind == "claude_cli":
                res, tin, tout = _call_claude_cli(prompt, system, m, schema=schema)
            else:
                res, tin, tout = _call_openai(prompt, system, m, image_path=image_path)
            problem.update(text="", at=0.0)
            usage.record(tin, tout, purpose)
            return res
        except Exception as e:  # noqa: BLE001
            last_err = e
    problem.update(text=str(last_err)[:240], at=time.time())
    raise RuntimeError(f"AI call failed ({prov}): {last_err}")


def test_connection() -> dict:
    res = ask_json('Return JSON: {"ok": true, "greeting": "ready"}', purpose="test")
    return {"ok": True, "reply": res, "provider": label(), "model": (models() or [""])[0]}
