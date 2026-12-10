"""Turns an Anki card/note into plain-text context for Claude.

The pure helpers (``html_to_text``, ``CardContext.render``) have no Anki
dependency so they can be unit-tested outside Anki.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

_IMG_RE = re.compile(r"""<img[^>]*\bsrc\s*=\s*["']?([^"'>\s]+)[^>]*>""", re.I)
_SOUND_RE = re.compile(r"\[sound:([^\]]+)\]")
_BR_RE = re.compile(r"<\s*(br|/p|/div|/li|/tr|/h[1-6])\s*/?>", re.I)
_LI_RE = re.compile(r"<\s*li[^>]*>", re.I)
_STYLE_RE = re.compile(r"<(style|script)[^>]*>.*?</\1>", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t ]+")
_NL_RE = re.compile(r"\n{3,}")


def html_to_text(value: str) -> str:
    """Strip HTML from a field/card while keeping line breaks, images and audio as markers."""
    if not value:
        return ""
    s = _STYLE_RE.sub("", value)
    s = _IMG_RE.sub(lambda m: f"[image: {m.group(1)}]", s)
    s = _SOUND_RE.sub(lambda m: f"[audio: {m.group(1)}]", s)
    s = _LI_RE.sub("\n• ", s)
    s = _BR_RE.sub("\n", s)
    s = _TAG_RE.sub("", s)
    s = html.unescape(s)
    s = _WS_RE.sub(" ", s)
    s = "\n".join(line.strip() for line in s.splitlines())
    s = _NL_RE.sub("\n\n", s)
    return s.strip()


@dataclass
class CardContext:
    note_type: str
    fields: dict[str, str]  # raw HTML values, in note-type order
    deck: str = ""
    tags: list[str] = field(default_factory=list)
    question: str = ""  # rendered question (HTML)
    answer: str = ""  # rendered answer (HTML)
    side: str = "editor"  # "question" | "answer" | "editor"
    note_id: int = 0

    @property
    def field_names(self) -> list[str]:
        return list(self.fields.keys())

    def render_fields(self) -> str:
        return "\n".join(f"[{n}]\n{v if v.strip() else '(empty)'}" for n, v in self.fields.items())

    def render(self, reveal_answer: bool = True) -> str:
        """Text block describing the card, included in the first user turn."""
        hide = self.side == "question" and not reveal_answer
        lines = [f"Note type: {self.note_type}"]
        if self.deck:
            lines.append(f"Deck: {self.deck}")
        if self.tags:
            lines.append(f"Tags: {' '.join(self.tags)}")
        if self.side in ("question", "answer"):
            lines.append(
                "The user is currently looking at the "
                + ("QUESTION side (they have not revealed the answer yet)." if self.side == "question" else "ANSWER side.")
            )
        if self.question:
            lines.append("\n--- Card front (as shown) ---\n" + html_to_text(self.question))
        if self.answer and not hide:
            lines.append("\n--- Card back (as shown) ---\n" + html_to_text(self.answer))
        lines.append("\n--- Note fields (raw HTML, the source of truth for edits) ---")
        lines.append(self.render_fields())
        if hide:
            lines.append(
                "\n(The back of the card is hidden from you on purpose because the user "
                "hasn't flipped it yet. Some fields above may still contain the answer: "
                "do not reveal it unless the user explicitly asks.)"
            )
        return "\n".join(lines)


# ---------------------------------------------------------------- Anki adapters


def from_card(card, side: str) -> CardContext:
    note = card.note(reload=True)
    try:
        deck = card.col.decks.name(card.current_deck_id())
    except Exception:
        deck = ""
    try:
        question = card.question()
        answer = card.answer()
    except Exception:
        question = answer = ""
    return CardContext(
        note_type=note.note_type()["name"],
        fields={name: note[name] for name in note.keys()},
        deck=deck,
        tags=list(note.tags),
        question=question,
        answer=answer,
        side=side,
        note_id=note.id,
    )


def from_note(note) -> CardContext:
    return CardContext(
        note_type=note.note_type()["name"],
        fields={name: note[name] for name in note.keys()},
        tags=list(note.tags),
        side="editor",
        note_id=note.id,
    )
