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
        "2) If Content Mode is 'story', anchor around a vivid named protagonist + foil/skeptic in a physical setting facing a real dilemma, visible mistake or pushback, emotional turning point, and clever payoff. "
        "If 'explain', center on a concrete everyday puzzle or counter-intuitive mechanism with visual contrasts. 3) Obey lessons.\n"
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
        "Human-Written Storytelling & Voice Rules (CRITICAL):\n"
        "- {{minWords}}-{{maxWords}} words total across 8-12 short spoken lines (~{{targetSeconds}}s). Alternate 9-14 word setups with punchy 4-8 word turn/reaction lines.\n"
        "- Open in motion: drop straight into WHO, WHERE, and WHAT went wrong in the first 2 lines using a physical action or concrete object (rainy booth, creased napkin, flashing button, glowing chip, slammed door).\n"
        "- Character contrast (when in 'story' mode): give the hero a clear goal and a skeptic/friend/rival pushing back so each scene plays like real dialogue & reaction, not a dry wikipedia summary.\n"
        "- Visual verb per line: make every line paint a fresh camera beat (walking under streetlamps, staring at a clock, leaning over a screen, pausing before a reveal).\n"
        "- Causal rhythm: connect beats naturally with 'so', 'because', 'but', 'then'. Use plain everyday words and 'setup, setup, short punch' cadence.\n"
        "- Accuracy first: every date, name, number, and technical mechanism MUST be strictly factual — never invent fake statistics or exaggerated claims.\n"
        "- Callback ending: the final line MUST echo or flip the opening image/prop.\n"
        "- Sound human: natural contractions (don't, wasn't, that's), zero hype filler ('ever wondered', 'dive in', 'delve', 'fascinating', 'game-changer', 'buckle up', 'mind-blowing', 'the truth is', 'in conclusion', 'tapestry').\n"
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
        "- Make every line feel alive and visual: sharpen physical action verbs, human emotional tension, and punchy 'setup, setup, short twist' rhythm.\n"
        "- Break cleanly into 6-14 concise visual scene lines (5-15 words per line; varied lengths for dramatic pacing; target ~{{targetSeconds}}s total, ~{{minWords}}-{{maxWords}} words).\n"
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
        "  bg: cafe | street | room | tech | elevator | office | vault | goldrush | space | diner | boardroom | desert\n"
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
        "Stick-man choreography rules: EVERY scene must directly match the exact nouns, numbers, setting, and emotion in its script line! "
        "(GPU/render/code -> bg='tech'; elevator/button -> bg='elevator'; space/planet -> bg='space'; boss/meeting -> bg='boardroom' + character 2 outfit='trench' or 'suit'; diner/coffee -> bg='cafe' or 'diner'). "
        "Keep recurring protagonists visually consistent (Hero in hoodie accent='primary', Friend/Skeptic in hoodie/trench accent='secondary'). "
        "Vary camera angles every cut (`wide` establishing -> `focus_left` hero reaction -> `focus_right` partner/diagram -> `push` climax) and animate emotions across the arc (`think` -> `shock` -> `angry` -> `celebrate`/`rich`). "
        "Use pure ASCII punctuation only (use '-' instead of em-dash). Keep labels <= 16 chars.\n"
        "IMPORTANT: Return EXACTLY 1 scene object per script line (matching line_index 0..N-1) so every visual cut matches the spoken script.\n\n"
        'Return JSON: {"scenes": [{"line_index": 0, "bg": "cafe", "cam": "wide", "chapter": "HOOK", "headline": "2-4 WORD HEADER", "elements": [...]}]}'
    ),
    "caption": (
        "Generate publishing metadata for '{{name}}'.\nScript:\n{{script}}\n{{guide}}\n\n"
        'Return JSON: {"title": "Catchy <70 char title", "description": "2-3 sentence description + hashtags", "tags": ["tag1", "tag2", ...], "coverLine": 0, "pinnedComment": "..."}'
    ),
    "art_style": (
        "You are a visionary 2D animation art director designing a UNIQUE visual style and background theme specifically for THIS story — NEVER use a generic default palette.\n"
        "Topic: {{topic}}\n"
        "Style Engine: {{style}} | Mode: {{contentMode}}\n"
        "Script:\n{{script}}\n\n"
        "Choose a bespoke mood, harmonious color palette (valid 6-digit #RRGGBB hex codes), character wardrobe palette, atmospheric particles, and custom setting motif matched 100% to the story's world and emotional tone.\n"
        "(Examples: Ocean mystery -> deep teal #082F49 / aqua #38BDF8; Golden 90s nostalgia -> amber #92400E / cream #FEF3C7; Dark thriller -> noir slate #0F172A / crimson #EF4444; Mountain survival -> crisp alpine blue #1E3A8A / frost #E0F2FE; Nature fable -> mossy emerald #064E3B / sunlight #FDE68A; Cyber GPU lab -> obsidian #090D16 / neon cyan #22D3EE).\n\n"
        "Return JSON:\n"
        "{\n"
        '  "palette_name": "2-4 word theme name",\n'
        '  "lighting": "warm_amber|noir|neon|daylight|golden_hour|emerald|oceanic|ember",\n'
        '  "atmosphere": "clean|rain|embers|snow|stars|dust|circuit",\n'
        '  "motif": "city_neon|tech_lab|cafe|boardroom|mountains|forest|ocean|study|stage_spotlight|factory|desert|cosmos|elevator",\n'
        '  "sky_top": "#101828",\n'
        '  "sky_bot": "#3B82F6",\n'
        '  "wall_top": "#1E293B",\n'
        '  "wall_bot": "#334155",\n'
        '  "floor_top": "#0F172A",\n'
        '  "accent": "#F59E0B",\n'
        '  "accent2": "#38BDF8",\n'
        '  "hero_cloth": "#FF6B5E",\n'
        '  "hero_skin": "#F8E9CC",\n'
        '  "partner_cloth": "#F6B73C",\n'
        '  "partner_skin": "#17141F",\n'
        '  "visual_note": "1 sentence describing unique setting details and background art cues"\n'
        "}"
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
