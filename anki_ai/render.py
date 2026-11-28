"""Markdown → HTML for chat bubbles, keeping LaTeX intact for MathJax."""

from __future__ import annotations

import html
import re

_MATH_RE = re.compile(
    r"(\\\[.*?\\\]|\\\(.*?\\\)|\$\$.*?\$\$|(?<![\\$\w])\$(?!\s)[^$\n]+?(?<!\s)\$(?!\w))",
    re.S,
)


def _normalize_dollars(tex: str) -> str:
    """Anki's MathJax is configured for \\( \\) and \\[ \\]; convert $ delimiters."""
    if tex.startswith("$$"):
        return "\\[" + tex[2:-2] + "\\]"
    if tex.startswith("$"):
        return "\\(" + tex[1:-1] + "\\)"
    return tex


def markdown_to_html(text: str) -> str:
    try:
        import markdown  # shipped with Anki
    except Exception:  # pragma: no cover
        return "<p>" + html.escape(text).replace("\n", "<br>") + "</p>"

    stash: list[str] = []

    def protect(m: re.Match) -> str:
        stash.append(html.escape(_normalize_dollars(m.group(0)), quote=False))
        return f"ZZMATH{len(stash) - 1}ZZ"

    protected = _MATH_RE.sub(protect, text)
    out = markdown.markdown(
        protected, extensions=["fenced_code", "tables", "sane_lists", "nl2br"], output_format="html"
    )
    return re.sub(r"ZZMATH(\d+)ZZ", lambda m: stash[int(m.group(1))], out)
