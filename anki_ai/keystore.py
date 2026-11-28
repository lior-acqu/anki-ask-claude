"""API key storage: macOS Keychain when available, otherwise the add-on's own folder."""

from __future__ import annotations

import os
import subprocess
import sys

SERVICE = "anki-ask-claude"
ACCOUNT = "anthropic-api-key"
_FALLBACK = os.path.join(os.path.dirname(__file__), "user_files", "api_key.txt")


def _mac() -> bool:
    return sys.platform == "darwin"


def get_api_key() -> str:
    if _mac():
        r = subprocess.run(
            ["security", "find-generic-password", "-s", SERVICE, "-a", ACCOUNT, "-w"],
            capture_output=True, text=True,
        )
        if r.returncode == 0:
            return r.stdout.strip()
    try:
        with open(_FALLBACK, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def set_api_key(key: str) -> str:
    """Stores the key and returns where it was stored."""
    key = key.strip()
    if _mac():
        if not key:
            subprocess.run(["security", "delete-generic-password", "-s", SERVICE, "-a", ACCOUNT], capture_output=True)
            return "Keychain"
        r = subprocess.run(
            ["security", "add-generic-password", "-U", "-s", SERVICE, "-a", ACCOUNT, "-w", key],
            capture_output=True, text=True,
        )
        if r.returncode == 0:
            return "Keychain"
    os.makedirs(os.path.dirname(_FALLBACK), exist_ok=True)
    with open(_FALLBACK, "w", encoding="utf-8") as f:
        f.write(key)
    try:
        os.chmod(_FALLBACK, 0o600)
    except OSError:
        pass
    return "add-on folder (user_files)"
