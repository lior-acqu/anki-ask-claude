"""Review-and-apply dialog for Claude's suggested field changes."""

from __future__ import annotations

import base64
import difflib
import html
import json
import re

from aqt.qt import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFontDatabase,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    Qt,
    QTimer,
    QVBoxLayout,
    QWidget,
)

from .context import html_to_text

# Math and images are kept as single tokens, so a change shows the whole old
# formula/image struck out and the whole new one added, each rendered properly.
_MATH = r"\\\(.*?\\\)|\\\[.*?\\\]|\$\$.*?\$\$"
_IMAGE = r"\[image: [^\]\n]+\]"
_TOKEN_RE = re.compile(rf"{_MATH}|{_IMAGE}|\s+|\w+|[^\w\s]", re.U | re.S)
_IMAGE_RE = re.compile(r"\[image: ([^\]\n]+)\]")
_MATH_RE = re.compile(_MATH, re.S)


def _token_html(token: str, images: dict[str, str]) -> str:
    m = _IMAGE_RE.fullmatch(token)
    if m:
        name = m.group(1)
        if name in images:  # a drawing that isn't saved to the media folder yet
            src = "data:image/svg+xml;base64," + base64.b64encode(images[name].encode("utf-8")).decode("ascii")
        else:  # resolved against the collection's media folder
            src = html.escape(name, quote=True)
        return f'<img src="{src}" alt="{html.escape(name, quote=True)}">'
    if _MATH_RE.fullmatch(token):
        return f'<span class="math">{html.escape(token)}</span>'
    return html.escape(token).replace("\n", "<br>")


def word_diff_html(old: str, new: str, images: dict[str, str] | None = None) -> str:
    """Inline word-level diff of the *visible content* of two field values."""
    images = images or {}
    a = _TOKEN_RE.findall(html_to_text(old))
    b = _TOKEN_RE.findall(html_to_text(new))
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            out.append("".join(_token_html(t, images) for t in a[i1:i2]))
        if op in ("delete", "replace"):
            out.append('<span class="del">' + "".join(_token_html(t, images) for t in a[i1:i2]) + "</span>")
        if op in ("insert", "replace"):
            out.append('<span class="ins">' + "".join(_token_html(t, images) for t in b[j1:j2]) + "</span>")
    return "".join(out)


DIFF_CSS = """
body { margin: 0; padding: 8px 10px; font-size: 15px; line-height: 1.55; }
.del { background: rgba(255,80,80,.28); text-decoration: line-through; text-decoration-color: rgba(200,0,0,.8);
  border-radius: 3px; }
.ins { background: rgba(60,200,90,.32); border-radius: 3px; }
/* formulas and images ignore text-decoration, so strike them through by hand */
.del .math, .del img { position: relative; display: inline-block; opacity: .75; }
.del .math::after { content: ""; position: absolute; left: 0; right: 0; top: 50%; border-top: 2px solid rgba(200,0,0,.8); }
.del img { outline: 2px solid rgba(255,80,80,.8); }
.ins img { outline: 2px solid rgba(60,200,90,.9); }
img { max-width: 100%; max-height: 220px; vertical-align: middle; background: #fff; border-radius: 4px; margin: 4px 0; }
"""

DIFF_JS = """
function aiDiff(html) {
  const el = document.getElementById('diff');
  if (window.MathJax && MathJax.typesetClear) MathJax.typesetClear([el]);
  el.innerHTML = html;
  if (window.MathJax && MathJax.startup) MathJax.startup.promise.then(() => MathJax.typesetPromise([el])).catch(() => {});
}
"""


class _FieldPane(QWidget):
    """One field: checkbox and Reset on top, rendered diff on the left, editable HTML on the right."""

    def __init__(self, parent, name: str, old: str, new: str, images: dict[str, str]):
        from aqt.webview import AnkiWebView

        super().__init__(parent)
        self._old, self._suggested, self._images = old, new, images
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)

        top = QHBoxLayout()
        self.check = QCheckBox(f"Apply to “{name}”")
        self.check.setChecked(True)
        top.addWidget(self.check)
        top.addStretch()
        self.reset_btn = QPushButton("Reset")
        self.reset_btn.setToolTip("Go back to Claude's suggestion")
        self.reset_btn.setEnabled(False)
        self.reset_btn.clicked.connect(lambda: self.editor.setPlainText(self._suggested))
        top.addWidget(self.reset_btn)
        layout.addLayout(top)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.web = AnkiWebView(parent=split, title="ask claude changes")
        self.web.stdHtml(
            f'<div id="diff"></div><script>{DIFF_JS}</script>',
            css=[],
            js=["js/mathjax.js", "js/vendor/mathjax/tex-chtml-full.js"],
            head=f"<style>{DIFF_CSS}</style>",
            context=self,
        )
        self.editor = QPlainTextEdit()
        self.editor.setPlainText(new)
        self.editor.setToolTip("The HTML that will be saved. Edit it freely; the preview follows.")
        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.editor.setFont(mono)
        split.addWidget(self.web)
        split.addWidget(self.editor)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([600, 400])
        layout.addWidget(split, 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._refresh)
        self.editor.textChanged.connect(self._edited)
        self._refresh()

    def _edited(self) -> None:
        self.check.setChecked(True)
        self.reset_btn.setEnabled(self.value() != self._suggested)
        self._timer.start()

    def _refresh(self) -> None:
        self.web.eval(f"aiDiff({json.dumps(word_diff_html(self._old, self.value(), self._images))});")

    def value(self) -> str:
        return self.editor.toPlainText()


class ImproveDialog(QDialog):
    def __init__(
        self,
        parent,
        old_fields: dict[str, str],
        new_fields: dict[str, str],
        rationale: str,
        images: dict[str, str] | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Ask Claude – Suggested changes")
        self.resize(1000, 300 + 220 * min(len(new_fields), 2))

        layout = QVBoxLayout(self)
        if rationale:
            why = QLabel(f"<b>Why:</b> {html.escape(rationale)}")
            why.setWordWrap(True)
            layout.addWidget(why)

        fields = QSplitter(Qt.Orientation.Vertical)
        self._panes: dict[str, _FieldPane] = {}
        for name, new in new_fields.items():
            pane = _FieldPane(fields, name, old_fields.get(name, ""), new, images or {})
            self._panes[name] = pane
            fields.addWidget(pane)
        layout.addWidget(fields, 1)

        hint = QLabel("Left: preview (red removed, green added). Right: the HTML that will be saved, editable. "
                      "Edit → Undo reverts after applying.")
        hint.setStyleSheet("color: gray")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        apply_btn = buttons.addButton("Apply selected", QDialogButtonBox.ButtonRole.AcceptRole)
        apply_btn.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.finished.connect(lambda _: [p.web.cleanup() for p in self._panes.values()])

    def selected(self) -> dict[str, str]:
        return {n: p.value() for n, p in self._panes.items() if p.check.isChecked()}
