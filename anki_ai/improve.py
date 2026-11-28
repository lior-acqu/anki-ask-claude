"""Review-and-apply dialog for Claude's suggested field changes."""

from __future__ import annotations

import difflib
import html
import re

from aqt.qt import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .context import html_to_text

_TOKEN_RE = re.compile(r"\s+|\w+|[^\w\s]", re.U)


def word_diff_html(old: str, new: str) -> str:
    """Inline word-level diff of the *visible text* of two field values."""
    a = _TOKEN_RE.findall(html_to_text(old))
    b = _TOKEN_RE.findall(html_to_text(new))
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            out.append(html.escape("".join(a[i1:i2])))
        if op in ("delete", "replace"):
            out.append(
                '<span style="background:rgba(255,80,80,.3);text-decoration:line-through">'
                + html.escape("".join(a[i1:i2]))
                + "</span>"
            )
        if op in ("insert", "replace"):
            out.append('<span style="background:rgba(60,200,90,.35)">' + html.escape("".join(b[j1:j2])) + "</span>")
    return "".join(out).replace("\n", "<br>")


class ImproveDialog(QDialog):
    def __init__(self, parent, old_fields: dict[str, str], new_fields: dict[str, str], rationale: str):
        super().__init__(parent)
        self.setWindowTitle("Ask Claude – Suggested changes")
        self.resize(760, 560)
        self._checks: dict[str, QCheckBox] = {}
        self._new = new_fields

        layout = QVBoxLayout(self)
        if rationale:
            why = QLabel(f"<b>Why:</b> {html.escape(rationale)}")
            why.setWordWrap(True)
            layout.addWidget(why)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        inner_layout = QVBoxLayout(inner)
        for name, new in new_fields.items():
            old = old_fields.get(name, "")
            cb = QCheckBox(f"Apply change to “{name}”")
            cb.setChecked(True)
            self._checks[name] = cb
            inner_layout.addWidget(cb)

            row = QHBoxLayout()
            diff = QTextBrowser()
            diff.setHtml(word_diff_html(old, new))
            diff.setMinimumHeight(110)
            raw = QTextBrowser()
            raw.setPlainText(new)
            raw.setMinimumHeight(110)
            raw.setToolTip("New raw HTML that will be saved")
            row.addWidget(diff, 3)
            row.addWidget(raw, 2)
            inner_layout.addLayout(row)
        inner_layout.addStretch()
        scroll.setWidget(inner)
        layout.addWidget(scroll, 1)

        hint = QLabel("Left: changes to the visible text. Right: the new HTML. You can undo with Edit → Undo.")
        hint.setStyleSheet("color: gray")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        apply_btn = buttons.addButton("Apply selected", QDialogButtonBox.ButtonRole.AcceptRole)
        apply_btn.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected(self) -> dict[str, str]:
        return {n: self._new[n] for n, cb in self._checks.items() if cb.isChecked()}
