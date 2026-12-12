"""Settings dialog (Tools → Ask Claude Settings…, or the add-on's Config button)."""

from __future__ import annotations

import threading

from aqt import mw
from aqt.qt import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)
from aqt.utils import showInfo, showWarning

from . import keystore
from .backends import BackendError, make_backend

MODULE = __name__.split(".")[0]
MODELS = ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"]


def get_config() -> dict:
    return mw.addonManager.getConfig(MODULE) or {}


class SettingsDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent or mw)
        self.setWindowTitle("Ask Claude – Settings")
        self.setMinimumWidth(520)
        cfg = get_config()
        layout = QVBoxLayout(self)

        # backend choice
        self.rb_cli = QRadioButton("Claude Code on this computer (uses your Claude Pro/Max subscription)")
        self.rb_api = QRadioButton("Anthropic API key (pay per use, console.anthropic.com)")
        group = QButtonGroup(self)
        group.addButton(self.rb_cli)
        group.addButton(self.rb_api)
        (self.rb_api if cfg.get("backend") == "api" else self.rb_cli).setChecked(True)
        layout.addWidget(QLabel("<b>Connect to Claude via</b>"))
        layout.addWidget(self.rb_cli)
        cli_hint = QLabel(
            "Install Claude Code, run <code>claude</code> once in a terminal and sign in. "
            "The add-on then runs it in the background for your own personal use."
        )
        cli_hint.setWordWrap(True)
        cli_hint.setStyleSheet("color: gray; margin-left: 22px")
        layout.addWidget(cli_hint)
        layout.addWidget(self.rb_api)

        form = QFormLayout()
        self.claude_path = QLineEdit(cfg.get("claude_path", ""))
        self.claude_path.setPlaceholderText("auto-detect (e.g. ~/.local/bin/claude)")
        form.addRow("Claude Code path:", self.claude_path)

        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._had_key = bool(keystore.get_api_key())
        self.api_key.setPlaceholderText("•••• saved (leave empty to keep)" if self._had_key else "sk-ant-…")
        form.addRow("API key:", self.api_key)

        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.addItems(MODELS)
        self.model.setCurrentText(cfg.get("model", "claude-sonnet-5-5"))
        form.addRow("Model:", self.model)

        self.effort = QComboBox()
        self.effort.addItems(["low", "medium", "high"])
        self.effort.setCurrentText(cfg.get("effort", "low"))
        self.effort.setToolTip("API key backend only. Higher = more careful but slower and pricier.")
        form.addRow("Effort (API):", self.effort)

        self.language = QLineEdit(cfg.get("reply_language", ""))
        self.language.setPlaceholderText("same as your question")
        form.addRow("Reply language:", self.language)

        self.shortcut = QLineEdit(cfg.get("shortcut", "Ctrl+Shift+A"))
        form.addRow("Toggle shortcut:", self.shortcut)
        layout.addLayout(form)

        self.reveal = QCheckBox("Let Claude see the answer while I'm still on the question side")
        self.reveal.setChecked(bool(cfg.get("reveal_answer_on_question_side", False)))
        layout.addWidget(self.reveal)
        self.in_card = QCheckBox("Show the “Ask Claude” button and quick actions on cards")
        self.in_card.setChecked(bool(cfg.get("show_in_card_buttons", True)))
        layout.addWidget(self.in_card)

        row = QHBoxLayout()
        self.test_btn = QPushButton("Test connection")
        self.test_btn.clicked.connect(self._test)
        row.addWidget(self.test_btn)
        prompt_btn = QPushButton("Edit system prompt…")
        prompt_btn.clicked.connect(self._edit_prompt)
        row.addWidget(prompt_btn)
        row.addStretch()
        layout.addLayout(row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.rb_cli.toggled.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        cli = self.rb_cli.isChecked()
        self.claude_path.setEnabled(cli)
        self.api_key.setEnabled(not cli)
        self.effort.setEnabled(not cli)

    def _collect(self) -> dict:
        cfg = dict(get_config())
        cfg.update(
            backend="cli" if self.rb_cli.isChecked() else "api",
            model=self.model.currentText().strip() or "claude-sonnet-5-5",
            effort=self.effort.currentText(),
            claude_path=self.claude_path.text().strip(),
            reply_language=self.language.text().strip(),
            shortcut=self.shortcut.text().strip() or "Ctrl+Shift+A",
            reveal_answer_on_question_side=self.reveal.isChecked(),
            show_in_card_buttons=self.in_card.isChecked(),
        )
        return cfg

    def _store_key(self) -> None:
        key = self.api_key.text().strip()
        if key:
            keystore.set_api_key(key)
            self._had_key = True
            self.api_key.clear()
            self.api_key.setPlaceholderText("•••• saved (leave empty to keep)")

    def _test(self) -> None:
        self._store_key()
        cfg = self._collect()
        self.test_btn.setEnabled(False)
        self.test_btn.setText("Testing…")

        def work() -> None:
            try:
                result, ok = make_backend(cfg).check(), True
            except BackendError as e:
                result, ok = str(e), False
            except Exception as e:  # noqa: BLE001
                result, ok = f"Unexpected error: {e!r}", False
            mw.taskman.run_on_main(lambda: self._tested(result, ok))

        threading.Thread(target=work, daemon=True).start()

    def _tested(self, result: str, ok: bool) -> None:
        self.test_btn.setEnabled(True)
        self.test_btn.setText("Test connection")
        (showInfo if ok else showWarning)(result, parent=self)

    def _edit_prompt(self) -> None:
        from .prompt_editor import open_prompt_editor

        open_prompt_editor(self)

    def _save(self) -> None:
        self._store_key()
        mw.addonManager.writeConfig(MODULE, self._collect())
        from . import hooks

        hooks.apply_config()
        self.accept()


def open_settings(parent=None) -> None:
    SettingsDialog(parent).exec()
