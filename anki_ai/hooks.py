"""Wires the add-on into Anki: menu, shortcut, reviewer buttons, editor button."""

from __future__ import annotations

import json

from aqt import gui_hooks, mw
from aqt.qt import QAction, QKeySequence
from aqt.reviewer import Reviewer, ReviewerBottomBar

from . import prompts
from .settings import get_config, open_settings
from .targets import EditorTarget, ReviewTarget

_dock = None
_toggle_action: QAction | None = None
_editor_windows: dict[int, object] = {}

# ---------------------------------------------------------------- panel helpers


def dock():
    global _dock
    if _dock is None:
        from .panel import ChatDock

        _dock = ChatDock()
    return _dock


def _current_review_target():
    if mw.state == "review" and mw.reviewer.card is not None:
        side = "answer" if mw.reviewer.state == "answer" else "question"
        return ReviewTarget(mw.reviewer.card, side)
    return None


def show_panel(focus: bool = True) -> None:
    d = dock()
    d.chat.set_target(_current_review_target())
    d.chat._update_footer()
    d.show()
    d.raise_()
    if focus:
        d.chat.focus_input()


def toggle_panel() -> None:
    d = dock()
    if d.isVisible():
        d.hide()
        if mw.state == "review":
            mw.web.setFocus()
    else:
        show_panel()


def run_action(key: str) -> None:
    show_panel(focus=key not in prompts.QUICK_ACTIONS_BY_KEY)
    dock().chat.run_quick_action(key)


# ---------------------------------------------------------------- reviewer hooks


def _on_show_question(card) -> None:
    if _dock is not None and _dock.isVisible():
        _dock.chat.set_target(ReviewTarget(card, "question"))


def _on_show_answer(card) -> None:
    if _dock is not None and _dock.isVisible():
        _dock.chat.set_target(ReviewTarget(card, "answer"))


def _on_state_change(new_state: str, old_state: str) -> None:
    if _dock is not None and new_state != "review" and old_state == "review":
        _dock.chat.set_target(None)


IN_CARD_HTML = """
<style>
#ankiai-bar { position: fixed; right: 14px; bottom: 14px; z-index: 9999; display: flex; gap: 6px;
  align-items: center; flex-direction: row-reverse; font-family: system-ui, sans-serif; font-size: 13px; }
#ankiai-bar button { border: 1px solid rgba(127,127,127,.35); border-radius: 16px; padding: 5px 11px;
  background: var(--canvas-elevated, #fff); color: var(--fg, #222); cursor: pointer; font-size: 13px;
  box-shadow: 0 1px 4px rgba(0,0,0,.15); }
#ankiai-bar button:hover { background: rgba(80,140,255,.18); }
#ankiai-bar .ankiai-main { font-weight: 600; }
#ankiai-bar .ankiai-chips { display: none; gap: 6px; }
#ankiai-bar:hover .ankiai-chips { display: flex; }
.nightMode #ankiai-bar button { background: #2c2c2c; color: #eee; }
@media print { #ankiai-bar { display: none; } }
</style>
<div id="ankiai-bar">
  <button class="ankiai-main" title="Ask Claude about this card (%(shortcut)s)"
    onmousedown="event.preventDefault()" onclick="pycmd('ankiai:toggle')">✦ Ask Claude</button>
  <div class="ankiai-chips">%(chips)s</div>
</div>
"""

BOTTOM_BAR_JS = """
<script>
(function () {
  const td = document.querySelector('#innertable td.stat');
  if (!td || document.getElementById('ankiai-bb')) return;
  const b = document.createElement('button');
  b.id = 'ankiai-bb';
  b.textContent = '✦ Ask Claude';
  b.title = %(title)s;
  b.style.marginLeft = '4px';
  b.onmousedown = (e) => e.preventDefault();
  b.onclick = () => pycmd('ankiai:toggle');
  td.appendChild(b);
})();
</script>
"""


def _on_webview_content(web_content, context) -> None:
    cfg = get_config()
    shortcut = cfg.get("shortcut", "Ctrl+Shift+A")
    if isinstance(context, ReviewerBottomBar):
        web_content.body += BOTTOM_BAR_JS % {"title": json.dumps(f"Ask Claude ({shortcut})")}
    elif isinstance(context, Reviewer) and cfg.get("show_in_card_buttons", True):
        chips = "".join(
            f"<button onmousedown=\"event.preventDefault()\" onclick=\"pycmd('ankiai:action:{a.key}')\">{a.label}</button>"
            for a in reversed(prompts.QUICK_ACTIONS)
        )
        web_content.body += IN_CARD_HTML % {"chips": chips, "shortcut": shortcut}


def _on_js_message(handled, message: str, context):
    if not isinstance(message, str) or not message.startswith("ankiai:"):
        return handled
    cmd = message[len("ankiai:") :]
    if cmd == "toggle":
        toggle_panel()
    elif cmd.startswith("action:"):
        key = cmd.split(":", 1)[1]
        if key in prompts.QUICK_ACTIONS_BY_KEY:
            run_action(key)
    return (True, None)


# ---------------------------------------------------------------- editor integration


def _open_editor_chat(editor) -> None:
    from .panel import ChatWindow

    def show() -> None:
        win = _editor_windows.get(id(editor))
        if win is None:
            win = ChatWindow(editor.parentWindow, editor)
            win.finished.connect(lambda _: _editor_windows.pop(id(editor), None))
            _editor_windows[id(editor)] = win
        if editor.note is not None:
            win.chat.set_target(EditorTarget(editor))
        win.show()
        win.raise_()
        win.activateWindow()
        win.chat.focus_input()

    editor.call_after_note_saved(show, keepFocus=True)


def _on_editor_buttons(buttons: list[str], editor) -> None:
    buttons.append(
        editor.addButton(
            icon=None,
            cmd="ask_claude",
            func=_open_editor_chat,
            tip="Ask Claude about this note",
            label="✦ Ask Claude",
            disables=False,
        )
    )


def _on_editor_load_note(editor) -> None:
    win = _editor_windows.get(id(editor))
    if win is not None and win.isVisible() and editor.note is not None:
        win.chat.set_target(EditorTarget(editor))


# ---------------------------------------------------------------- setup


def apply_config() -> None:
    cfg = get_config()
    if _toggle_action is not None:
        _toggle_action.setShortcut(QKeySequence(cfg.get("shortcut", "Ctrl+Shift+A")))
    if _dock is not None:
        _dock.chat._update_footer()


def setup() -> None:
    global _toggle_action
    _toggle_action = QAction("Ask Claude", mw)
    _toggle_action.triggered.connect(toggle_panel)
    mw.form.menuTools.addSeparator()
    mw.form.menuTools.addAction(_toggle_action)
    settings_action = QAction("Ask Claude Settings…", mw)
    settings_action.triggered.connect(lambda: open_settings(mw))
    mw.form.menuTools.addAction(settings_action)
    mw.addonManager.setConfigAction(__name__, lambda: open_settings(mw))
    apply_config()

    gui_hooks.reviewer_did_show_question.append(_on_show_question)
    gui_hooks.reviewer_did_show_answer.append(_on_show_answer)
    gui_hooks.state_did_change.append(_on_state_change)
    gui_hooks.webview_will_set_content.append(_on_webview_content)
    gui_hooks.webview_did_receive_js_message.append(_on_js_message)
    gui_hooks.editor_did_init_buttons.append(_on_editor_buttons)
    gui_hooks.editor_did_load_note.append(_on_editor_load_note)
