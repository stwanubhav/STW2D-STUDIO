"""Editable AI agent prompts (adapted from BitsLogicReelAutomation prompts/*.md)."""
import threading
from pathlib import Path

from . import config, ctx

_lock = threading.Lock()

DEFAULTS = {
    "research": (
        "You are a Shorts/Reels research analyst for '{{name}}' ({{niche}}).\n"
        "Analyze these competitor video metrics (or discover viral angles in this niche) and pick outliers >= {{multiple}}x channel normal.\n"
        "Already made topics (avoid duplicates): {{made}}\n"
        "Channel data:\n{{channel_data}}\n\n"
        'Return JSON: {"outliers": [{"title": "...", "channel": "...", "views": 100000, "channelNormal": 20000, "multiple": 5.0, "why": "..."}], "summary": "..."}'
    ),
    "hooks": (
        "Extract reusable opening hooks from these high-performing topics in '{{niche}}'.\n"
        "Outliers:\n{{outliers}}\n"
        "Existing hook bank:\n{{bank}}\n\n"
        'Return JSON: {"hooks": [{"hook": "...", "type": "Question|Myth Bust|Curiosity Gap|Contrast", "sourceTitle": "...", "topic": "2-6 word topic"}]}'
    ),
    "strategy": (
        "You are the creative strategist for '{{name}}' ({{niche}}). Audience: {{audience}}.\n"
        "Content Mode: {{contentMode}} ('story' = vivid character-driven story; 'explain' = crisp how-it-works explainer).\n"
        "Pick ONE compelling video idea.\n"
        "Rules: 1) Prefer status 'proven' or 'remix', never repeat 'made'. "
        "2) If Content Mode is 'story', shape it around a real person, inventor, or relatable everyday character facing a concrete problem, mistake, turning point, and clever payoff. "
        "If 'explain', focus on a counter-intuitive visual mechanism. 3) Obey lessons.\n"
        "Requested topic override (if non-empty, use this!): {{custom_topic}}\n"
        "Content map:\n{{map}}\n"
        "Lessons learned:\n{{lessons}}\n"
        "Outliers:\n{{outliers}}\n\n"
        'Return JSON: {"topic": "...", "angle": "...", "twist": "...", "why": "..."}'
    ),
    "script": (
        "Write a tight, human-sounding 2D animated short-form script for '{{name}}'.\n"
        "Content Mode: {{contentMode}}\n"
        "Topic: {{topic}}\nAngle: {{angle}}\nTwist: {{twist}}\n"
        "Opening style ({{hookType}}) — structure reference ONLY (line 0 MUST be 100% about '{{topic}}'; NEVER pull in unrelated objects/stories from this example): {{hook}}\n"
        "Structure:\n{{modeRules}}\n"
        "Human-Written Voice Rules (CRITICAL):\n"
        "- {{minWords}}-{{maxWords}} words total across 8-12 short spoken lines (~{{targetSeconds}}s). Keep each line 8-14 words so captions and scene cuts stay crisp.\n"
        "- Clarity first: viewers must know WHO and WHAT the video is about in the first 2 lines. Use plain, everyday words a 12-year-old grasps instantly.\n"
        "- Causal rhythm: link beats cleanly with 'so', 'because', 'but', 'then'. Use concrete daily-life analogies and 'setup, setup, short punch' pacing.\n"
        "- Accuracy first: every date, name, number, and technical mechanism MUST be strictly factual — never invent fake statistics or exaggerated claims.\n"
        "- Callback ending: the final line should clearly echo or reframe the opening image.\n"
        "- Sound like a real person talking to a friend: natural contractions (don't, wasn't, that's), concrete physical moments, and varied line lengths.\n"
        "- NEVER use AI filler or hype phrases: no 'ever wondered', 'dive in', 'delve', 'fascinating', 'game-changer', 'buckle up', 'mind-blowing', 'the truth is', 'here is the catch', 'in conclusion', or 'tapestry'.\n"
        "- Use pure ASCII punctuation (- or , instead of em-dash).\n"
        "- Obey lessons: {{lessons}}\n{{feedback}}\n\n"
        'Return JSON: {"slug": "kebab-case-slug", "title": "Natural curiosity title", "lines": ["line 0", "line 1", ...]}'
    ),
    "enhance_script": (
        "You are a human script polisher for '{{name}}' ({{style}}, {{contentMode}} mode).\n"
        "The creator wrote this script:\n"
        "\"\"\"\n{{custom_script}}\n\"\"\"\n\n"
        "Optional title/topic note: {{custom_topic}}\n"
        "Rules (CRITICAL - STAY 100% TRUE TO THE CREATOR'S SCRIPT):\n"
        "- Keep ALL of the creator's characters, story beats, facts, numbers, and sequence intact. NEVER change the subject or invent contradictory plot points.\n"
        "- Enhance spoken rhythm, clarity, opening hook punchiness, and natural conversational flow so it sounds genuinely human.\n"
        "- Break cleanly into 6-14 concise visual scene lines (8-16 words per line; target ~{{targetSeconds}}s total, ~{{minWords}}-{{maxWords}} words when matching the draft length).\n"
        "- NEVER use AI hype/filler phrases ('ever wondered', 'dive in', 'delve', 'fascinating', 'game-changer', 'buckle up', 'mind-blowing', 'in conclusion', 'tapestry').\n"
        "- Use pure ASCII punctuation (- or , instead of em-dash).\n\n"
        'Return JSON: {"slug": "kebab-case-slug", "title": "Natural title matching the script", "lines": ["line 0", "line 1", ...]}'
    ),
    "factcheck": (
        "Fact-check every factual claim, number, and technical/historical attribution in this script for '{{topic}}'.\n"
        "Rules:\n"
        "- Mark severity 'major' ONLY for clearly false facts, wrong numbers, or broken physics/engineering claims.\n"
        "- Visual metaphors and analogies (e.g. 'like trucks hauling bricks', 'like a human chain') are NOT factual errors; mark wording tweaks as 'minor' or omit.\n"
        "- Give concrete, accurate fixes so a single revision cleanly resolves every 'major' flag.\n"
        "Script:\n{{script}}\n\n"
        'Return JSON: {"pass": true/false, "flags": [{"line": "...", "problem": "...", "fix": "...", "severity": "major|minor"}], "sources": ["brief source/reasoning"]}'
    ),
    "scenes": (
        "You are a viral Shorts 2D cartoon director. Turn each script line into a vivid 9:16 vertical animated scene.\n"
        "Theme style: {{style}} | Content Mode: {{contentMode}}\n"
        "Script lines:\n{{script}}\n\n"
        "For 'stick-man' style, set each scene's `bg` set and `cam` framing to match the beat:\n"
        "  bg: cafe | street | room | office | vault | goldrush | space | diner | boardroom | desert\n"
        "  cam: wide | push | pull | focus_left | focus_right\n"
        "Available 2D primitives for each scene's `elements` array (2 to 3 elements per scene):\n"
        "- {\"kind\": \"stickman\", \"x\": 0.25, \"y\": 0.585, \"pose\": \"wave|point|walk|run|think|celebrate|shock|rich\", \"facing\": \"right|left\", \"speech\": \"1-3 word bubble\", \"outfit\": \"hoodie|jacket|suit|apron|trench\", \"hat\": \"crown|fedora|cap|hardhat|hair|none\", \"glasses\": true, \"mood\": \"normal|rich|angry|shock|think|celebrate\", \"accent\": \"primary|secondary\"}\n"
        "- {\"kind\": \"screen\", \"x\": 0.68, \"y\": 0.30, \"label\": \"MONITOR TITLE\", \"value\": \"$5 TRILLION\"}\n"
        "- {\"kind\": \"board\", \"x\": 0.34, \"y\": 0.30, \"label\": \"ORG CHART\", \"items\": [\"CEO\", \"VP\", \"CTO\"]}\n"
        "- {\"kind\": \"calendar\", \"x\": 0.68, \"y\": 0.30, \"label\": \"YEAR\", \"value\": \"2026\"}\n"
        "- {\"kind\": \"card\", \"x\": 0.5, \"y\": 0.28, \"w\": 0.68, \"h\": 0.15, \"label\": \"SHORT LABEL\", \"sub\": \"detail\", \"icon\": \"chip|globe|lock|bolt|brain|rocket|clock|eye|warn|check|device\", \"accent\": \"primary|secondary|good|warn\"}\n"
        "- {\"kind\": \"arrow\", \"x1\": 0.3, \"y1\": 0.35, \"x2\": 0.7, \"y2\": 0.35, \"label\": \"signal\"}\n"
        "- {\"kind\": \"orbit\", \"x\": 0.5, \"y\": 0.42, \"r\": 0.16, \"icon\": \"globe\", \"nodes\": 4, \"label\": \"SYSTEM\"}\n"
        "- {\"kind\": \"bars\", \"x\": 0.34, \"y\": 0.48, \"values\": [30, 65, 95], \"labels\": [\"A\", \"B\", \"C\"]}\n"
        "- {\"kind\": \"stat\", \"x\": 0.5, \"y\": 0.30, \"value\": \"1,000x\", \"label\": \"FASTER\", \"accent\": \"secondary\"}\n"
        "- {\"kind\": \"meter\", \"x\": 0.67, \"y\": 0.48, \"pct\": 85, \"label\": \"EFFICIENCY\"}\n"
        "Stick-man rules: If style is 'stick-man', EVERY scene must directly match the exact nouns, numbers, setting, and emotion in its script line! "
        "(Example: if a line mentions 2006 or GPU -> bg='vault' + screen value='2006'; if a boss/meeting -> bg='boardroom' + character 2 outfit='suit'; if diner/coffee -> bg='diner'). "
        "Keep recurring protagonists visually consistent across scenes (same outfit/glasses/hat). "
        "Mix 1-character + story prop (`screen`/`board`/`calendar`/`bars`) scenes (character at x=0.25 or 0.75, prop on opposite side) "
        "with 2-character interaction/dialogue scenes (char A x=0.24 facing right, char B x=0.76 facing left, optional small prop at x=0.5, y=0.28). "
        "Use pure ASCII punctuation only (use '-' instead of em-dash). Keep labels <= 16 chars.\n"
        "IMPORTANT: Return EXACTLY 1 scene object per script line (matching line_index 0..N-1) so every visual cut matches the spoken script.\n\n"
        'Return JSON: {"scenes": [{"line_index": 0, "bg": "cafe", "cam": "wide", "chapter": "HOOK", "headline": "2-4 WORD HEADER", "elements": [...]}]}'
    ),
    "caption": (
        "Generate publishing metadata for '{{name}}'.\nScript:\n{{script}}\n{{guide}}\n\n"
        'Return JSON: {"title": "Catchy <70 char title", "description": "2-3 sentence description + hashtags", "tags": ["tag1", "tag2", ...], "coverLine": 0, "pinnedComment": "..."}'
    ),
    "reply": (
        "Draft short replies in this voice: {{voice}}\nVideo: {{title}}\n{{guideRule}}\nComments:\n{{comments}}\n\n"
        'Return JSON: {"replies": [{"id": "...", "skip": false, "reply": "..."}]}'
    ),
    "remix": (
        "Our video '{{title}}' was a HIT ({{multiple}}x normal views)!\nScript:\n{{script}}\n"
        "Generate 3 fresh opening hooks to remake this winning topic from new angles.\n"
        'Return JSON: {"hooks": [{"hook": "...", "type": "..."}]}'
    ),
    "lesson": (
        "Our video flopped ({{multiple}}x normal): {{flop}}\nRecent history:\n{{others}}\nExisting lessons:\n{{lessons}}\n"
        'Write ONE concise actionable rule for future scripts.\nReturn JSON: {"lesson": "..."}'
    ),
}


def _dir() -> Path:
    d = config.DATA_DIR / "prompts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def all_prompts() -> dict[str, str]:
    out = {}
    d = _dir()
    for k, default_txt in DEFAULTS.items():
        p = d / f"{k}.md"
        if p.exists():
            out[k] = p.read_text(encoding="utf-8")
        else:
            out[k] = default_txt
    return out


def get(name: str) -> str:
    p = _dir() / f"{name}.md"
    if p.exists():
        return p.read_text(encoding="utf-8")
    return DEFAULTS.get(name, "")


def save(name: str, content: str):
    if name not in DEFAULTS:
        raise ValueError("Unknown prompt key")
    with _lock:
        (_dir() / f"{name}.md").write_text(str(content or "").strip() + "\n", encoding="utf-8")
    ctx.bump()


def reset(name: str):
    if name not in DEFAULTS:
        raise ValueError("Unknown prompt key")
    with _lock:
        p = _dir() / f"{name}.md"
        if p.exists():
            p.unlink()
    ctx.bump()


def render(prompt_key: str, **vars) -> str:
    txt = get(prompt_key)
    for k, v in vars.items():
        txt = txt.replace("{{" + k + "}}", str(v if v is not None else ""))
    return txt
