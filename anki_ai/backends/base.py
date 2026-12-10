"""Backend interface. Backends are called from a worker thread, never the Qt main thread."""

from __future__ import annotations

import threading
from typing import Callable, Protocol

Message = dict  # {"role": "user" | "assistant", "content": str}


class BackendError(Exception):
    """An error with a message that is safe and useful to show to the user."""


class NotSignedIn(BackendError):
    """Claude Code has no valid sign-in; the panel offers a Sign in button for this."""


class Cancelled(Exception):
    pass


class Backend(Protocol):
    name: str

    def stream(
        self,
        system: str,
        messages: list[Message],
        on_text: Callable[[str], None],
        cancel: threading.Event,
    ) -> str:
        """Stream a reply, calling on_text with each text delta. Returns the full text."""
        ...

    def complete_json(
        self,
        system: str,
        messages: list[Message],
        schema: dict,
        cancel: threading.Event,
    ) -> str:
        """Return a reply that should be a JSON object matching schema (raw text)."""
        ...

    def check(self) -> str:
        """Quick health check. Returns a human-readable status or raises BackendError."""
        ...
