"""Backend that runs the user's own Claude Code CLI (`claude -p`).

Claude Code is Anthropic's official client and is signed in with the user's
Claude Pro/Max plan, so questions count against their subscription instead of
API billing. Tools are disabled and the process runs in an empty temporary
directory: it's a pure chat.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Iterable

from .base import BackendError, Cancelled, Message, NotSignedIn

COMMON_LOCATIONS = [
    "~/.local/bin/claude",
    "~/.claude/local/claude",
    "/opt/homebrew/bin/claude",
    "/usr/local/bin/claude",
    "~/.npm-global/bin/claude",
    "~/.bun/bin/claude",
    "~/AppData/Roaming/npm/claude.cmd",
]
EXTRA_PATH = ["~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]

# Flags that older CLI versions may not know; dropped automatically if rejected.
OPTIONAL_FLAGS: list[list[str]] = [
    ["--tools", ""],
    ["--no-session-persistence"],
    ["--include-partial-messages"],
]

INSTALL_HINT = (
    "Claude Code was not found. Install it (see https://claude.com/claude-code), "
    "run `claude` once in a terminal and sign in with your Claude account. "
    "If it's installed in an unusual place, set its path in Tools → Ask Claude Settings."
)


def find_claude(configured: str = "") -> str | None:
    if configured:
        p = os.path.expanduser(configured)
        return p if os.path.isfile(p) else None
    found = shutil.which("claude")
    if found:
        return found
    for loc in COMMON_LOCATIONS:
        p = os.path.expanduser(loc)
        if os.path.isfile(p):
            return p
    return None


def flatten_conversation(messages: list[Message]) -> str:
    """The CLI takes one prompt per call, so earlier turns are inlined as a transcript."""
    if len(messages) == 1:
        return messages[0]["content"]
    *history, last = messages
    parts = ["Here is our conversation so far:\n"]
    for m in history:
        who = "User" if m["role"] == "user" else "You (assistant)"
        parts.append(f"<turn speaker=\"{who}\">\n{m['content']}\n</turn>")
    parts.append("\nNow reply to the user's latest message:\n\n" + last["content"])
    return "\n".join(parts)


class StreamParser:
    """Parses `--output-format stream-json` lines into text deltas + the final result."""

    def __init__(self) -> None:
        self.saw_partial = False
        self.text_parts: list[str] = []
        self.result: str | None = None
        self.error: str | None = None
        self.synthetic = ""

    def feed(self, line: str) -> Iterable[str]:
        line = line.strip()
        if not line:
            return []
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            return []
        kind = obj.get("type")
        if kind == "stream_event":
            ev = obj.get("event") or {}
            delta = ev.get("delta") or {}
            if ev.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                self.saw_partial = True
                text = delta.get("text", "")
                self.text_parts.append(text)
                return [text]
            return []
        if kind == "assistant" and not self.saw_partial:
            message = obj.get("message") or {}
            texts = [b.get("text", "") for b in message.get("content") or [] if b.get("type") == "text"]
            if message.get("model") == "<synthetic>":
                # Claude Code reports its own failures (e.g. an expired sign-in) as a reply.
                # The "result" line says whether it really was an error.
                self.synthetic = "".join(texts)
                return []
            self.text_parts.extend(texts)
            return texts
        if kind == "result":
            if obj.get("is_error") or obj.get("subtype", "success") != "success":
                self.error = str(obj.get("result") or self.synthetic or obj.get("subtype") or "Unknown error")
            else:
                self.result = obj.get("result")
        return []

    @property
    def text(self) -> str:
        joined = "".join(self.text_parts)
        return joined if joined.strip() else (self.result or self.synthetic)


class ClaudeCliBackend:
    name = "Claude Code (your subscription)"

    def __init__(self, model: str, claude_path: str = "") -> None:
        self.model = model
        self.claude_path = claude_path
        self._dropped_flags: set[str] = set()

    # ------------------------------------------------------------ plumbing

    def _binary(self) -> str:
        path = find_claude(self.claude_path)
        if not path:
            raise BackendError(INSTALL_HINT)
        return path

    def _env(self) -> dict:
        env = dict(os.environ)
        # Make sure the subscription login is used, not an API key from the environment.
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop("ANTHROPIC_AUTH_TOKEN", None)
        extra = [os.path.expanduser(p) for p in EXTRA_PATH]
        env["PATH"] = os.pathsep.join([env.get("PATH", "")] + extra)
        return env

    def _command(self, system: str) -> list[str]:
        cmd = [
            self._binary(),
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--system-prompt",
            system,
        ]
        if self.model:
            cmd += ["--model", self.model]
        for flag in OPTIONAL_FLAGS:
            if flag[0] not in self._dropped_flags:
                cmd += flag
        return cmd

    def _run(
        self,
        system: str,
        prompt: str,
        on_text: Callable[[str], None] | None,
        cancel: threading.Event,
    ) -> str:
        for _attempt in range(len(OPTIONAL_FLAGS) + 1):
            try:
                return self._run_once(system, prompt, on_text, cancel)
            except _UnknownFlag as e:
                self._dropped_flags.add(e.flag)
        raise BackendError("Your Claude Code version seems too old. Please update it (`claude update`).")

    def _run_once(
        self,
        system: str,
        prompt: str,
        on_text: Callable[[str], None] | None,
        cancel: threading.Event,
    ) -> str:
        cmd = self._command(system)
        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        with tempfile.TemporaryDirectory(prefix="anki-ask-claude-") as cwd:
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=cwd,
                    env=self._env(),
                    text=True,
                    encoding="utf-8",
                    bufsize=1,
                    **kwargs,
                )
            except OSError as e:
                raise BackendError(f"Couldn't start Claude Code: {e}") from e

            stderr_chunks: list[str] = []
            t_err = threading.Thread(target=lambda: stderr_chunks.append(proc.stderr.read()), daemon=True)
            t_err.start()

            def watch_cancel() -> None:
                while proc.poll() is None:
                    if cancel.wait(0.2):
                        proc.kill()
                        return

            threading.Thread(target=watch_cancel, daemon=True).start()

            try:
                proc.stdin.write(prompt)
                proc.stdin.close()
            except OSError:
                pass

            parser = StreamParser()
            for line in proc.stdout:
                for delta in parser.feed(line):
                    if on_text and delta:
                        on_text(delta)
            proc.wait()
            t_err.join(timeout=2)
            for pipe in (proc.stdout, proc.stderr):
                try:
                    pipe.close()
                except OSError:
                    pass

        if cancel.is_set():
            raise Cancelled()
        stderr = "".join(stderr_chunks).strip()
        if proc.returncode != 0 and not parser.text:
            low = stderr.lower()
            if "unknown option" in low or "unknown argument" in low:
                for flag in OPTIONAL_FLAGS:
                    if flag[0] in stderr and flag[0] not in self._dropped_flags:
                        raise _UnknownFlag(flag[0])
            raise _make_error(parser.error or stderr or f"exit code {proc.returncode}")
        if parser.error:
            raise _make_error(parser.error)
        return parser.text

    # ------------------------------------------------------------ Backend API

    def stream(self, system, messages, on_text, cancel) -> str:
        return self._run(system, flatten_conversation(messages), on_text, cancel)

    def complete_json(self, system, messages, schema, cancel) -> str:
        prompt = flatten_conversation(messages) + (
            "\n\nRespond with ONLY a JSON object (no prose, no code fences) matching this "
            "JSON schema:\n" + json.dumps(schema)
        )
        return self._run(system, prompt, None, cancel)

    def sign_in(self, cancel: threading.Event, timeout: float = 300) -> None:
        """Opens the browser sign-in and waits until it's finished, cancelled or timed out."""
        cmd = [self._binary(), "auth", "login", "--claudeai"]
        kwargs = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=self._env(),
                **kwargs,
            )
        except OSError as e:
            raise BackendError(f"Couldn't start the sign-in: {e}") from e
        deadline = time.monotonic() + timeout
        while proc.poll() is None:
            cancelled = cancel.wait(0.2)
            if cancelled or time.monotonic() > deadline:
                proc.kill()
                proc.wait()
                if cancelled:
                    raise Cancelled()
                raise NotSignedIn("The sign-in wasn't finished in time. Please try again.")
        if proc.returncode != 0:
            raise NotSignedIn(
                "The sign-in didn't work. Try again, or run "
                "`~/.local/bin/claude auth login` in a terminal to see the details."
            )

    def check(self) -> str:
        path = self._binary()
        try:
            out = subprocess.run(
                [path, "--version"], capture_output=True, text=True, timeout=30, env=self._env()
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise BackendError(f"Couldn't run Claude Code: {e}") from e
        version = (out.stdout or out.stderr).strip()
        reply = self._run("Reply with exactly: OK", "Say OK.", None, threading.Event())
        return f"Claude Code {version} at {path}\nTest reply: {reply.strip()[:60]}"


class _UnknownFlag(Exception):
    def __init__(self, flag: str) -> None:
        super().__init__(flag)
        self.flag = flag


def _make_error(msg: str) -> BackendError:
    low = msg.lower()
    if any(hint in low for hint in ("/login", "auth login", "not logged in", "authenticat", "invalid api key")):
        return NotSignedIn(
            "Claude Code isn't signed in, or the sign-in has expired. Use the **Sign in** button in the "
            "Ask Claude panel, or run `~/.local/bin/claude auth login` in a terminal."
        )
    if "usage limit" in low or "rate limit" in low or "limit reached" in low:
        return BackendError(f"Your Claude plan's usage limit was reached. Details: {msg}")
    return BackendError(f"Claude Code error: {msg}")
