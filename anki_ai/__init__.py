"""Ask Claude – chat with Claude about the Anki card in front of you.

Entry point: Anki imports this package at startup.
"""

import os
import sys

_VENDOR = os.path.join(os.path.dirname(__file__), "vendor")
if os.path.isdir(_VENDOR) and _VENDOR not in sys.path:
    # Appended (not prepended) so Anki's own copies of shared libraries win.
    sys.path.append(_VENDOR)

from aqt import mw  # noqa: E402

if mw is not None:
    from . import hooks

    hooks.setup()
