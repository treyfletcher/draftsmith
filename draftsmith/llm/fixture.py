"""``FixtureLLMClient`` — a deterministic offline :class:`LLMClient` (R6).

Production test infrastructure in the style of spend-sentinel's
``FixturePricingClient``: construct it with an ordered script of canned
responses and/or errors, and it returns (or raises) them in sequence while
recording every request for assertions. The whole suite — unit tests, the eval
harness, and the end-to-end web flow — runs offline through this client with
all credentials unset (R45).

Scripts stay readable because :func:`tool_response` builds a valid one-tool-call
response from an output model plus a payload dict in one line::

    FixtureLLMClient([
        tool_response(InterviewTurn, {"notes": ["needs HA"], "question": "Traffic?",
                                      "complete": False}),
        tool_response(InterviewTurn, {"notes": [], "question": None, "complete": True}),
    ])

Payloads are deliberately *not* validated on the way in, so a scenario can
script an invalid payload to exercise the R4 repair path.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from pydantic import BaseModel

from draftsmith.llm.client import LLMError, LLMRequest, LLMResponse, ToolCall
from draftsmith.llm.structured import tool_name_for


def tool_response(
    output_model: type[BaseModel] | BaseModel,
    payload: Mapping[str, Any] | None = None,
    *,
    tool_name: str | None = None,
    text: str | None = None,
    stop_reason: str = "tool_use",
) -> LLMResponse:
    """Build a single-tool-call :class:`LLMResponse` for a scripted turn (R6).

    ``output_model`` may be the model class (with ``payload``) or a model
    instance (whose ``model_dump`` becomes the payload). The tool name is
    derived from the model exactly as :class:`~draftsmith.llm.structured.
    StructuredCaller` derives it, unless ``tool_name`` overrides it — useful for
    scripting a wrong-name response.
    """
    if isinstance(output_model, BaseModel):
        model_type: type[BaseModel] = type(output_model)
        data: dict[str, Any] = (
            dict(payload) if payload is not None else output_model.model_dump(mode="json")
        )
    else:
        model_type = output_model
        data = dict(payload or {})
    name = tool_name if tool_name is not None else tool_name_for(model_type)
    return LLMResponse(
        text=text,
        tool_calls=[ToolCall(name=name, input=data)],
        stop_reason=stop_reason,
    )


class FixtureLLMClient:
    """An offline LLMClient driven by an ordered script; satisfies the protocol.

    Script entries are returned in order; an entry that is an
    :class:`~draftsmith.llm.client.LLMError` instance is raised instead. Running
    off the end of the script raises :class:`AssertionError` — that is a test
    bug (the scenario asked for more calls than it scripted), never product
    behavior (R6).
    """

    def __init__(
        self,
        script: list[LLMResponse | LLMError] | None = None,
        on_call: Callable[[LLMRequest], None] | None = None,
    ) -> None:
        self._script: list[LLMResponse | LLMError] = list(script or [])
        self._on_call = on_call
        #: Every request received, in order, for assertions.
        self.calls: list[LLMRequest] = []

    def add(self, entry: LLMResponse | LLMError) -> None:
        """Append one entry to the end of the script."""
        self._script.append(entry)

    @property
    def remaining(self) -> int:
        """How many scripted entries have not been consumed yet."""
        return len(self._script) - len(self.calls)

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Return (or raise) the next scripted entry, recording the request."""
        index = len(self.calls)
        self.calls.append(request)
        if self._on_call is not None:
            self._on_call(request)
        if index >= len(self._script):
            raise AssertionError(
                f"FixtureLLMClient script exhausted: call {index + 1} requested, "
                f"{len(self._script)} scripted"
            )
        entry = self._script[index]
        if isinstance(entry, LLMError):
            raise entry
        return entry
