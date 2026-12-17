"""Anthropic Messages API adapter (R40-R42).

The API key comes from ``ANTHROPIC_API_KEY`` in the environment and nowhere
else: this module never accepts a key argument, never reads a config file, and
never passes ``api_key=`` to the SDK — it checks that the variable is *present*
and lets the SDK read it itself, so the key's value never enters draftsmith's
own memory or any message (R40; Security considerations, "Key hygiene").

``anthropic`` is imported lazily inside :func:`_load_anthropic`, so importing
this module — which the R44 boundary test does — never requires the
``[anthropic]`` extra, and this module is the only one in the package allowed to
import it.

The wire work is three pure functions on plain dicts (R41): :func:`build_request`,
:func:`parse_response`, :func:`classify_failure`. :class:`AnthropicClient` is
the thin shell around them. Every message raised here is assembled by
:func:`~draftsmith.adapters.adapter_message` from the constants below (R42).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from draftsmith.adapters import (
    ProviderUnavailableError,
    adapter_message,
    safe_label,
    sdk_installed,
)
from draftsmith.llm.client import (
    LLMAuthError,
    LLMError,
    LLMRequest,
    LLMResponse,
    LLMResponseError,
    LLMTransportError,
    ToolCall,
)

#: The optional extra this adapter needs, and the only credential source (R40).
SDK_NAME = "anthropic"
SDK_EXTRA = "draftsmith[anthropic]"
API_KEY_ENV = "ANTHROPIC_API_KEY"

#: The label a parse failure carries: the payload shape, never its content.
RESPONSE_LABEL = "anthropic messages response"

#: Stop reasons the Messages API documents. Anything else is a payload this
#: adapter will not guess at (R41).
KNOWN_STOP_REASONS = frozenset(
    {
        "end_turn",
        "max_tokens",
        "stop_sequence",
        "tool_use",
        "pause_turn",
        "refusal",
    }
)

#: Content block types this adapter reads. Others (e.g. thinking blocks) are
#: skipped rather than rejected, so a new block type is not an outage — but a
#: response consisting *only* of unknown blocks is still a parse failure.
TEXT_BLOCK = "text"
TOOL_USE_BLOCK = "tool_use"

# --- Summaries (R42): our own text, chosen by classification -----------------

EMPTY_CONTENT_SUMMARY = "the response carried no content blocks"
NO_USABLE_CONTENT_SUMMARY = "the response carried no text or tool_use block"
MISSING_TOOL_INPUT_SUMMARY = "a tool_use block carried no input object"
MISSING_TOOL_NAME_SUMMARY = "a tool_use block carried no tool name"
UNEXPECTED_STOP_REASON_SUMMARY = "the stop reason is not one this adapter understands"
NOT_A_MAPPING_SUMMARY = "the SDK returned something other than a message payload"

AUTH_SUMMARY = "the Anthropic API key is missing, invalid, or not permitted for this model"
NO_KEY_SUMMARY = f"{API_KEY_ENV} is not set in the environment"
THROTTLED_SUMMARY = "the Anthropic API rate-limited the request or was unavailable"
REJECTED_SUMMARY = "the Anthropic API rejected the request"
FAILED_SUMMARY = "the Anthropic API call failed"

# --- Failure-shape tables ----------------------------------------------------

#: SDK exception classes that mean the key or its permissions are the problem.
AUTH_EXCEPTION_NAMES = frozenset({"AuthenticationError", "PermissionDeniedError"})

#: SDK exception classes that are rate limits, server faults, or network faults.
TRANSPORT_EXCEPTION_NAMES = frozenset(
    {
        "APIConnectionError",
        "APIConnectionTimeoutError",
        "APIResponseValidationError",
        "APITimeoutError",
        "InternalServerError",
        "RateLimitError",
    }
)


# --- Pure request building (R41) ---------------------------------------------


def build_request(request: LLMRequest, model_id: str) -> dict[str, Any]:
    """Turn an :class:`LLMRequest` into ``messages.create`` keyword arguments (R41).

    Pure and total: no validation, no exceptions, so a shape the API dislikes
    comes back as a classified provider error rather than as an exception from a
    build step. Tool schemas are deep-copied, so the returned dict never aliases
    the frozen request's ``input_schema``.

    ``system`` and ``tools`` are omitted when empty, because the API rejects an
    empty tool list and treats an empty system prompt as an error.
    """
    payload: dict[str, Any] = {
        "model": model_id,
        "max_tokens": request.max_tokens,
        "messages": [
            {"role": message.role, "content": message.content} for message in request.messages
        ],
    }
    if request.system:
        payload["system"] = request.system
    if request.tools:
        payload["tools"] = [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": deepcopy(tool.input_schema),
            }
            for tool in request.tools
        ]
        if request.tool_choice:
            # R1's ``tool_choice`` names the single required tool; this is the
            # Messages encoding of "you must call exactly this one".
            payload["tool_choice"] = {"type": "tool", "name": request.tool_choice}
    return payload


# --- Pure response parsing (R41) ---------------------------------------------


def parse_response(payload: Mapping[str, Any]) -> LLMResponse:
    """Turn a Messages response dict into an :class:`LLMResponse` (R41).

    Raises:
        LLMResponseError: the payload carries no content blocks, carries only
            block types this adapter does not read, carries a ``tool_use`` block
            without a name or an input object, or reports a stop reason outside
            :data:`KNOWN_STOP_REASONS`. The message names the *shape* that was
            wrong and never quotes the payload (R42).
    """
    content = payload.get("content")
    if not isinstance(content, list) or not content:
        raise LLMResponseError(adapter_message(RESPONSE_LABEL, EMPTY_CONTENT_SUMMARY))

    texts: list[str] = []
    tool_calls: list[ToolCall] = []
    for block in content:
        if not isinstance(block, Mapping):
            continue
        block_type = block.get("type")
        if block_type == TEXT_BLOCK:
            text = block.get("text")
            if isinstance(text, str):
                texts.append(text)
        elif block_type == TOOL_USE_BLOCK:
            tool_calls.append(_tool_call(block))
    if not texts and not tool_calls:
        raise LLMResponseError(adapter_message(RESPONSE_LABEL, NO_USABLE_CONTENT_SUMMARY))

    stop_reason = payload.get("stop_reason")
    if not isinstance(stop_reason, str) or stop_reason not in KNOWN_STOP_REASONS:
        raise LLMResponseError(adapter_message(RESPONSE_LABEL, UNEXPECTED_STOP_REASON_SUMMARY))

    joined = "\n".join(text for text in texts if text)
    return LLMResponse(text=joined or None, tool_calls=tool_calls, stop_reason=stop_reason)


def _tool_call(block: Mapping[str, Any]) -> ToolCall:
    """One ``tool_use`` block as a :class:`ToolCall`, or a shape complaint.

    ``input`` is handed on unvalidated, exactly as R1 requires: validating it
    against the stage's model is ``StructuredCaller``'s job, so a wrong-but-
    well-formed payload stays a repairable validation failure (R3, R4) instead
    of becoming an adapter parse error.
    """
    name = block.get("name")
    if not isinstance(name, str) or not name:
        raise LLMResponseError(adapter_message(RESPONSE_LABEL, MISSING_TOOL_NAME_SUMMARY))
    tool_input = block.get("input")
    if not isinstance(tool_input, dict):
        raise LLMResponseError(adapter_message(RESPONSE_LABEL, MISSING_TOOL_INPUT_SUMMARY))
    return ToolCall(name=name, input=tool_input)


def response_payload(raw: object) -> Mapping[str, Any]:
    """The SDK's ``Message`` object as a plain mapping, for :func:`parse_response`.

    The SDK returns a pydantic model; dumping it here keeps every parsing rule
    in one pure function that canned dicts can drive (R41).

    Raises:
        LLMResponseError: the object is neither a mapping nor dumpable to one.
    """
    if isinstance(raw, Mapping):
        return raw
    dump = getattr(raw, "model_dump", None)
    dumped: object = None
    if callable(dump):
        try:
            dumped = dump()
        except Exception:
            dumped = None
    if isinstance(dumped, Mapping):
        return dumped
    raise LLMResponseError(adapter_message(RESPONSE_LABEL, NOT_A_MAPPING_SUMMARY))


# --- Pure failure classification (R41, R42) ----------------------------------


def classify_failure(*, exception_name: str, status_code: int | None = None) -> LLMError:
    """Map a provider failure's shape onto the R2 taxonomy (R41).

    Takes only plain values so it is testable without the SDK. Nothing from the
    provider's body reaches the message (R42).

    **Where sanitization happens (BUG-10, S32).** Matching ``exception_name``
    against this module's own frozensets cannot echo it — set membership returns
    a bool. Interpolating it into a message can, so it goes through
    :func:`~draftsmith.adapters.safe_label` on the way into
    :func:`~draftsmith.adapters.adapter_message` and nowhere else. This function
    is public and it is the one that builds the message, so the R42 guarantee is
    a property of *it* rather than of whatever the caller did first.

    Order matters: key problems first (retrying cannot help), then rate limits
    and server faults (retrying can), then any other 4xx as a rejected request.
    Anything unrecognized is treated as transport, which is retryable — the
    honest default when the adapter does not know what happened.
    """
    label = safe_label(exception_name)
    if exception_name in AUTH_EXCEPTION_NAMES or status_code in (401, 403):
        return LLMAuthError(adapter_message(label, AUTH_SUMMARY, status=status_code))
    if (
        exception_name in TRANSPORT_EXCEPTION_NAMES
        or status_code == 429
        or (status_code is not None and status_code >= 500)
    ):
        return LLMTransportError(adapter_message(label, THROTTLED_SUMMARY, status=status_code))
    if status_code is not None and 400 <= status_code < 500:
        return LLMResponseError(adapter_message(label, REJECTED_SUMMARY, status=status_code))
    return LLMTransportError(adapter_message(label, FAILED_SUMMARY, status=status_code))


def failure_shape(exc: BaseException) -> tuple[str, int | None]:
    """Read an SDK exception's class name and HTTP status.

    Duck-typed on ``exc.status_code``, which every ``anthropic.APIStatusError``
    carries, so no SDK import is needed here or in the tests.

    The class name is returned raw; :func:`classify_failure` matches on it and
    sanitizes it into the message label (BUG-10).
    """
    status = getattr(exc, "status_code", None)
    return (
        type(exc).__name__,
        status if isinstance(status, int) and not isinstance(status, bool) else None,
    )


def failure_from_exception(exc: BaseException) -> LLMError:
    """Classify an SDK exception into the R2 taxonomy (R41, R42)."""
    name, status = failure_shape(exc)
    return classify_failure(exception_name=name, status_code=status)


# --- The client (R40) --------------------------------------------------------


def _load_anthropic() -> Any:
    """Import ``anthropic`` on demand (R40).

    Presence is checked with :func:`~draftsmith.adapters.sdk_installed`, which
    does not import, so the "not installed" answer is produced without an
    exception to suppress (A-k1).

    Raises:
        ProviderUnavailableError: the ``[anthropic]`` extra is not installed.
            Named so R43's startup wiring can say exactly what is missing.
    """
    if not sdk_installed(SDK_NAME):
        raise ProviderUnavailableError(
            f"the anthropic provider needs the '{SDK_NAME}' package: pip install '{SDK_EXTRA}'"
        )
    import anthropic

    return anthropic


def api_key_present(environ: Mapping[str, str] | None = None) -> bool:
    """Whether ``ANTHROPIC_API_KEY`` is set to a non-empty value (R40, R43).

    Only presence is reported; the value is never returned, logged, or placed
    in a message (R42).
    """
    source = environ if environ is not None else os.environ
    return bool(source.get(API_KEY_ENV, "").strip())


def build_messages_api(environ: Mapping[str, str] | None = None) -> Any:
    """Build the SDK client, letting it read the key from the environment (R40).

    Presence is checked first so a missing key fails at startup with a message
    naming the *variable* — never its value — instead of surfacing as an opaque
    SDK error at the first request (R43).

    Raises:
        ProviderUnavailableError: the ``anthropic`` package is not installed.
        LLMAuthError: ``ANTHROPIC_API_KEY`` is unset or empty, or the SDK could
            not build a client.
    """
    anthropic = _load_anthropic()
    if not api_key_present(environ):
        raise LLMAuthError(adapter_message(SDK_NAME, NO_KEY_SUMMARY))
    failure: LLMError | None = None
    client: Any = None
    try:
        # No api_key argument: the SDK reads ANTHROPIC_API_KEY itself, so the
        # value never passes through draftsmith (R40).
        client = anthropic.Anthropic()
    except Exception as exc:
        failure = failure_from_exception(exc)
    if failure is not None:
        raise failure
    return client


class AnthropicClient:
    """An :class:`~draftsmith.llm.client.LLMClient` over the Messages API (R40).

    Satisfies the protocol structurally; no provider type appears in its
    signatures (R1). ``messages_api`` is injectable so the shell is exercisable
    with a stub, but the production path builds it from the environment.
    """

    def __init__(self, model_id: str, *, messages_api: Any | None = None) -> None:
        self.model_id = model_id
        self._api = messages_api if messages_api is not None else build_messages_api()

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Run one Messages call.

        Raises:
            LLMAuthError | LLMTransportError | LLMResponseError: only these
                (R2), with messages assembled from this module's constants
                and raised *outside* the handler, so neither ``__cause__`` nor
                ``__context__`` reaches the SDK exception and no provider text
                survives anywhere on what is raised (R42, A-k1).
        """
        payload = build_request(request, self.model_id)
        failure: LLMError | None = None
        raw: object = None
        try:
            raw = self._api.messages.create(**payload)
        except Exception as exc:
            failure = failure_from_exception(exc)
        if failure is not None:
            # Raised outside the handler: nothing of the provider's exception —
            # not even ``__context__`` — is reachable from what we raise (A-k1).
            raise failure
        return parse_response(response_payload(raw))


def create_client(model_id: str) -> AnthropicClient:
    """The factory R43's startup wiring calls (R40, R43).

    Fails here — at startup — rather than at the first request, with a sanitized
    one-line error naming the missing SDK or the unset environment variable.
    """
    return AnthropicClient(model_id)
