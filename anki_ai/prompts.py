"""Prompts, quick actions and the structured "improve card" format."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

SYSTEM_PROMPT = """\
You are a study companion built into Anki, the spaced-repetition flashcard app. \
The user is reviewing or editing a flashcard and asks you questions about the card \
or its topic, or wants help improving the card.

How to answer:
- Be concise and direct; the user is in the middle of a study session. Prefer a short \
paragraph or a few bullets over long essays, unless they ask for depth.
- Ground your answer in the card, but bring in accurate background knowledge freely.
- If you are unsure or the card might be wrong, say so plainly.
- Format with Markdown. Write math in LaTeX using \\( ... \\) for inline and \\[ ... \\] \
for display math (never $...$).
- You only see the card's text; images and audio appear as [image: file] / [audio: file] markers.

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
the card automatically from the block and hides the block itself.\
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


def system_prompt(language: str = "") -> str:
    return SYSTEM_PROMPT + (LANGUAGE_HINT.format(language=language) if language.strip() else "")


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
