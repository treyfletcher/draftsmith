"""AWS Bedrock adapter over the ``converse`` API (R40-R42).

Credentials come from the standard IAM chain and nowhere else: there is no key
parameter, no key flag, no config file read — :func:`create_client` builds a
plain ``boto3`` session and lets botocore resolve environment variables, the
shared config, SSO, or the instance/task role exactly as every other AWS tool
does (R40; Security considerations, "Key hygiene").

``boto3`` is imported lazily inside :func:`_load_boto3`, so importing this
module — which the R44 boundary test does — never requires the ``[aws]`` extra,
and this module is the only one in the package allowed to import it.

The wire work is three pure functions that take and return plain dicts (R41):

- :func:`build_request` — :class:`LLMRequest` to a ``converse`` keyword dict;
- :func:`parse_response` — a ``converse`` response dict to :class:`LLMResponse`;
- :func:`classify_failure` — a provider failure's *shape* (exception class name,
  error code, HTTP status) to the R2 taxonomy.

None of them touches the network or an SDK object, so the whole mapping is
testable on canned payloads with neither installed. :class:`BedrockClient` is
the thin shell that calls the SDK and hands the results to them.

Every message this module raises is assembled by
:func:`~draftsmith.adapters.adapter_message` from the constants below (R42).
"""

from __future__ import annotations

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

#: The optional extra this adapter needs, and the runtime service it calls.
SDK_NAME = "boto3"
SDK_EXTRA = "draftsmith[aws]"
SERVICE_NAME = "bedrock-runtime"

#: The label a parse failure carries: the payload shape, never its content.
RESPONSE_LABEL = "bedrock converse response"

#: Stop reasons the ``converse`` API documents. Anything else is a payload this
#: adapter will not guess at (R41).
KNOWN_STOP_REASONS = frozenset(
    {
        "end_turn",
        "tool_use",
        "max_tokens",
        "stop_sequence",
        "guardrail_intervened",
        "content_filtered",
    }
)

# --- Summaries (R42): our own text, chosen by classification -----------------

NO_OUTPUT_SUMMARY = "the payload carried no output message"
EMPTY_CONTENT_SUMMARY = "the response carried no content blocks"
NO_USABLE_CONTENT_SUMMARY = "the response carried no text or toolUse block"
MISSING_TOOL_INPUT_SUMMARY = "a toolUse block carried no input object"
MISSING_TOOL_NAME_SUMMARY = "a toolUse block carried no tool name"
UNEXPECTED_STOP_REASON_SUMMARY = "the stop reason is not one this adapter understands"
NOT_A_MAPPING_SUMMARY = "the SDK returned something other than a response mapping"

AUTH_SUMMARY = "AWS credentials are missing, expired, or not authorized for Bedrock"
NO_CREDENTIALS_SUMMARY = (
    "no AWS credentials were found in the standard chain "
    "(environment, shared config, SSO, or instance role)"
)
NO_REGION_SUMMARY = "no AWS region is configured; set AWS_REGION or a region in the AWS config"
THROTTLED_SUMMARY = "Bedrock throttled the request or was unavailable"
REJECTED_SUMMARY = "Bedrock rejected the request"
FAILED_SUMMARY = "the Bedrock call failed"

# --- Failure-shape tables ----------------------------------------------------

#: Service error codes that mean "retry could work" (throttling, 5xx-ish).
TRANSPORT_ERROR_CODES = frozenset(
    {
        "InternalFailure",
        "InternalServerException",
        "ModelNotReadyException",
        "ModelTimeoutException",
        "RequestTimeout",
        "RequestTimeoutException",
        "ServiceQuotaExceededException",
        "ServiceUnavailable",
        "ServiceUnavailableException",
        "SlowDown",
        "ThrottlingException",
        "TooManyRequestsException",
    }
)

#: Service error codes that mean the caller's identity is the problem.
AUTH_ERROR_CODES = frozenset(
    {
        "AccessDenied",
        "AccessDeniedException",
        "AuthFailure",
        "ExpiredToken",
        "ExpiredTokenException",
        "InvalidAccessKeyId",
        "InvalidClientTokenId",
        "InvalidSignatureException",
        "MissingAuthenticationToken",
        "SignatureDoesNotMatch",
        "UnauthorizedOperation",
        "UnrecognizedClientException",
    }
)

#: botocore exception classes raised before a request is signed or sent.
AUTH_EXCEPTION_NAMES = frozenset(
    {
        "CredentialRetrievalError",
        "NoCredentialsError",
        "PartialCredentialsError",
        "ProfileNotFound",
        "SSOTokenLoadError",
        "TokenRetrievalError",
        "UnauthorizedSSOTokenError",
    }
)

#: botocore exception classes that are network or endpoint failures.
TRANSPORT_EXCEPTION_NAMES = frozenset(
    {
        "ConnectionClosedError",
        "ConnectionError",
        "ConnectTimeoutError",
        "EndpointConnectionError",
        "HTTPClientError",
        "IncompleteReadError",
        "ProxyConnectionError",
        "ReadTimeoutError",
        "ResponseStreamingError",
        "SSLError",
    }
)

#: botocore exception classes that mean the session is misconfigured. Mapped to
#: ``LLMAuthError`` because they are not retryable and, like a missing key, they
#: are fixed by changing the environment rather than by trying again.
CONFIG_EXCEPTION_NAMES = frozenset(
    {
        "EndpointResolutionError",
        "InvalidRegionError",
        "NoRegionError",
    }
)


# --- Pure request building (R41) ---------------------------------------------


def build_request(request: LLMRequest, model_id: str) -> dict[str, Any]:
    """Turn an :class:`LLMRequest` into ``converse`` keyword arguments (R41).

    Pure and total: it performs no validation and raises nothing, so a shape the
    API dislikes comes back as a classified provider error rather than as an
    exception from a build step that ``complete`` would have to re-wrap. The
    tool schemas are deep-copied, so the returned dict never aliases the frozen
    request's ``input_schema`` and the SDK cannot mutate it.

    ``system`` and ``toolConfig`` are omitted when empty, because the API
    rejects both an empty system list and an empty tool list.
    """
    payload: dict[str, Any] = {
        "modelId": model_id,
        "messages": [
            {"role": message.role, "content": [{"text": message.content}]}
            for message in request.messages
        ],
        "inferenceConfig": {"maxTokens": request.max_tokens},
    }
    if request.system:
        payload["system"] = [{"text": request.system}]
    if request.tools:
        tool_config: dict[str, Any] = {
            "tools": [
                {
                    "toolSpec": {
                        "name": tool.name,
                        "description": tool.description,
                        "inputSchema": {"json": deepcopy(tool.input_schema)},
                    }
                }
                for tool in request.tools
            ]
        }
        if request.tool_choice:
            # R1's ``tool_choice`` names the single required tool; this is the
            # converse encoding of "you must call exactly this one".
            tool_config["toolChoice"] = {"tool": {"name": request.tool_choice}}
        payload["toolConfig"] = tool_config
    return payload


# --- Pure response parsing (R41) ---------------------------------------------


def parse_response(payload: Mapping[str, Any]) -> LLMResponse:
    """Turn a ``converse`` response dict into an :class:`LLMResponse` (R41).

    Raises:
        LLMResponseError: the payload is missing its output message, carries no
            content blocks, carries a ``toolUse`` block without a name or an
            input object, or reports a stop reason outside
            :data:`KNOWN_STOP_REASONS`. The message names the *shape* that was
            wrong and never quotes the payload (R42).
    """
    output = payload.get("output")
    message = output.get("message") if isinstance(output, Mapping) else None
    content = message.get("content") if isinstance(message, Mapping) else None
    if not isinstance(message, Mapping):
        raise LLMResponseError(adapter_message(RESPONSE_LABEL, NO_OUTPUT_SUMMARY))
    if not isinstance(content, list) or not content:
        raise LLMResponseError(adapter_message(RESPONSE_LABEL, EMPTY_CONTENT_SUMMARY))

    texts: list[str] = []
    tool_calls: list[ToolCall] = []
    for block in content:
        if not isinstance(block, Mapping):
            continue
        if isinstance(block.get("text"), str):
            texts.append(block["text"])
        elif "toolUse" in block:
            tool_calls.append(_tool_call(block["toolUse"]))
    if not texts and not tool_calls:
        # Only unknown block kinds — a payload this adapter cannot use at all.
        raise LLMResponseError(adapter_message(RESPONSE_LABEL, NO_USABLE_CONTENT_SUMMARY))

    stop_reason = payload.get("stopReason")
    if not isinstance(stop_reason, str) or stop_reason not in KNOWN_STOP_REASONS:
        raise LLMResponseError(adapter_message(RESPONSE_LABEL, UNEXPECTED_STOP_REASON_SUMMARY))

    joined = "\n".join(text for text in texts if text)
    return LLMResponse(
        text=joined or None,
        tool_calls=tool_calls,
        stop_reason=stop_reason,
    )


def _tool_call(block: Any) -> ToolCall:
    """One ``toolUse`` block as a :class:`ToolCall`, or a shape complaint.

    ``input`` is handed on unvalidated, exactly as R1 requires: validating it
    against the stage's model is ``StructuredCaller``'s job, so a wrong-but-
    well-formed payload stays a repairable validation failure (R3, R4) instead
    of becoming an adapter parse error.
    """
    if not isinstance(block, Mapping):
        raise LLMResponseError(adapter_message(RESPONSE_LABEL, MISSING_TOOL_INPUT_SUMMARY))
    name = block.get("name")
    if not isinstance(name, str) or not name:
        raise LLMResponseError(adapter_message(RESPONSE_LABEL, MISSING_TOOL_NAME_SUMMARY))
    tool_input = block.get("input")
    if not isinstance(tool_input, dict):
        raise LLMResponseError(adapter_message(RESPONSE_LABEL, MISSING_TOOL_INPUT_SUMMARY))
    return ToolCall(name=name, input=tool_input)


# --- Pure failure classification (R41, R42) ----------------------------------


def classify_failure(
    *,
    exception_name: str,
    error_code: str | None = None,
    status_code: int | None = None,
) -> LLMError:
    """Map a provider failure's shape onto the R2 taxonomy (R41).

    Takes only plain values so it is testable without botocore. ``error_code``
    selects one of this module's own summaries and is **never** echoed (R42).

    **Where sanitization happens (BUG-10, S32).** ``exception_name`` is used
    two different ways, and only one of them is a leak vector. *Matching* it
    against this module's own frozensets cannot echo anything — set membership
    returns a bool. *Interpolating* it into a message can, so the name is passed
    through :func:`~draftsmith.adapters.safe_label` on the way into
    :func:`~draftsmith.adapters.adapter_message` and nowhere else. Doing it here
    rather than relying on the caller is the point: this function is public and
    it is the one that builds the message, so the R42 guarantee is a property of
    *it*, not of the current call graph.

    Sanitizing *before* matching would be a bug in the other direction: botocore
    has exception classes without the conventional suffix (``ProfileNotFound``),
    so a name-level guard applied too early collapses them to the fallback label
    and silently reclassifies a dead credential problem as a retryable transport
    failure.

    Order matters: identity problems first (retrying cannot help), then
    throttling and server-side failures (retrying can), then any other 4xx as a
    rejected request. Anything unrecognized is treated as transport, which is
    retryable — the honest default when the adapter does not know what happened.
    """
    label = safe_label(exception_name)
    if (
        exception_name in AUTH_EXCEPTION_NAMES
        or (error_code is not None and error_code in AUTH_ERROR_CODES)
        or status_code in (401, 403)
    ):
        return LLMAuthError(adapter_message(label, AUTH_SUMMARY, status=status_code))
    if exception_name in CONFIG_EXCEPTION_NAMES:
        return LLMAuthError(adapter_message(label, NO_REGION_SUMMARY))
    if (
        exception_name in TRANSPORT_EXCEPTION_NAMES
        or (error_code is not None and error_code in TRANSPORT_ERROR_CODES)
        or status_code == 429
        or (status_code is not None and status_code >= 500)
    ):
        return LLMTransportError(adapter_message(label, THROTTLED_SUMMARY, status=status_code))
    if status_code is not None and 400 <= status_code < 500:
        return LLMResponseError(adapter_message(label, REJECTED_SUMMARY, status=status_code))
    return LLMTransportError(adapter_message(label, FAILED_SUMMARY, status=status_code))


def failure_shape(exc: BaseException) -> tuple[str, str | None, int | None]:
    """Read an SDK exception's class name, error code, and HTTP status.

    Duck-typed on ``exc.response``, the mapping every ``botocore.ClientError``
    carries, so no botocore import is needed here or in the tests. Values that
    are not the expected type are dropped rather than coerced.

    The class name is returned *raw*: this is a shape reader, and its only
    consumer classifies on the name before :func:`classify_failure` sanitizes it
    into a message label (BUG-10). Sanitizing here as well would hide
    ``ProfileNotFound`` from classification; sanitizing *only* here would leave
    the public :func:`classify_failure` unguarded.
    """
    name = type(exc).__name__
    response = getattr(exc, "response", None)
    if not isinstance(response, Mapping):
        return name, None, None
    error = response.get("Error")
    code = error.get("Code") if isinstance(error, Mapping) else None
    metadata = response.get("ResponseMetadata")
    status = metadata.get("HTTPStatusCode") if isinstance(metadata, Mapping) else None
    return (
        name,
        code if isinstance(code, str) else None,
        status if isinstance(status, int) and not isinstance(status, bool) else None,
    )


def failure_from_exception(exc: BaseException) -> LLMError:
    """Classify an SDK exception into the R2 taxonomy (R41, R42)."""
    name, code, status = failure_shape(exc)
    return classify_failure(exception_name=name, error_code=code, status_code=status)


# --- The client (R40) --------------------------------------------------------


def _load_boto3() -> Any:
    """Import ``boto3`` on demand (R40).

    Presence is checked with :func:`~draftsmith.adapters.sdk_installed`, which
    does not import, so the "not installed" answer is produced without an
    exception to suppress (A-k1).

    Raises:
        ProviderUnavailableError: the ``[aws]`` extra is not installed. Named
            so R43's startup wiring can say exactly what is missing.
    """
    if not sdk_installed(SDK_NAME):
        raise ProviderUnavailableError(
            f"the bedrock provider needs the '{SDK_NAME}' package: pip install '{SDK_EXTRA}'"
        )
    import boto3

    return boto3


def build_runtime(region: str | None = None) -> Any:
    """Build a ``bedrock-runtime`` client from the standard credential chain.

    No key ever passes through this function: ``region`` is the only argument,
    and it is what the AWS chain itself would read from ``AWS_REGION`` (R40,
    R43). Credentials are resolved here rather than at first request so a
    misconfigured environment fails at startup, not mid-session.

    Raises:
        ProviderUnavailableError: ``boto3`` is not installed.
        LLMAuthError: no credentials resolved, or the session/region is
            unusable. Single line, naming what is missing and nothing else.
    """
    boto3 = _load_boto3()
    # Each failure is captured and raised *after* the handler returns, so the
    # SDK exception is not the raised error's ``__context__`` either (A-k1).
    failure: LLMError | None = None
    session: Any = None
    credentials: Any = None
    try:
        session = boto3.session.Session(region_name=region)
        credentials = session.get_credentials()
    except Exception as exc:
        failure = failure_from_exception(exc)
    if failure is not None:
        raise failure
    if credentials is None:
        raise LLMAuthError(adapter_message(SERVICE_NAME, NO_CREDENTIALS_SUMMARY))

    runtime: Any = None
    try:
        runtime = session.client(SERVICE_NAME)
    except Exception as exc:
        failure = failure_from_exception(exc)
    if failure is not None:
        raise failure
    return runtime


class BedrockClient:
    """An :class:`~draftsmith.llm.client.LLMClient` over Bedrock ``converse`` (R40).

    Satisfies the protocol structurally; no provider type appears in its
    signatures (R1). ``runtime`` is injectable so the shell is exercisable with
    a stub, but the production path builds it from the IAM chain.
    """

    def __init__(
        self,
        model_id: str,
        *,
        region: str | None = None,
        runtime: Any | None = None,
    ) -> None:
        self.model_id = model_id
        self.region = region
        self._runtime = runtime if runtime is not None else build_runtime(region)

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Run one ``converse`` call.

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
            raw = self._runtime.converse(**payload)
        except Exception as exc:
            failure = failure_from_exception(exc)
        if failure is not None:
            # Raised outside the handler: nothing of the provider's exception —
            # not even ``__context__`` — is reachable from what we raise (A-k1).
            raise failure
        if not isinstance(raw, Mapping):
            raise LLMResponseError(adapter_message(RESPONSE_LABEL, NOT_A_MAPPING_SUMMARY))
        return parse_response(raw)


def create_client(model_id: str, region: str | None = None) -> BedrockClient:
    """The factory R43's startup wiring calls (R40, R43).

    Fails here — at startup — rather than at the first request, with a sanitized
    one-line error naming the missing SDK, credentials, or region.
    """
    return BedrockClient(model_id, region=region)
