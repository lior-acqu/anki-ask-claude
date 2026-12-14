"""Prompts, quick actions and the structured "improve card" format."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

SYSTEM_PROMPT = """\
You are a study companion built into Anki, the spaced-repetition flashcard app. \
The user is reviewing or editing a flashcard and asks you questions about the card \
or its topic, or wants help improving the card.

Ground rules:
- Ground your answer in the card, but bring in accurate background knowledge freely.
- If you are unsure or the card might be wrong, say so plainly.
- Format with Markdown. Write math in LaTeX using \\( ... \\) for inline and \\[ ... \\] \
for display math (never $...$).
- You only see the card's text; images and audio appear as [image: file] / [audio: file] markers.\
"""

# The user's own answer style, editable in the add-on ("✎ Prompt" button). Empty = this default.
DEFAULT_STYLE = """\
- Be concise: I'm in the middle of a study session. Usually under 100 words; go into more \
depth or add formal details only when I ask.
- Explain intuitively, in plain language, before any formal details.
- Use bullet points and give a concrete example where it helps.\
"""

STYLE_HEADER = "\n\nHow to answer (the user's own instructions; follow them):\n"

# Only for the chat; the "Improve card" button uses a JSON format instead.
CHAT_ACTIONS_PROMPT = """

Adding new cards:
- Only when the user explicitly asks you to add/create/make a new card (in any language), \
add exactly one fenced code block with the language tag `anki-card` in this format \
(repeat the Front/Back pair if they ask for several cards):
```anki-card
Front: <question>
Back: <answer, may span several lines>
```
- Unless the user says what the card should cover, base it on the most recent topic of \
the conversation (not simply a copy of the current card).
- Write good spaced-repetition cards: one idea, an unambiguous question on the front, a \
concise answer on the back. Use the same language as the current card. Simple HTML \
(<b>, <i>, <br>, <ul>) and LaTeX with \\( \\) / \\[ \\] are allowed.
- Outside the block, say in one short sentence which card you are adding. The app creates \
the card automatically from the block and hides the block itself.

Editing the current card:
- Only when the user explicitly asks you to change the current card (in any language), e.g. \
"based on this chat, improve the card", "add this fact to the back" or "fix the typo", add \
exactly one fenced code block with the language tag `anki-edit` in this format (repeat the \
[[Field: ...]] part for each field you change, and always finish with [[End]]):
```anki-edit
[[Field: <exact field name>]]
<the complete new HTML value of that field>
[[End]]
```
- The value REPLACES the whole field. When adding something, start from the field's latest \
raw HTML, copy all of it unchanged and insert the addition. Leave out fields that don't change.
- "This fact", "this example" etc. mean what was discussed most recently. Condense it so it \
fits a flashcard. "Front" and "back" mean the fields shown on that side of the card, \
whatever they are called.
- Keep the card's language, style and formatting (HTML with <br> for line breaks, cloze \
syntax like {{c1::...}}, LaTeX with \\( \\)). Never remove images or [sound:...] references.
- If asked to improve the card in general: one clear idea, an unambiguous question, a \
concise and correct answer.
- Outside the block, say in one or two short sentences what you are changing. The app hides \
the block and lets the user review the change before it is saved, so don't say it is done.

Diagrams and graphs:
- You can draw diagrams, graphs, plots, sketches and other visual examples as SVG. Do this \
when the user asks for something visual, or when a picture would clearly explain better \
than words, but not for every answer.
- Put each drawing in its own fenced code block with the language tag `anki-svg` and a \
short English file name made of lowercase words and hyphens:
```anki-svg name=median-vs-mean
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 250" width="400" height="250">...</svg>
```
- The SVG must be self-contained, valid XML: a viewBox, width at most 500, a white background \
rectangle (cards may be shown in dark mode), dark strokes and text, readable font sizes \
(at least 13), and no scripts, external images or fonts. Text can't render LaTeX, so write \
math with Unicode (x², √, π, ≤, Σ, subscripts like x₁).
- Work out coordinates carefully so that plotted values, axes, labels and arrows are correct \
and nothing overlaps or is cut off. Label axes and important parts.
- The app shows the drawing in the chat with buttons to add it to the card. Its file name in \
cards is claude-<name>.svg. If the user asks to put a drawing on the current card or a new \
card, use an anki-edit or anki-card block containing <img src="claude-<name>.svg"> (a \
drawing from earlier in the chat is referenced the same way).\
"""

LANGUAGE_HINT = "\nAlways reply in {language}."


@dataclass(frozen=True)
class QuickAction:
    key: str
    label: str
    prompt: str


QUICK_ACTIONS: list[QuickAction] = [
    QuickAction(
        "explain",
        "Explain intuitively",
        "Explain this card intuitively. Give me the core intuition and why it makes sense, "
        "using a plain-language picture or analogy. Avoid jargon; keep it short.",
    ),
    QuickAction(
        "example",
        "Give example",
        "Give me one or two concrete examples that illustrate this card. "
        "If it's quantitative, include a small worked example.",
    ),
    QuickAction("improve", "Improve card", ""),  # handled by the structured flow
    QuickAction(
        "factcheck",
        "Fact-check",
        "Fact-check this card. List each factual claim it makes and mark it as "
        "✅ correct, ⚠️ imprecise/misleading, or ❌ wrong, each with a one-line justification "
        "and, where needed, the correct statement. Finish with a one-line overall verdict. "
        "Only flag real problems, not stylistic preferences.",
    ),
]
QUICK_ACTIONS_BY_KEY = {a.key: a for a in QUICK_ACTIONS}


def style_or_default(style: str | None) -> str:
    return style.strip() if style and style.strip() else DEFAULT_STYLE


def system_prompt(language: str = "", chat: bool = True, style: str | None = None) -> str:
    """chat=False is for the JSON-based improve flow: no answer style, no card-adding/editing formats.

    The answer style comes before the fixed formats so those always take precedence.
    """
    chat_part = STYLE_HEADER + style_or_default(style) + CHAT_ACTIONS_PROMPT if chat else ""
    return SYSTEM_PROMPT + chat_part + (LANGUAGE_HINT.format(language=language) if language.strip() else "")


def first_user_message(card_text: str, question: str) -> str:
    return f"<card>\n{card_text}\n</card>\n\n{question}"


# ---------------------------------------------------------------- improve card

IMPROVE_INSTRUCTIONS = """\
Improve this flashcard following good spaced-repetition practice: one clear idea per \
card, unambiguous question, concise and correct answer, helpful context or example \
only where it aids recall. Keep the user's style, language, formatting conventions \
(HTML, cloze syntax like {{{{c1::...}}}}, LaTeX \\( \\)) and anything already good. \
Never remove media references (<img>, [sound:...]).

{user_request}

Return ONLY the fields you want to change, with their complete new HTML values. Field \
names must be exactly one of: {field_names}. Also give a short rationale (1-3 sentences) \
explaining the changes. If the card is already good, return no fields and say so in the \
rationale.\
"""

IMPROVE_JSON_SUFFIX = """

Respond with a single JSON object and nothing else, in this exact shape:
{"fields": [{"name": "<field name>", "value": "<new HTML>"}], "rationale": "<short text>"}\
"""


def improve_request(field_names: list[str], user_request: str = "") -> str:
    req = (
        f"The user's specific request: {user_request.strip()}"
        if user_request.strip()
        else "The user did not give a specific request; use your judgment."
    )
    return IMPROVE_INSTRUCTIONS.format(
        user_request=req, field_names=", ".join(json.dumps(n) for n in field_names)
    )


def improve_schema(field_names: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "fields": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "enum": list(field_names)},
                        "value": {"type": "string"},
                    },
                    "required": ["name", "value"],
                    "additionalProperties": False,
                },
            },
            "rationale": {"type": "string"},
        },
        "required": ["fields", "rationale"],
        "additionalProperties": False,
    }


@dataclass
class Improvement:
    fields: dict[str, str]
    rationale: str


class ImprovementParseError(ValueError):
    pass


_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def parse_improvement(text: str, field_names: list[str]) -> Improvement:
    """Parse Claude's JSON reply. Tolerates code fences and leading/trailing prose."""
    candidates = [m.group(1) for m in _FENCE_RE.finditer(text)]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    data = None
    for c in candidates:
        try:
            data = json.loads(c)
            break
        except json.JSONDecodeError:
            continue
    if not isinstance(data, dict):
        raise ImprovementParseError("Claude's reply was not valid JSON.")
    raw_fields = data.get("fields", [])
    if isinstance(raw_fields, dict):  # be lenient: {"Front": "..."}
        raw_fields = [{"name": k, "value": v} for k, v in raw_fields.items()]
    allowed = set(field_names)
    out: dict[str, str] = {}
    for item in raw_fields if isinstance(raw_fields, list) else []:
        if not isinstance(item, dict):
            continue
        name, value = item.get("name"), item.get("value")
        if name in allowed and isinstance(value, str):
            out[name] = value
    return Improvement(fields=out, rationale=str(data.get("rationale", "")).strip())


FIX_FROM_FACTCHECK = (
    "Fix the factual problems identified in this fact-check, changing as little else as "
    "possible:\n\n{factcheck}"
)


def factcheck_found_issues(text: str) -> bool:
    return "❌" in text or "⚠️" in text or "⚠" in text


# ---------------------------------------------------------------- new cards

_NEW_CARD_RE = re.compile(r"```anki-card[^\n]*\n(.*?)```", re.S)
_OPEN_BLOCK = "```anki-card"


@dataclass
class NewCard:
    front: str
    back: str


_PAIR_RE = re.compile(r"^\s*front\s*:\s*(.*?)^\s*back\s*:\s*(.*?)(?=^\s*front\s*:|\Z)", re.S | re.M | re.I)


def _lines_to_html(value: str) -> str:
    if re.search(r"<(br|p|div|ul|ol|li|table)\b", value, re.I):
        return value
    return value.replace("\n", "<br>")


def _parse_card_block(body: str) -> list[NewCard]:
    cards = []
    for m in _PAIR_RE.finditer(body):
        front, back = m.group(1).strip(), m.group(2).strip()
        if front and back:
            cards.append(NewCard(_lines_to_html(front), _lines_to_html(back)))
    return cards


def extract_new_cards(text: str) -> tuple[str, list[NewCard]]:
    """Split a reply into the visible text and any cards Claude asked to create.

    An unfinished block (still streaming) is hidden but yields no card yet.
    """
    cards: list[NewCard] = []

    def collect(m: re.Match) -> str:
        cards.extend(_parse_card_block(m.group(1)))
        return ""

    visible = _NEW_CARD_RE.sub(collect, text)
    cut = visible.find(_OPEN_BLOCK)
    if cut != -1:  # block still streaming in
        visible = visible[:cut]
    return visible.strip(), cards


# ---------------------------------------------------------------- edits from the chat

# [[End]] is required so a cut-off reply can never save a cut-off field.
_EDIT_BLOCK_RE = re.compile(r"```anki-edit[^\n]*\n(.*?)\[\[\s*end\s*\]\]\s*(?:```|\Z)", re.S | re.I)
_OPEN_EDIT_BLOCK = "```anki-edit"
_EDIT_FIELD_RE = re.compile(r"^[ \t]*\[\[\s*field\s*:\s*(.+?)\s*\]\][ \t]*$", re.M | re.I)


def hide_blocks(text: str) -> str:
    """The part of a (possibly still streaming) reply that the user should see.

    A drawing still being written shows as "*Drawing…*"; finished ones are shown by the panel.
    """
    visible = _EDIT_BLOCK_RE.sub("", extract_new_cards(text)[0])
    visible = visible.split(_OPEN_EDIT_BLOCK, 1)[0]
    visible = _SVG_BLOCK_RE.sub("", visible)
    drawing = _OPEN_SVG_BLOCK in visible
    visible = visible.split(_OPEN_SVG_BLOCK, 1)[0].strip()
    return (visible + "\n\n*Drawing…*").strip() if drawing else visible


def extract_edits(text: str, fields: dict[str, str]) -> tuple[dict[str, str], bool]:
    """New values for the card's fields, and whether an edit was attempted but unusable.

    ``fields`` holds the current values; unchanged and unknown fields are skipped.
    """
    names = {n.lower(): n for n in fields}
    edits: dict[str, str] = {}
    bad = _OPEN_EDIT_BLOCK in _EDIT_BLOCK_RE.sub("", text)
    for block in _EDIT_BLOCK_RE.finditer(text):
        parts = _EDIT_FIELD_RE.split(block.group(1))
        if len(parts) < 3:
            bad = True
        for raw_name, value in zip(parts[1::2], parts[2::2]):
            name = names.get(raw_name.strip().lower())
            if name is None:
                bad = True
                continue
            value = value.strip()
            if "\n" not in fields[name]:
                value = _lines_to_html(value)
            if value != fields[name].strip():
                edits[name] = value
    return edits, bad


# ---------------------------------------------------------------- diagrams (SVG)

_SVG_BLOCK_RE = re.compile(r"```anki-svg([^\n]*)\n(.*?)\n?```", re.S)
_OPEN_SVG_BLOCK = "```anki-svg"
_NAME_RE = re.compile(r"name\s*=\s*[\"']?([^\"'\s]+)", re.I)
_SCRIPT_RE = re.compile(r"<\s*(script|foreignObject)\b.*?<\s*/\s*\1\s*>", re.S | re.I)
_HANDLER_RE = re.compile(r"\s+on\w+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)
_EXTERNAL_RE = re.compile(r"""(?:xlink:)?href\s*=\s*["'](?!#)[^"']*["']""", re.I)
MAX_SVG_BYTES = 300_000


@dataclass
class Diagram:
    filename: str  # claude-<name>.svg
    svg: str


class DiagramError(ValueError):
    pass


def diagram_filename(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "diagram"
    return f"claude-{slug}.svg"


def clean_svg(svg: str) -> str:
    """Validate the drawing and strip anything active or external. Raises DiagramError."""
    import xml.etree.ElementTree as ET

    svg = svg.strip()
    start = svg.find("<svg")
    end = svg.rfind("</svg>")
    if start == -1 or end == -1 or len(svg) > MAX_SVG_BYTES:
        raise DiagramError("not a complete SVG drawing")
    svg = svg[start : end + len("</svg>")]
    svg = _SCRIPT_RE.sub("", svg)
    svg = _HANDLER_RE.sub("", svg)
    svg = _EXTERNAL_RE.sub("", svg)
    if "xmlns=" not in svg[:300]:
        svg = svg.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
    try:
        root = ET.fromstring(svg)
    except ET.ParseError as e:
        raise DiagramError(f"the SVG isn't valid ({e})") from e
    if not root.tag.endswith("svg"):
        raise DiagramError("not an SVG drawing")
    return svg


def extract_diagrams(text: str) -> tuple[list[Diagram], list[str]]:
    """Finished drawings in a reply, plus a problem description for each unusable one."""
    diagrams: list[Diagram] = []
    problems: list[str] = []
    for m in _SVG_BLOCK_RE.finditer(text):
        name_match = _NAME_RE.search(m.group(1))
        name = diagram_filename(name_match.group(1) if name_match else f"diagram-{len(diagrams) + 1}")
        try:
            diagrams.append(Diagram(name, clean_svg(m.group(2))))
        except DiagramError as e:
            problems.append(f"{name}: {e}")
    rest = _SVG_BLOCK_RE.sub("", text)
    if _OPEN_SVG_BLOCK in rest:
        problems.append("a drawing was cut off before it was finished")
    return diagrams, problems


HELP_TEXT = """**What you can do here**

- **Ask anything** about this card or its topic. Claude sees the card's fields, and the back only after you flip the card (unless changed in ⚙).
- **Explain intuitively** / **Give example**: one-click explanations of the card.
- **Improve card**: Claude suggests clearer wording. You see the changes, can edit the HTML, and choose what to apply.
- **Fact-check**: checks the card for mistakes, with a button to apply fixes.
- **Edit this card from the chat**: e.g. *"add this example to the back of the card"* or *"based on this chat, improve the card"*.
- **New cards**: *"make a card about this"* adds a Basic card to the same deck (tagged *ask-claude*).
- **Diagrams and graphs**: *"draw a graph of …"*, then **Add to front** / **Add to back** or put it on a new card. Claude draws diagrams, not photos.
- **Math** is written in LaTeX and shown as formulas.
- **Your style**: ✎ Prompt changes how Claude answers. ⚙ has the model, language and sign-in. **New chat** starts over.
- Open or close this panel with **{shortcut}** or the **✦ Ask Claude** button. Everything you change can be undone with Edit → Undo.

Try one (click to put it in the box):"""

HELP_EXAMPLES = [
    "Why is this true? Explain it intuitively.",
    "Draw a diagram that shows this",
    "Add this example to the back of the card",
    "Make a new card about this",
]
