"""The single shared Markdown escaper for both renderers (R26).

One definition, imported by ``archdoc.py`` and ``cost.py`` — the spec's
Modularity notes require exactly one (this is the ``_escape`` R26 names; it is
public here only because it is shared across modules).

The table is equivalent to spend-sentinel's ``render/markdown.py``: ``&``,
``<``, ``>``, ``|``, `` ` ``, ``[`` and ``]`` become entities and every
non-printable character becomes a space. A crafted component name or LLM string
therefore cannot inject a table row, raw HTML, a link or image, or spoof a
heading — the worst it can do is render as ugly escaped text.

Residual, accepted as in spend-sentinel: a bare URL may still be autolinked as
itself, and ``*``/``_`` can restyle text. Neither alters document structure nor
mislabels a link.
"""

from __future__ import annotations

ESCAPES = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    # Pipes would open new table cells and columns.
    "|": "&#124;",
    # Backticks would open code spans and hide following markup.
    "`": "&#96;",
    # Square brackets build link and image syntax ([label](url), ![alt](url)):
    # a crafted name could otherwise render a phishing link with an arbitrary
    # label, or an auto-loading image beacon.
    "[": "&#91;",
    "]": "&#93;",
}


def escape(text: str) -> str:
    """Neutralize Markdown/HTML-significant and non-printable characters (R26)."""
    out: list[str] = []
    for char in text:
        if char in ESCAPES:
            out.append(ESCAPES[char])
        elif char.isprintable():
            out.append(char)
        else:
            out.append(" ")
    return "".join(out)
