from __future__ import annotations

from .base import Backend, BackendError, Cancelled, NotSignedIn  # noqa: F401


def make_backend(cfg: dict) -> "Backend":
    model = cfg.get("model") or "claude-sonnet-5-5"
    if cfg.get("backend") == "api":
        from .. import keystore
        from .anthropic_api import AnthropicApiBackend

        return AnthropicApiBackend(keystore.get_api_key(), model, cfg.get("effort", "low"))
    from .claude_cli import ClaudeCliBackend

    return ClaudeCliBackend(model, cfg.get("claude_path", ""))
