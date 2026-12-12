"""Page for editing the instructions ("system prompt") Claude follows when answering."""

from __future__ import annotations

from aqt import mw
from aqt.qt import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)
from aqt.utils import showText

from . import prompts

MODULE = __name__.split(".")[0]


class PromptEditor(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent or mw)
        self.setWindowTitle("Ask Claude – System prompt")
        self.resize(620, 480)
        layout = QVBoxLayout(self)

        intro = QLabel(
            "<b>How should Claude answer?</b><br>"
            "These instructions are sent with every chat message and quick action. "
            "Describe the style you want, e.g. length, tone, structure, or what to focus on. "
            "Changes apply from your next message. Leave it empty to go back to the default."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.editor = QPlainTextEdit()
        cfg = mw.addonManager.getConfig(MODULE) or {}
        self.editor.setPlainText(prompts.style_or_default(cfg.get("system_prompt", "")))
        layout.addWidget(self.editor, 1)

        note = QLabel(
            "Built-in rules are always added, so adding/editing cards and math formatting keep "
            "working: Claude sees the card, writes math as LaTeX, and only changes cards when you ask."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: gray")
        layout.addWidget(note)

        row = QHBoxLayout()
        reset = QPushButton("Reset to default")
        reset.clicked.connect(lambda: self.editor.setPlainText(prompts.DEFAULT_STYLE))
        row.addWidget(reset)
        full = QPushButton("Show full prompt…")
        full.setToolTip("Everything Claude receives as instructions, including the built-in rules")
        full.clicked.connect(self._show_full)
        row.addWidget(full)
        row.addStretch()
        layout.addLayout(row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _show_full(self) -> None:
        cfg = mw.addonManager.getConfig(MODULE) or {}
        text = prompts.system_prompt(cfg.get("reply_language", ""), style=self.editor.toPlainText())
        showText(text, parent=self, title="Full system prompt")

    def _save(self) -> None:
        text = self.editor.toPlainText().strip()
        cfg = dict(mw.addonManager.getConfig(MODULE) or {})
        # Store "" for the default, so improvements to the default reach you automatically.
        cfg["system_prompt"] = "" if text == prompts.DEFAULT_STYLE.strip() else text
        mw.addonManager.writeConfig(MODULE, cfg)
        self.accept()


def open_prompt_editor(parent=None) -> bool:
    """Returns True if the prompt was saved."""
    return bool(PromptEditor(parent).exec())
