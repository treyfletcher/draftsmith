"""Real provider adapters, and the message hygiene every one of them obeys (R40-R42).

Two adapters live here — :mod:`draftsmith.adapters.bedrock` and
:mod:`draftsmith.adapters.anthropic` — and they are the only modules in the
package that import ``boto3`` / ``anthropic``, each lazily inside a function, so
the rest of draftsmith works with neither extra installed (R40, R44, AC12).
Nothing imports this subpackage except ``web`` (R44).

**R42 is enforced here, by construction rather than by discipline.** An adapter
never interpolates provider text into an exception message. Every message is
assembled by :func:`adapter_message` from three sources, all of which originate
in draftsmith's own source or in a bounded integer:

1. a *label* — either a module constant naming the adapter, or the provider
   exception's class name passed through :func:`safe_class_name`, which is a
   CamelCase exception-class name from the SDK's own class definitions and is
   rejected outright if it does not look like one;
2. a *summary* — one of a fixed set of module constants chosen by
   classification, never a string that came off the wire;
3. an optional HTTP *status*, an ``int``.

Request bodies, response bodies, prompt text, headers, credentials and
environment-variable values therefore have no path into a message at all.
Classification reads provider error codes but never echoes them: a recognized
code selects one of our own summaries, and an unrecognized one selects the
generic summary. Adapters also capture a provider exception and raise *outside*
the handler, so neither ``__cause__`` nor ``__context__`` on what they raise
reaches the provider's exception, and provider text cannot survive on a
traceback either (A-k1). ``raise ... from None`` would not do this: it clears
the implicit cause chain's *display*, but leaves ``__context__`` set.

The increment-4 review flagged that the web layer's 502 handling guarantees only
*shape* (single line, length cap) — see S25 — so this module is what guarantees
*content*.
"""

from __future__ import annotations

import importlib.util
import re
import sys

from draftsmith.llm.client import single_line

#: Longest adapter message. Well under the 400-char cap the HTTP layer applies
#: (R36), because these messages are assembled from short constants.
MAX_ADAPTER_MESSAGE_CHARS = 200

#: Used when a provider exception's class name does not look like a class name.
FALLBACK_LABEL = "ProviderError"

#: An *exception class name* and nothing else: CamelCase, no underscores, no
#: punctuation, short, ending in the suffix every exception class in botocore,
#: the Anthropic SDK and the standard library uses, and carrying no long run of
#: uniform-case characters.
#:
#: Two independent conditions, because BUG-9 showed that either one alone is
#: defeated:
#:
#: 1. **The suffix.** "Is an identifier" admits exactly the shapes AWS
#:    credentials take — an access key id is 20 uppercase alphanumerics, a
#:    perfectly valid identifier — and a credential does not end in
#:    ``Error``/``Exception``.
#: 2. **No run of 8+ uppercase-or-digit characters.** The suffix on its own is
#:    defeated by appending it: ``AKIAIOSFODNN7EXAMPLEError`` satisfies
#:    condition 1, and an end-to-end probe found it rendered verbatim into a
#:    502 body. Credentials are long uniform-case runs; CamelCase class names
#:    are not. The longest run in any real exception name checked — 60 of them
#:    across botocore, the Anthropic SDK and the standard library,
#:    ``SSLEOFError`` and ``HTTPClientError`` included — is six.
#:
#: What still passes is a short mixed-case token, which no credential format
#: produces at a length that would still be a secret. This is defence in depth
#: rather than the primary control: botocore builds its modeled error classes
#: from a bundled service model and falls back to plain ``ClientError`` for an
#: unmodeled code, so a provider *response* cannot choose this string.
#:
#: The cost is that an SDK exception named without the conventional suffix, or
#: with a seven-letter acronym, renders as :data:`FALLBACK_LABEL` — a safe
#: degradation, and the same trade A-k2 makes elsewhere. The lookahead is
#: bounded and linear; there is no backtracking blowup here.
_CLASS_NAME = re.compile(r"(?![A-Za-z0-9]*[A-Z0-9]{8})[A-Z][A-Za-z0-9]{0,32}(?:Error|Exception)\Z")


class ProviderUnavailableError(RuntimeError):
    """A provider adapter cannot be constructed because its SDK is missing (R43).

    Raised at construction time — never from ``complete`` (R2) — so provider
    selection can fail at startup with a single sanitized line naming the
    missing package, rather than mid-session.
    """

    def __init__(self, message: str) -> None:
        flattened = single_line(message)[:MAX_ADAPTER_MESSAGE_CHARS]
        super().__init__(flattened)
        self.message = flattened


def sdk_installed(name: str) -> bool:
    """Whether a provider SDK can be imported, **without importing it** (R40).

    Both adapters answer "is the extra installed?" through this, so a missing
    SDK is reported as a plain ``False`` rather than as an exception another
    handler would have to suppress (A-k1). Already-imported modules count as
    installed, which also covers a test that injects a stub. ``find_spec``
    itself raises for a module in ``sys.modules`` with no ``__spec__`` and for
    an unimportable parent package; both mean "not usable here".
    """
    if name in sys.modules:
        return True
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def safe_class_name(exc: BaseException) -> str:
    """The exception's class name if it looks like one, else :data:`FALLBACK_LABEL`.

    SDK exception classes are defined in the SDK's own source (botocore builds
    its modeled errors from a bundled service model, not from the response
    body), so this is code-derived text. The pattern is belt and braces: it
    bounds the length, rejects every character class a key, a header or a
    payload fragment would need, and — because credentials are identifiers too
    (BUG-9) — requires both the ``Error``/``Exception`` suffix and the absence
    of the long uniform-case runs credentials are made of. See
    :data:`_CLASS_NAME` for why neither condition suffices alone.
    """
    return safe_label(type(exc).__name__)


def safe_label(name: str) -> str:
    """The name-level guard, for callers that hold a name rather than an exception.

    Exposed so every function that can build an adapter message sanitizes its
    own input rather than relying on a caller having done it (BUG-10): the
    guarantee is a property of the message-building boundary, not of the
    current call graph.
    """
    flattened = single_line(name).strip()
    return flattened if _CLASS_NAME.fullmatch(flattened) else FALLBACK_LABEL


def adapter_message(label: str, summary: str, *, status: int | None = None) -> str:
    """Assemble one sanitized single-line adapter message (R42).

    Args:
        label: the provider exception's class name, or a module constant
            naming the adapter and the payload shape it could not parse.
        summary: one of the adapter's own summary constants — never provider
            text.
        status: an HTTP status code, when the provider supplied one.

    Returns:
        ``"<label>: <summary>"``, plus ``" (HTTP <status>)"`` when a status is
        known, flattened to one line and capped.
    """
    detail = f"{label}: {summary}"
    if status is not None:
        detail = f"{detail} (HTTP {status})"
    return single_line(detail)[:MAX_ADAPTER_MESSAGE_CHARS]


__all__ = [
    "FALLBACK_LABEL",
    "MAX_ADAPTER_MESSAGE_CHARS",
    "ProviderUnavailableError",
    "adapter_message",
    "safe_class_name",
    "safe_label",
    "sdk_installed",
]
