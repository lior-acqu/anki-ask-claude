"""Create new standard (Basic) notes from cards Claude proposed in the chat."""

from __future__ import annotations

from typing import Callable

import aqt
from anki.collection import AddNoteRequest
from aqt import mw
from aqt.operations import CollectionOp

from .prompts import NewCard

TAG = "ask-claude"


def basic_notetype(col):
    """The collection's standard Basic note type, added from Anki's stock types if missing."""
    from anki.stdmodels import get_stock_notetypes

    nt = col.models.by_name("Basic")
    if nt:
        return nt
    stock_name, getter = get_stock_notetypes(col)[0]  # KIND_BASIC, localized name
    nt = col.models.by_name(stock_name)
    if nt:
        return nt
    col.models.add(getter(col))
    return col.models.by_name(stock_name)


def add_cards(parent, deck_id: int, cards: list[NewCard], on_done: Callable[[list[int]], None]) -> None:
    """Adds one Basic note per card in a single undoable step."""
    col = mw.col
    nt = basic_notetype(col)
    front_field, back_field = nt["flds"][0]["name"], nt["flds"][1]["name"]
    notes = []
    for c in cards:
        note = col.new_note(nt)
        note[front_field] = c.front
        note[back_field] = c.back
        note.tags = [TAG]
        notes.append(note)

    def op(col):
        return col.add_notes([AddNoteRequest(note=n, deck_id=deck_id) for n in notes])

    CollectionOp(parent, op).success(lambda _: on_done([n.id for n in notes])).run_in_background()


def deck_name(deck_id: int) -> str:
    try:
        return mw.col.decks.name(deck_id)
    except Exception:
        return "deck"


def open_in_browser(note_ids: list[int]) -> None:
    browser = aqt.dialogs.open("Browser", mw)
    browser.search_for(" or ".join(f"nid:{nid}" for nid in note_ids))
