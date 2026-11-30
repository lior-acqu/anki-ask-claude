"""What the chat is about (a card under review or a note in an editor) and how to edit it."""

from __future__ import annotations

from aqt import mw
from aqt.operations.note import update_note
from aqt.utils import tooltip

from . import context as ctx


class ReviewTarget:
    def __init__(self, card, side: str) -> None:
        self.card = card
        self.side = side
        self.note_id = card.nid
        self.key = ("card", card.id)

    def context(self) -> ctx.CardContext:
        return ctx.from_card(self.card, self.side)

    def note(self):
        return mw.col.get_note(self.note_id)

    def deck_id(self) -> int:
        # For cards in a filtered deck, use the card's home deck.
        return self.card.odid or self.card.did

    def apply(self, parent, new_fields: dict[str, str]) -> None:
        note = self.note()
        for name, value in new_fields.items():
            if name in note:
                note[name] = value
        # CollectionOp → undoable, and the reviewer redraws the card automatically.
        update_note(parent=parent, note=note).success(
            lambda _: tooltip(f"Updated {', '.join(new_fields)}", parent=parent)
        ).run_in_background()


class EditorTarget:
    def __init__(self, editor) -> None:
        self.editor = editor
        self.side = "editor"
        self.key = ("editor", id(editor), editor.note.id if editor.note else 0)

    def context(self) -> ctx.CardContext:
        return ctx.from_note(self.editor.note)

    def note(self):
        return self.editor.note

    def deck_id(self) -> int:
        card = getattr(self.editor, "card", None)
        if card is not None:
            return card.odid or card.did
        chooser = getattr(self.editor.parentWindow, "deck_chooser", None)  # Add window
        if chooser is not None:
            return chooser.selected_deck_id
        return mw.col.decks.get_current_id()

    def apply(self, parent, new_fields: dict[str, str]) -> None:
        editor = self.editor
        note = editor.note
        if note is None:
            return
        for name, value in new_fields.items():
            if name in note:
                note[name] = value
        if note.id:
            update_note(parent=parent, note=note).success(
                lambda _: (editor.loadNoteKeepingFocus(), tooltip(f"Updated {', '.join(new_fields)}", parent=parent))
            ).run_in_background()
        else:  # Add window: note isn't in the collection yet
            editor.loadNoteKeepingFocus()
            tooltip(f"Updated {', '.join(new_fields)}", parent=parent)
