"""Structured tool-call calling with exactly one repair retry (R3-R5).

:class:`StructuredCaller` is the only place in draftsmith that turns a free-form
model response into a validated pydantic object. It builds a tool spec from the
output model's JSON schema, forces that tool, and accepts a response only when
it carries exactly one tool call of the right name whose input validates (R3).
The first validation failure buys exactly one repair attempt built from the R4
template; a second failure — or any client error — fails closed as
:class:`StageError` (R5).

``StageError`` is defined here rather than in ``core/errors.py`` so that the
``llm`` subpackage keeps importing nothing else from draftsmith (R44); it is
re-exported from :mod:`draftsmith.core.errors`, which is the import path the
rest of the package and the spec use. Same class object either way.

:class:`StructuredCaller` holds no session state and mutates none: commit
semantics belong to the engine (R16) and the web layer (R37).
"""

from __future__ import annotations

import json
import re
from typing import TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from draftsmith.llm.client import (
    DEFAULT_MAX_TOKENS,
    LLMAuthError,
    LLMClient,
    LLMError,
    LLMRequest,
    LLMResponse,
    Message,
    ToolSpec,
    single_line,
)

ModelT = TypeVar("ModelT", bound=BaseModel)

#: Longest single-line ``StageError`` detail; longer details are elided so the
#: HTTP layer's message stays one readable line (R36).
MAX_DETAIL_CHARS = 400

_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


class StageError(Exception):
    """A stage failed and nothing was committed (R5).

    ``detail`` is a sanitized single line: it names schema locations and error
    kinds, never LLM payload content (R36). ``retryable`` tells the caller
    whether repeating the identical request could succeed.
    """

    def __init__(self, stage: str, detail: str, retryable: bool) -> None:
        self.stage = stage
        self.detail = detail
        self.retryable = retryable
        super().__init__(f"{stage}: {detail}")


class RequestParts(BaseModel):
    """The caller-supplied half of an :class:`~draftsmith.llm.client.LLMRequest`.

    A stage supplies the prompt and transcript; :class:`StructuredCaller`
    supplies the tool spec, ``tool_choice``, and repair turns (R3, R4).
    """

    model_config = ConfigDict(frozen=True)

    system: str
    messages: list[Message] = Field(default_factory=list)
    max_tokens: int = DEFAULT_MAX_TOKENS


def tool_name_for(output_model: type[BaseModel]) -> str:
    """The tool name for an output model: its class name in snake_case.

    ``InterviewTurn`` -> ``interview_turn``. Deterministic, so prompts, fixture
    scripts, and assertions all derive the same name from the model alone.
    """
    return _CAMEL_BOUNDARY.sub("_", output_model.__name__).lower()


def tool_spec_for(output_model: type[BaseModel]) -> ToolSpec:
    """Build the forced tool spec from ``output_model.model_json_schema()`` (R3)."""
    schema = output_model.model_json_schema()
    description = str(schema.get("description") or "").strip()
    name = tool_name_for(output_model)
    return ToolSpec(
        name=name,
        description=description or f"Return the {name} payload.",
        input_schema=schema,
    )


class StructuredCaller:
    """Runs one stage's structured call, with a per-call single repair budget.

    The instance is stateless and reusable across turns; ``stage`` only labels
    the :class:`StageError` raised on failure. It is typed ``str`` so the
    engine's ``StageId`` (a string enum, R7) can be passed directly without the
    ``llm`` subpackage importing ``core`` (R44).
    """

    def __init__(self, stage: str) -> None:
        self.stage = stage

    def call(
        self,
        client: LLMClient,
        request_parts: RequestParts,
        output_model: type[ModelT],
    ) -> ModelT:
        """Call ``client`` and return a validated ``output_model`` instance.

        Makes at most two provider calls: the initial one and, only when the
        first response fails validation, one repair attempt (R4). Client errors
        abort immediately without spending the repair budget (A9).

        Raises:
            StageError: validation failed twice (``retryable=True``), or the
                client raised — transport/response errors wrap as
                ``retryable=True`` and auth errors as ``retryable=False`` (R5).
        """
        spec = tool_spec_for(output_model)
        messages = list(request_parts.messages)

        for attempt in (1, 2):
            response = self._complete(client, request_parts, messages, spec)
            try:
                return self._validate(response, spec, output_model)
            except _ValidationFailure as failure:
                if attempt == 2:
                    raise StageError(
                        self.stage,
                        _sanitize(
                            f"{spec.name} payload still invalid after one repair "
                            f"attempt: {'; '.join(failure.problems)}"
                        ),
                        retryable=True,
                    ) from None
                messages = [
                    *messages,
                    Message(role="assistant", content=_assistant_echo(response)),
                    Message(role="user", content=repair_prompt(spec.name, failure.problems)),
                ]

        raise AssertionError("unreachable: the attempt loop always returns or raises")

    def _complete(
        self,
        client: LLMClient,
        request_parts: RequestParts,
        messages: list[Message],
        spec: ToolSpec,
    ) -> LLMResponse:
        """One provider call, with R5's error wrapping."""
        request = LLMRequest(
            system=request_parts.system,
            messages=messages,
            tools=[spec],
            tool_choice=spec.name,
            max_tokens=request_parts.max_tokens,
        )
        try:
            return client.complete(request)
        except LLMError as exc:
            retryable = False if isinstance(exc, LLMAuthError) else exc.retryable
            raise StageError(
                self.stage,
                _sanitize(f"{type(exc).__name__}: {exc}"),
                retryable=retryable,
            ) from None

    def _validate(
        self, response: LLMResponse, spec: ToolSpec, output_model: type[ModelT]
    ) -> ModelT:
        """Require exactly one matching tool call whose input validates (R3)."""
        matching = [call for call in response.tool_calls if call.name == spec.name]
        if len(response.tool_calls) != 1 or len(matching) != 1:
            raise _ValidationFailure([f"expected exactly one {spec.name} tool call"])
        try:
            return output_model.model_validate(matching[0].input)
        except ValidationError as exc:
            raise _ValidationFailure(_problem_lines(exc)) from None


def repair_prompt(tool_name: str, problems: list[str]) -> str:
    """The R4 repair user turn (pinned content; whitespace may vary).

    Every interpolated part is flattened here as well as at its source, so the
    template's shape — one ``- `` bullet per problem, one ``Problems:`` header
    — holds for any caller, present or future (BUG-2).
    """
    problem_block = "\n".join(f"- {single_line(problem)}" for problem in problems)
    return (
        f"Your previous response did not produce a valid {tool_name} tool call.\n"
        f"Problems:\n"
        f"{problem_block}\n"
        f"Call the {tool_name} tool again with a corrected payload that satisfies "
        f"its input schema. Do not include any other content."
    )


class _ValidationFailure(Exception):
    """Internal control flow: this response is not a valid tool call."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def _problem_lines(exc: ValidationError) -> list[str]:
    """One ``<dotted.loc>: <msg>`` line per pydantic error (R4).

    Input values are excluded, so a hostile payload cannot ride into the repair
    prompt or, via ``StageError``, into an HTTP response (R36). Each line is
    additionally flattened (BUG-2): a validator ``msg`` is free text, and a
    newline in it would forge extra ``- `` bullets and a second ``Problems:``
    header inside the very prompt asking the model to correct itself — prompt
    injection into our own repair loop, and a break of R4's pinned shape.
    """
    lines: list[str] = []
    for error in exc.errors(include_input=False, include_url=False):
        location = single_line(".".join(str(part) for part in error["loc"])) or "<root>"
        lines.append(single_line(f"{location}: {error['msg']}"))
    return lines or ["payload failed schema validation"]


def _assistant_echo(response: LLMResponse) -> str:
    """The failing assistant turn replayed to the model before the repair ask (R4).

    The tool-call rendering is defensive (BUG-3): ``input`` is raw provider data
    (R1), so a deeply nested or otherwise unserializable payload must degrade to
    a placeholder rather than raise out of :meth:`StructuredCaller.call` — R5
    requires every failure on this path to fail closed as ``StageError``, and
    the engine's rollback (R16) is written around that type.
    """
    if response.text and response.text.strip():
        return response.text
    if response.tool_calls:
        try:
            return json.dumps(
                [{"name": call.name, "input": call.input} for call in response.tool_calls],
                sort_keys=True,
            )
        except (RecursionError, TypeError, ValueError):
            return "(unrenderable tool call)"
    return "(no content)"


def _sanitize(detail: str) -> str:
    """Collapse a detail to one printable, length-capped line (R36, R42).

    Shares :func:`~draftsmith.llm.client.single_line`'s flattening table with
    the R2 error taxonomy, so there is exactly one definition of "single line".
    """
    flattened = single_line(detail)
    if len(flattened) > MAX_DETAIL_CHARS:
        flattened = flattened[: MAX_DETAIL_CHARS - 3] + "..."
    return flattened
