"""The :class:`Stage` protocol and the deterministic prompt-template loader (R8).

A stage is a pure request builder: given a session it produces the system
prompt and messages for one structured call and names the pydantic model the
response must validate against. It performs no I/O and holds no session state —
the engine runs the call and decides what to commit (R16).

Templates are package data under ``prompts/`` and are filled with
:class:`string.Template` substitution only: no timestamps, no randomness, no
dict-order dependence, so the same session state always yields the same prompt
bytes (R8, R46).
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import cache
from importlib import resources
from string import Template

from draftsmith.core.models import Stage

__all__ = ["Stage", "bullet_list", "inline_list", "load_template", "render_prompt"]

_PROMPT_PACKAGE = "draftsmith.stages.prompts"

# ``Stage`` is defined in ``core.models`` and re-exported here, which is the
# import path stages and their tests use: the engine must reference the type,
# and ``core`` may not import ``stages`` (R44). Same protocol object either way.


@cache
def load_template(name: str) -> str:
    """Read a prompt template shipped as package data (``prompts/<name>.md``)."""
    return (resources.files(_PROMPT_PACKAGE) / f"{name}.md").read_text(encoding="utf-8")


def render_prompt(name: str, /, **values: str) -> str:
    """Fill a template deterministically; unknown or missing keys raise."""
    return Template(load_template(name)).substitute(values)


def bullet_list(items: Sequence[str], *, empty: str = "- (none recorded)") -> str:
    """Render items as a Markdown bullet list, preserving their given order.

    Order is meaningful for interview notes and assumptions (R10), so this
    never sorts; the vocabulary lists that must be sorted are sorted by
    :class:`~draftsmith.core.models.DesignVocabulary` itself.
    """
    if not items:
        return empty
    return "\n".join(f"- {item}" for item in items)


def inline_list(items: Sequence[str]) -> str:
    """Render items as a comma-separated inline list for prompt enumerations."""
    return ", ".join(items) if items else "(none)"
