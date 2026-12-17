"""The provider-agnostic LLM contract and error taxonomy (R1, R2).

Every model here is a frozen pydantic model and every signature is expressed in
terms of them: no provider SDK type appears anywhere in this module (R1), so
Bedrock, the Anthropic API, and the offline :class:`~draftsmith.llm.fixture.
FixtureLLMClient` are interchangeable behind :class:`LLMClient`.

Adapters may raise only the exceptions defined here from ``complete`` (R2), and
their messages are single lines that never echo payloads, prompts, headers, or
credential material (R42).
"""

from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

#: Default completion budget when a caller does not specify one.
DEFAULT_MAX_TOKENS = 4096


def single_line(text: str) -> str:
    """Collapse ``text`` to one line by replacing non-printable characters.

    The single definition of the flattening table used by both R2's error
    messages and :func:`~draftsmith.llm.structured._sanitize`'s ``StageError``
    details, so provider text can never introduce a line break — ``\\n``,
    ``\\r``, NEL, and the Unicode separators all count as non-printable.
    """
    return "".join(char if char.isprintable() else " " for char in text)


class Message(BaseModel):
    """One conversation turn (R1)."""

    model_config = ConfigDict(frozen=True)

    role: Literal["user", "assistant"]
    content: str


class ToolSpec(BaseModel):
    """A tool the model may call, described by a JSON schema (R1)."""

    model_config = ConfigDict(frozen=True)

    name: str
    description: str
    input_schema: dict[str, Any]


class LLMRequest(BaseModel):
    """One completion request (R1).

    ``tool_choice`` names the single tool the provider must call; adapters
    translate it into their own forced-tool-use encoding.
    """

    model_config = ConfigDict(frozen=True)

    system: str
    messages: list[Message]
    tools: list[ToolSpec] = Field(default_factory=list)
    tool_choice: str
    max_tokens: int = DEFAULT_MAX_TOKENS


class ToolCall(BaseModel):
    """A tool invocation returned by the model: the name plus its raw input (R1).

    ``input`` is deliberately unvalidated here — validating it against a
    caller-supplied model is :class:`~draftsmith.llm.structured.StructuredCaller`'s
    job (R3), so a malformed payload becomes a repairable validation failure
    rather than a parse crash in the adapter.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    input: dict[str, Any]


class LLMResponse(BaseModel):
    """One completion response (R1)."""

    model_config = ConfigDict(frozen=True)

    text: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    stop_reason: str | None = None


class LLMClient(Protocol):
    """The single method every provider adapter and fixture implements (R1)."""

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Run one completion.

        Raises:
            LLMError: only the subclasses defined in this module (R2).
        """
        ...


class LLMError(Exception):
    """Base class for every error an :class:`LLMClient` may raise (R2).

    Messages are single lines: the taxonomy enforces it here (BUG-1) rather
    than trusting each adapter, because provider text — the most likely source
    of a multi-line message (R42) — is exactly what adapters interpolate.
    ``retryable`` says whether repeating the identical request could plausibly
    succeed; it is carried through to ``StageError`` and, at the HTTP layer, to
    the client (R36).
    """

    retryable: bool = False

    def __init__(self, message: str) -> None:
        flattened = single_line(message)
        super().__init__(flattened)
        self.message = flattened


class LLMTransportError(LLMError):
    """Network failure, timeout, HTTP 5xx, or throttling (R2)."""

    retryable = True


class LLMAuthError(LLMError):
    """Missing or invalid credentials (R2). Retrying will not help."""

    retryable = False


class LLMResponseError(LLMError):
    """The provider returned a payload the adapter cannot parse (R2)."""

    retryable = True
