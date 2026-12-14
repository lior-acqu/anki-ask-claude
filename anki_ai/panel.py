"""The chat UI: a reusable ChatWidget, the reviewer dock, and a window for editors."""

from __future__ import annotations

import base64
import html
import json
import threading
from dataclasses import dataclass, field

from aqt import mw
from aqt.qt import (
    QDialog,
    QDockWidget,
    QHBoxLayout,
    QKeyEvent,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    Qt,
    QTextCursor,
    QTimer,
    QVBoxLayout,
    QWidget,
)
from aqt.utils import showWarning
from aqt.webview import AnkiWebView

from . import prompts
from .backends import BackendError, Cancelled, NotSignedIn, make_backend
from .context import html_to_text
from .render import markdown_to_html

CHAT_CSS = """
body { margin: 0; padding: 10px 10px 30px; font-size: 14px; line-height: 1.45; }
.msg { margin: 0 0 10px; padding: 8px 11px; border-radius: 10px; overflow-wrap: anywhere; }
.msg p { margin: .35em 0; } .msg p:first-child { margin-top: 0; } .msg p:last-child { margin-bottom: 0; }
.msg ul, .msg ol { margin: .35em 0; padding-left: 1.3em; }
.msg pre { white-space: pre-wrap; background: rgba(127,127,127,.12); padding: 6px; border-radius: 6px; }
.msg code { font-size: 90%; } .msg table { border-collapse: collapse; } .msg td, .msg th { border: 1px solid rgba(127,127,127,.4); padding: 2px 6px; }
.user { background: rgba(80,140,255,.16); margin-left: 18%; }
.assistant { background: rgba(127,127,127,.10); margin-right: 4%; }
.error { background: rgba(255,80,80,.16); }
.help { background: rgba(127,127,127,.10); border: 1px solid rgba(127,127,127,.25); }
.help .actions a { background: rgba(127,127,127,.18); }
.info { color: gray; font-size: 12.5px; text-align: center; background: none; }
.pending::after { content: "▍"; animation: blink 1s steps(2) infinite; }
@keyframes blink { 50% { opacity: 0; } }
.actions { margin-top: 6px; }
.actions a { display: inline-block; margin: 0 8px 5px 0; padding: 3px 9px; border-radius: 6px; cursor: pointer;
  background: rgba(80,140,255,.22); color: inherit; text-decoration: none; font-size: 13px; }
.empty { color: gray; text-align: center; margin-top: 40px; }
.diagram { margin: 8px 0 2px; }
.diagram img { max-width: 100%; height: auto; background: #fff; border-radius: 6px; }
"""

CHAT_JS = """
function aiSet(html, scroll) {
  const root = document.getElementById('chat');
  const nearBottom = window.innerHeight + window.scrollY >= document.body.scrollHeight - 60;
  root.innerHTML = html;
  if (scroll || nearBottom) window.scrollTo(0, document.body.scrollHeight);
}
function aiTypeset() {
  if (window.MathJax && MathJax.typesetPromise) {
    MathJax.typesetPromise([document.getElementById('chat')]).then(() => {
      window.scrollTo(0, document.body.scrollHeight);
    }).catch(() => {});
  }
}
"""


@dataclass
class ChatMessage:
    role: str  # "user" | "assistant" | "error" | "info"
    display: str  # markdown shown in the UI
    content: str = ""  # what's sent to Claude (user/assistant only)
    pending: bool = False
    actions: list[tuple[str, str]] = field(default_factory=list)  # (label, command)
    payload: dict = field(default_factory=dict)
    fields_seen: dict = field(default_factory=dict)  # user messages: field values Claude knows by then


class InputBox(QPlainTextEdit):
    """Enter sends, Shift+Enter inserts a newline."""

    def __init__(self, on_submit) -> None:
        super().__init__()
        self._on_submit = on_submit
        self.setPlaceholderText("Ask about this card…  (Enter to send, Shift+Enter for a new line)")
        self.setFixedHeight(70)

    def keyPressEvent(self, e: QKeyEvent) -> None:
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            e.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self._on_submit()
            return
        if e.key() == Qt.Key.Key_Escape:
            self.clearFocus()
            if mw.state == "review":
                mw.web.setFocus()
            return
        super().keyPressEvent(e)


class ChatWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.target = None
        self.messages: list[ChatMessage] = []
        self._cancel: threading.Event | None = None
        self._busy = False
        self._dirty = False
        self._revealed_answer_pending = False
        self._retry = None  # repeats the request that failed because of a missing sign-in
        self._diagrams: dict[str, str] = {}  # file name → SVG, written to media only when used

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        header = QHBoxLayout()
        self.title = QLabel("")
        self.title.setWordWrap(True)
        self.title.setStyleSheet("font-weight: 600")
        header.addWidget(self.title, 1)
        self.new_btn = QPushButton("New chat")
        self.new_btn.setToolTip("Clear the conversation for this card")
        self.new_btn.clicked.connect(self.reset)
        header.addWidget(self.new_btn)
        self.prompt_btn = QPushButton("✎ Prompt")
        self.prompt_btn.setToolTip("Edit the instructions Claude follows when answering")
        self.prompt_btn.clicked.connect(self._open_prompt_editor)
        header.addWidget(self.prompt_btn)
        self.settings_btn = QPushButton("⚙")
        self.settings_btn.setToolTip("Ask Claude settings")
        self.settings_btn.setFixedWidth(32)
        self.settings_btn.clicked.connect(self._open_settings)
        header.addWidget(self.settings_btn)
        layout.addLayout(header)

        self.web = AnkiWebView(parent=self, title="ask claude")
        self.web.set_bridge_command(self._on_bridge, self)
        self.web.stdHtml(
            '<div id="chat"></div><script>' + CHAT_JS + "</script>",
            css=[],
            js=["js/mathjax.js", "js/vendor/mathjax/tex-chtml-full.js"],
            head=f"<style>{CHAT_CSS}</style>",
            context=self,
        )
        layout.addWidget(self.web, 1)

        actions = QHBoxLayout()
        actions.setSpacing(4)
        self.action_buttons: list[QPushButton] = []
        for qa in prompts.QUICK_ACTIONS:
            b = QPushButton(qa.label)
            b.setToolTip("Text in the box below is passed along as extra instructions")
            b.clicked.connect(lambda _=False, k=qa.key: self.run_quick_action(k))
            actions.addWidget(b)
            self.action_buttons.append(b)
        self.help_btn = QPushButton("?")
        self.help_btn.setToolTip("What can Claude do here?")
        self.help_btn.setFixedWidth(32)
        self.help_btn.clicked.connect(self.show_help)
        actions.addWidget(self.help_btn)
        layout.addLayout(actions)

        bottom = QHBoxLayout()
        self.input = InputBox(self.send)
        bottom.addWidget(self.input, 1)
        self.send_btn = QPushButton("Send")
        self.send_btn.setFixedHeight(70)
        self.send_btn.clicked.connect(self._send_or_stop)
        bottom.addWidget(self.send_btn)
        layout.addLayout(bottom)

        self.footer = QLabel("")
        self.footer.setStyleSheet("color: gray; font-size: 11px")
        layout.addWidget(self.footer)

        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._flush)
        self._timer.start()
        self._update_footer()
        self._render(scroll=True)

    # ------------------------------------------------------------ target handling

    def set_target(self, target) -> None:
        """Switch to a new card/note (resets the chat), or update the side of the same card."""
        if self.target is not None and target is not None and self.target.key == target.key:
            if self.target.side == "question" and target.side == "answer" and self.messages:
                self._revealed_answer_pending = True
            self.target = target
            return
        self.cancel()
        self.target = target
        self.messages = []
        self._retry = None
        self._diagrams = {}
        self._revealed_answer_pending = False
        self._update_title()
        self._render(scroll=True)

    def _update_title(self) -> None:
        if self.target is None:
            self.title.setText("No card open")
            return
        try:
            c = self.target.context()
            first = next(iter(c.fields.values()), "")
            snippet = html_to_text(first).replace("\n", " ")
            snippet = snippet[:70] + ("…" if len(snippet) > 70 else "")
            self.title.setText(f"{html.escape(snippet) or '(empty card)'}")
            self.title.setToolTip(f"{c.note_type} · {c.deck}" if c.deck else c.note_type)
        except Exception:
            self.title.setText("Card")

    def _update_footer(self) -> None:
        cfg = mw.addonManager.getConfig(__name__) or {}
        backend = "Claude Code (subscription)" if cfg.get("backend", "cli") == "cli" else "API key"
        self.footer.setText(f"{backend} · {cfg.get('model', '')}")

    def reset(self) -> None:
        self.cancel()
        self.messages = []
        self._retry = None
        self._diagrams = {}
        self._revealed_answer_pending = False
        self._render(scroll=True)

    def focus_input(self) -> None:
        self.input.setFocus()

    # ------------------------------------------------------------ conversation

    def _cfg(self) -> dict:
        return mw.addonManager.getConfig(__name__) or {}

    def _api_messages(self, new_user_text: str) -> list[dict]:
        """Conversation for Claude; the card context goes into the first user turn."""
        cfg = self._cfg()
        convo = [m for m in self.messages if m.role in ("user", "assistant") and m.content]
        if self._revealed_answer_pending:
            c = self.target.context()
            new_user_text = (
                "(I have now flipped the card. The back shows:\n"
                + html_to_text(c.answer)
                + ")\n\n"
                + new_user_text
            )
        if convo:
            # The card may have been edited since Claude last saw it; edits replace whole
            # fields, so working from old values would undo those changes.
            c = self.target.context()
            seen = next((m.fields_seen for m in reversed(convo) if m.role == "user"), {})
            if c.fields != seen:
                new_user_text = (
                    "(The card was edited in the meantime. Its fields now contain, as raw HTML:\n"
                    + c.render_fields()
                    + ")\n\n"
                    + new_user_text
                )
        else:
            card_text = self.target.context().render(cfg.get("reveal_answer_on_question_side", False))
            return [{"role": "user", "content": prompts.first_user_message(card_text, new_user_text)}]
        out = [{"role": m.role, "content": m.content} for m in convo]
        out.append({"role": "user", "content": new_user_text})
        return out

    def send(self) -> None:
        text = self.input.toPlainText().strip()
        if not text or self._busy:
            return
        self.input.clear()
        self.ask(text, text)

    def _send_or_stop(self) -> None:
        if self._busy:
            self.cancel()
        else:
            self.send()

    def run_quick_action(self, key: str) -> None:
        if self._busy:
            return
        if self.target is None:
            self._add(ChatMessage("info", "Open a card in the reviewer or editor first."))
            return
        extra = self.input.toPlainText().strip()
        self.input.clear()
        qa = prompts.QUICK_ACTIONS_BY_KEY[key]
        if key == "improve":
            self.improve(extra)
            return
        content = qa.prompt + (f"\n\nAdditionally: {extra}" if extra else "")
        display = f"**{qa.label}**" + (f" — {extra}" if extra else "")
        self.ask(content, display, kind=key)

    def ask(self, content: str, display: str, kind: str = "chat") -> None:
        if self.target is None:
            self._add(ChatMessage("info", "Open a card in the reviewer or editor first."))
            return
        try:
            backend = make_backend(self._cfg())
        except BackendError as e:
            self._add(ChatMessage("error", str(e)))
            return
        messages = self._api_messages(content)
        # Store the full first-turn content (with card) so later turns keep the context.
        user_msg = ChatMessage(
            "user", display, content=messages[-1]["content"], fields_seen=dict(self.target.context().fields)
        )
        self._revealed_answer_pending = False
        self.messages.append(user_msg)
        reply = ChatMessage("assistant", "", pending=True)
        self.messages.append(reply)
        self._render(scroll=True)

        cfg = self._cfg()
        system = prompts.system_prompt(cfg.get("reply_language", ""), style=cfg.get("system_prompt", ""))
        cancel = threading.Event()
        self._start(cancel)
        target_key = self.target.key
        retry = lambda: self.ask(content, display, kind)  # noqa: E731

        def on_text(delta: str) -> None:
            reply.display += delta
            self._dirty = True

        def work() -> None:
            try:
                text = backend.stream(system, messages, on_text, cancel)
                mw.taskman.run_on_main(lambda: self._finish_reply(reply, text, kind, target_key))
            except Cancelled:
                mw.taskman.run_on_main(lambda: self._finish_cancel(reply))
            except NotSignedIn as e:
                msg = str(e)
                mw.taskman.run_on_main(lambda: self._finish_error(reply, msg, retry))
            except BackendError as e:
                msg = str(e)
                mw.taskman.run_on_main(lambda: self._finish_error(reply, msg))
            except Exception as e:  # noqa: BLE001
                msg = f"Unexpected error: {e!r}"
                mw.taskman.run_on_main(lambda: self._finish_error(reply, msg))

        threading.Thread(target=work, daemon=True, name="ask-claude").start()

    def _finish_reply(self, reply: ChatMessage, text: str, kind: str, target_key) -> None:
        self._stop()
        if not self._is_current(reply):
            return
        reply.pending = False
        full = text or reply.display
        diagrams, diagram_problems = prompts.extract_diagrams(full)
        _, new_cards = prompts.extract_new_cards(full)
        old_fields = dict(self.target.context().fields)
        edits, bad_edit = prompts.extract_edits(full, old_fields)
        visible = prompts.hide_blocks(full)
        if not visible and new_cards:
            visible = "Adding a new card."
        elif not visible and edits:
            visible = f"Suggested changes to **{', '.join(edits)}**."
        reply.display = visible
        reply.content = visible
        if diagrams:
            self._attach_diagrams(reply, diagrams)
        for problem in diagram_problems:
            self.messages.append(ChatMessage("error", f"A drawing couldn't be shown ({problem}). Please ask again."))
        if new_cards:
            self._add_new_cards(reply, new_cards, target_key)
        if edits:
            self._set_suggestion(reply, old_fields, edits, visible)
        if bad_edit:
            self.messages.append(
                ChatMessage("error", "Part of the suggested change couldn't be read, so it was left out. Please ask again.")
            )
        if kind == "factcheck" and not edits and prompts.factcheck_found_issues(reply.display):
            reply.actions.append(("Apply fix", f"fix:{self.messages.index(reply)}"))
        self._render()
        self.web.eval("aiTypeset();")
        if edits:
            self._open_review(reply)

    def _attach_diagrams(self, reply: ChatMessage, diagrams: list) -> None:
        reply.payload["diagrams"] = {d.filename: d.svg for d in diagrams}  # this reply's own versions
        for d in diagrams:
            self._diagrams[d.filename] = d.svg  # a redrawn diagram with the same name replaces the old one
            label = f" ({d.filename[len('claude-'):-len('.svg')]})" if len(diagrams) > 1 else ""
            reply.actions += [
                (f"Add to front{label}", f"diagram:front:{d.filename}"),
                (f"Add to back{label}", f"diagram:back:{d.filename}"),
            ]
            # Keep the source in the conversation so Claude can change or reuse the drawing.
            reply.content += (
                f"\n\n```anki-svg name={d.filename[len('claude-'):-len('.svg')]}\n{d.svg}\n```\n"
                f'(Shown to the user. On cards: <img src="{d.filename}">)'
            )

    def _add_diagram(self, side: str, filename: str) -> None:
        if self.target is None or filename not in self._diagrams or self._busy:
            return
        fields = self.target.context().fields
        names = list(fields)
        name = names[0] if side == "front" or len(names) < 2 else names[1]
        old = fields[name]
        new = old + ("<br>" if old.strip() else "") + f'<img src="{filename}">'
        self._review_and_apply({name: new}, f"Add the drawing to the {side} of the card ({name}).")

    def _materialize(self, value: str) -> str:
        """Write drawings referenced in a field value to Anki's media folder; fix renamed files."""
        from aqt import mw as anki_mw

        for filename, svg in self._diagrams.items():
            if filename in value:
                actual = anki_mw.col.media.write_data(filename, svg.encode("utf-8"))
                if actual != filename:  # a different file with that name already existed
                    value = value.replace(filename, actual)
        return value

    def _set_suggestion(self, reply: ChatMessage, old: dict, new: dict, rationale: str) -> None:
        """Attach suggested field changes to a reply, for the review dialog and for later questions."""
        reply.content = (
            reply.display
            + "\n\n(Proposed new values; the user reviews them before they are saved)\n"
            + json.dumps(new, ensure_ascii=False)
        )
        reply.payload = {"old": old, "new": new, "rationale": rationale}
        reply.actions.insert(0, ("Review & apply…", f"review:{self.messages.index(reply)}"))

    def _add_new_cards(self, reply: ChatMessage, new_cards: list, target_key) -> None:
        from . import newcards

        summary = "; ".join(f"Front: {html_to_text(c.front)} / Back: {html_to_text(c.back)}" for c in new_cards)
        reply.content = (reply.content + f"\n\n(Added {len(new_cards)} new card(s) to the deck: {summary})").strip()
        if self.target is None or self.target.key != target_key:
            self.messages.append(ChatMessage("error", "The card changed before the new card could be added."))
            return
        deck_id = self.target.deck_id()
        info = ChatMessage("info", "Adding card…")
        self.messages.append(info)

        def done(note_ids: list[int]) -> None:
            n = len(note_ids)
            info.display = (
                f"Added {n} new card{'s' if n != 1 else ''} to **{newcards.deck_name(deck_id)}** "
                f"(tagged `{newcards.TAG}`). Edit → Undo removes {'them' if n != 1 else 'it'}."
            )
            info.actions = [("Show in browser", "browse:" + ",".join(str(i) for i in note_ids))]
            self._render(scroll=True)

        try:
            for c in new_cards:
                c.front, c.back = self._materialize(c.front), self._materialize(c.back)
            newcards.add_cards(self.window(), deck_id, new_cards, done)
        except Exception as e:  # noqa: BLE001
            info.role, info.display = "error", f"Couldn't add the card: {e}"

    def _finish_cancel(self, reply: ChatMessage) -> None:
        self._stop()
        if not self._is_current(reply):
            return
        reply.pending = False
        if reply.display.strip():
            reply.display += "\n\n*(stopped)*"
            reply.content = reply.display
        else:
            self.messages.remove(reply)
            self._drop_unanswered()
            self.messages.append(ChatMessage("info", "Stopped."))
        self._render()

    def _drop_unanswered(self) -> None:
        """Keep the bubble but exclude a question without reply from the conversation sent to Claude."""
        for m in reversed(self.messages):
            if m.role == "user":
                m.content = ""
                break
            if m.role == "assistant":
                break

    def _finish_error(self, reply: ChatMessage, msg: str, sign_in_retry=None) -> None:
        """sign_in_retry is set when the request failed only because Claude Code is signed out."""
        self._stop()
        if not self._is_current(reply):
            return
        self.messages.remove(reply)
        self._drop_unanswered()
        error = ChatMessage("error", msg)
        if sign_in_retry is not None:
            self._retry = sign_in_retry
            error.actions = [("Sign in", "signin")]
        self._add(error)

    def _is_current(self, msg: ChatMessage) -> bool:
        """False if the chat was cleared (new card, New chat) while the request was running."""
        return any(m is msg for m in self.messages)

    # ------------------------------------------------------------ sign in

    def sign_in(self) -> None:
        if self._busy:
            return
        from .backends.claude_cli import ClaudeCliBackend

        cfg = self._cfg()
        backend = ClaudeCliBackend(cfg.get("model", ""), cfg.get("claude_path", ""))
        for m in self.messages:
            m.actions = [a for a in m.actions if a[1] != "signin"]
        info = ChatMessage("info", "Finish signing in in your browser… (Stop cancels)", pending=True)
        self._add(info)
        cancel = threading.Event()
        self._start(cancel)

        def work() -> None:
            error = None
            try:
                backend.sign_in(cancel)
            except Cancelled:
                error = "Sign-in cancelled."
            except BackendError as e:
                error = str(e)
            except Exception as e:  # noqa: BLE001
                error = f"Unexpected error: {e!r}"
            mw.taskman.run_on_main(lambda: self._finish_sign_in(info, error))

        threading.Thread(target=work, daemon=True, name="ask-claude-signin").start()

    def _finish_sign_in(self, info: ChatMessage, error: str | None) -> None:
        self._stop()
        if not self._is_current(info):
            return
        info.pending = False
        if error is None:
            info.display = "You're signed in."
            if self._retry is not None:
                info.actions = [("Ask again", "retry")]
        else:
            info.role, info.display = "error", error
            info.actions = [("Sign in", "signin")]
        self._render(scroll=True)

    # ------------------------------------------------------------ improve card

    def improve(self, user_request: str = "", display: str | None = None) -> None:
        if self.target is None or self._busy:
            return
        try:
            backend = make_backend(self._cfg())
        except BackendError as e:
            self._add(ChatMessage("error", str(e)))
            return
        c = self.target.context()
        names = c.field_names
        request = prompts.improve_request(names, user_request)
        messages = self._api_messages(request)
        label = display or ("**Improve card**" + (f" — {user_request}" if user_request else ""))
        self.messages.append(ChatMessage("user", label, content=messages[-1]["content"], fields_seen=dict(c.fields)))
        reply = ChatMessage("assistant", "Working on suggestions…", pending=True)
        self.messages.append(reply)
        self._revealed_answer_pending = False
        self._render(scroll=True)

        system = prompts.system_prompt(self._cfg().get("reply_language", ""), chat=False)
        schema = prompts.improve_schema(names)
        cancel = threading.Event()
        self._start(cancel)
        old_fields = dict(c.fields)
        retry = lambda: self.improve(user_request, display)  # noqa: E731

        def work() -> None:
            try:
                raw = backend.complete_json(system, messages, schema, cancel)
                try:
                    result = prompts.parse_improvement(raw, names)
                except prompts.ImprovementParseError:
                    retry = messages + [
                        {"role": "assistant", "content": raw},
                        {"role": "user", "content": "That wasn't valid JSON. Reply again with only the JSON object."},
                    ]
                    raw = backend.complete_json(system, retry, schema, cancel)
                    result = prompts.parse_improvement(raw, names)
                mw.taskman.run_on_main(lambda: self._finish_improve(reply, result, old_fields))
            except Cancelled:
                mw.taskman.run_on_main(lambda: self._finish_cancel(reply))
            except NotSignedIn as e:
                msg = str(e)
                mw.taskman.run_on_main(lambda: self._finish_error(reply, msg, retry))
            except (BackendError, prompts.ImprovementParseError) as e:
                msg = str(e)
                mw.taskman.run_on_main(lambda: self._finish_error(reply, msg))
            except Exception as e:  # noqa: BLE001
                msg = f"Unexpected error: {e!r}"
                mw.taskman.run_on_main(lambda: self._finish_error(reply, msg))

        threading.Thread(target=work, daemon=True, name="ask-claude-improve").start()

    def _finish_improve(self, reply: ChatMessage, result: prompts.Improvement, old_fields: dict) -> None:
        self._stop()
        if not self._is_current(reply):
            return
        reply.pending = False
        changed = {k: v for k, v in result.fields.items() if v != old_fields.get(k)}
        if not changed:
            reply.display = "No changes suggested. " + result.rationale
            reply.content = reply.display
            self._render()
            return
        reply.display = (
            f"Suggested changes to **{', '.join(changed)}**.\n\n{result.rationale}".strip()
        )
        self._set_suggestion(reply, old_fields, changed, result.rationale)
        self._render()
        self._open_review(reply)

    def _open_review(self, msg: ChatMessage) -> None:
        if self.target is None or "new" not in msg.payload:
            return
        if self._review_and_apply(msg.payload["new"], msg.payload["rationale"]):
            cmd = f"review:{self.messages.index(msg)}"
            msg.actions = [("Review again…", c) if c == cmd else (label, c) for label, c in msg.actions]
            self._render(scroll=True)

    def _review_and_apply(self, new_fields: dict, rationale: str) -> bool:
        """Shows the diff dialog and saves the fields the user selects. Returns True if saved."""
        from .improve import ImproveDialog

        current = self.target.context().fields
        dlg = ImproveDialog(self.window(), current, new_fields, rationale, images=self._diagrams)
        if not dlg.exec():
            return False
        selected = dlg.selected()
        if not selected:
            return False
        try:
            selected = {name: self._materialize(value) for name, value in selected.items()}
            self.target.apply(self.window(), selected)
        except Exception as e:  # noqa: BLE001
            showWarning(f"Couldn't update the note: {e}", parent=self.window())
            return False
        self.messages.append(ChatMessage("info", f"Applied changes to {', '.join(selected)}. (Edit → Undo reverts.)"))
        self._render(scroll=True)
        return True

    # ------------------------------------------------------------ bridge / busy state

    def show_help(self) -> None:
        """Lists everything the chat can do. Shown only to the user, never sent to Claude."""
        if self.messages and self.messages[-1].role == "help":
            self._render(scroll=True)
            return
        shortcut = self._cfg().get("shortcut") or "Ctrl+Shift+A"
        self._add(ChatMessage("help", prompts.HELP_TEXT.format(shortcut=shortcut),
                              actions=[(t, "try:" + t) for t in prompts.HELP_EXAMPLES]))

    def _on_bridge(self, cmd: str) -> None:
        if cmd.startswith("try:"):  # a help example: put it in the box to send or adjust
            self.input.setPlainText(cmd[4:])
            self.input.moveCursor(QTextCursor.MoveOperation.End)
            self.input.setFocus()
            return
        if cmd.startswith("fix:"):
            idx = int(cmd.split(":", 1)[1])
            if 0 <= idx < len(self.messages):
                fc = self.messages[idx].display
                self.improve(prompts.FIX_FROM_FACTCHECK.format(factcheck=fc), display="**Apply fact-check fixes**")
        elif cmd.startswith("diagram:"):
            _, side, filename = cmd.split(":", 2)
            self._add_diagram(side, filename)
        elif cmd == "signin":
            self.sign_in()
        elif cmd == "retry":
            retry, self._retry = self._retry, None
            if retry is not None and not self._busy:
                for m in self.messages:
                    m.actions = [a for a in m.actions if a[1] != "retry"]
                retry()
        elif cmd.startswith("browse:"):
            from .newcards import open_in_browser

            ids = [int(x) for x in cmd.split(":", 1)[1].split(",") if x]
            if ids:
                open_in_browser(ids)
        elif cmd.startswith("review:"):
            idx = int(cmd.split(":", 1)[1])
            if 0 <= idx < len(self.messages):
                self._open_review(self.messages[idx])

    def _start(self, cancel: threading.Event) -> None:
        self._busy = True
        self._cancel = cancel
        self.send_btn.setText("Stop")
        for b in self.action_buttons:
            b.setEnabled(False)

    def _stop(self) -> None:
        self._busy = False
        self._cancel = None
        self.send_btn.setText("Send")
        for b in self.action_buttons:
            b.setEnabled(True)

    def cancel(self) -> None:
        if self._cancel is not None:
            self._cancel.set()

    # ------------------------------------------------------------ rendering

    def _add(self, msg: ChatMessage) -> None:
        self.messages.append(msg)
        self._render(scroll=True)

    def _flush(self) -> None:
        if self._dirty:
            self._dirty = False
            self._render()

    def _render(self, scroll: bool = False) -> None:
        if not self.messages:
            if self.target is None:
                body = '<div class="empty">Start reviewing (or open the editor) to chat about a card.</div>'
            else:
                body = (
                    '<div class="empty">Ask anything about this card,<br>'
                    "or use one of the quick actions below.<br>Press <b>?</b> to see everything Claude can do.</div>"
                )
        else:
            parts = []
            for i, m in enumerate(self.messages):
                shown = prompts.hide_blocks(m.display) if m.role == "assistant" else m.display
                inner = markdown_to_html(shown) if shown else ""
                for filename, svg in m.payload.get("diagrams", {}).items():
                    if svg:  # shown as an image, so nothing in the SVG can run
                        data = base64.b64encode(svg.encode("utf-8")).decode("ascii")
                        inner += f'<div class="diagram"><img alt="{html.escape(filename)}" src="data:image/svg+xml;base64,{data}"></div>'
                cls = f"msg {m.role}" + (" pending" if m.pending else "")
                if m.actions:
                    links = "".join(
                        f'<a onclick="pycmd({html.escape(json.dumps(cmd))});return false;">{html.escape(label)}</a>'
                        for label, cmd in m.actions
                    )
                    inner += f'<div class="actions">{links}</div>'
                parts.append(f'<div class="{cls}">{inner}</div>')
            body = "".join(parts)
        self.web.eval(f"aiSet({json.dumps(body)}, {'true' if scroll else 'false'});")
        if not any(m.pending for m in self.messages):
            self.web.eval("aiTypeset();")

    def _open_prompt_editor(self) -> None:
        from .prompt_editor import open_prompt_editor

        if open_prompt_editor(self.window()):
            self._add(ChatMessage("info", "New instructions saved. They apply from your next message."))

    def _open_settings(self) -> None:
        from .settings import open_settings

        open_settings(self.window())
        self._update_footer()

    def cleanup(self) -> None:
        self.cancel()
        self._timer.stop()
        self.web.cleanup()


# ---------------------------------------------------------------- containers


class ChatDock(QDockWidget):
    def __init__(self) -> None:
        super().__init__("Ask Claude", mw)
        self.setObjectName("AskClaudeDock")
        self.chat = ChatWidget(self)
        self.setWidget(self.chat)
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        mw.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self)
        width = int((mw.addonManager.getConfig(__name__) or {}).get("panel_width", 440))
        mw.resizeDocks([self], [width], Qt.Orientation.Horizontal)
        self.hide()


class ChatWindow(QDialog):
    """Non-modal chat window attached to an editor (Browser, Add, Edit Current)."""

    def __init__(self, parent, editor) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ask Claude")
        self.resize(480, 640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.chat = ChatWidget(self)
        layout.addWidget(self.chat)
        self.editor = editor
        self.finished.connect(lambda _: self.chat.cleanup())
