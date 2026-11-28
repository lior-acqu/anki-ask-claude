"""Backend that calls the Claude API with an Anthropic API key (pay as you go)."""

from __future__ import annotations

import threading
from typing import Callable

from .base import BackendError, Cancelled, Message

# Models that support server-side refusal fallbacks ("default" routing).
FALLBACK_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5", "claude-opus-5", "claude-fable-5-2", "claude-fable-5-1"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _import_sdk():
    try:
        import anthropic  # vendored, see anki_ai/vendor
    except Exception as e:  # pragma: no cover - depends on platform wheels
        raise BackendError(
            f"The bundled Anthropic SDK couldn't be loaded on this system ({e}). "
            "Use the Claude Code backend instead."
        ) from e
    return anthropic


class AnthropicApiBackend:
    name = "Anthropic API key"

    def __init__(self, api_key: str, model: str, effort: str = "low") -> None:
        if not api_key:
            raise BackendError("No API key set. Add one in Tools → Ask Claude Settings.")
        self.anthropic = _import_sdk()
        self.client = self.anthropic.Anthropic(api_key=api_key, max_retries=2)
        self.model = model
        self.effort = effort or "low"

    def _params(self, system: str, messages: list[Message], max_tokens: int) -> dict:
        return dict(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=messages,
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort},
        )

    def _open_stream(self, params: dict):
        if self.model in FALLBACK_MODELS:
            return self.client.beta.messages.stream(**params, betas=[FALLBACK_BETA], fallbacks="default")
        return self.client.messages.stream(**params)

    def _translate(self, e: Exception) -> BackendError:
        a = self.anthropic
        if isinstance(e, a.AuthenticationError):
            return BackendError("The API key was rejected. Check it in Tools → Ask Claude Settings.")
        if isinstance(e, a.PermissionDeniedError):
            return BackendError(f"Your API key doesn't have access to {self.model}.")
        if isinstance(e, a.NotFoundError):
            return BackendError(f"Model {self.model!r} was not found. Pick another one in settings.")
        if isinstance(e, a.RateLimitError):
            return BackendError("Rate limited by the API. Wait a moment and try again.")
        if isinstance(e, a.APIStatusError):
            return BackendError(f"API error {e.status_code}: {getattr(e, 'message', e)}")
        if isinstance(e, a.APIConnectionError):
            return BackendError("Couldn't reach the Claude API. Check your internet connection.")
        return BackendError(f"Unexpected error: {e}")

    def stream(self, system, messages, on_text: Callable[[str], None], cancel: threading.Event) -> str:
        parts: list[str] = []
        try:
            with self._open_stream(self._params(system, messages, 32000)) as stream:
                for text in stream.text_stream:
                    if cancel.is_set():
                        stream.close()
                        raise Cancelled()
                    parts.append(text)
                    on_text(text)
                final = stream.get_final_message()
        except (Cancelled, BackendError):
            raise
        except Exception as e:
            raise self._translate(e) from e
        if final.stop_reason == "refusal":
            note = "\n\n*(Claude declined to answer this request.)*"
            on_text(note)
            parts.append(note)
        elif final.stop_reason == "max_tokens":
            note = "\n\n*(Reply was cut off because it got too long.)*"
            on_text(note)
            parts.append(note)
        return "".join(parts)

    def complete_json(self, system, messages, schema, cancel: threading.Event) -> str:
        params = self._params(system, messages, 16000)
        params["output_config"] = {
            "effort": self.effort,
            "format": {"type": "json_schema", "schema": schema},
        }
        try:
            with self._open_stream(params) as stream:
                for _ in stream.text_stream:
                    if cancel.is_set():
                        stream.close()
                        raise Cancelled()
                final = stream.get_final_message()
        except (Cancelled, BackendError):
            raise
        except Exception as e:
            raise self._translate(e) from e
        if final.stop_reason == "refusal":
            raise BackendError("Claude declined this request.")
        return "".join(b.text for b in final.content if getattr(b, "type", "") == "text")

    def check(self) -> str:
        try:
            msg = self.client.messages.create(
                model=self.model,
                max_tokens=64,
                messages=[{"role": "user", "content": "Say OK."}],
                output_config={"effort": "low"},
            )
        except Exception as e:
            raise self._translate(e) from e
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        return f"API key works with {self.model}. Test reply: {text.strip()[:60]}"
