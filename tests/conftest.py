"""Shared fixtures and helpers for the draftsmith test suite.

Conventions (mirroring the spend-sentinel suite): every test is offline and
deterministic, credentials are scrubbed for the whole session (R45), and the
only LLM transport is :class:`~draftsmith.llm.fixture.FixtureLLMClient`.
"""

from __future__ import annotations

import os
from typing import Any

import pytest
from pydantic import BaseModel, Field, model_validator

from draftsmith.llm.client import LLMResponse, ToolCall

#: R45: the suite must pass with every provider credential unset.
CREDENTIAL_ENV_VARS = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_DEFAULT_REGION",
    "AWS_REGION",
    "AWS_PROFILE",
    "ANTHROPIC_API_KEY",
)


@pytest.fixture(autouse=True, scope="session")
def _no_credentials() -> Any:
    """Scrub provider credentials for the entire session (mirrors CI's env -u)."""
    saved = {var: os.environ.pop(var) for var in CREDENTIAL_ENV_VARS if var in os.environ}
    try:
        yield
    finally:
        os.environ.update(saved)


# --- Sample output models -----------------------------------------------------
#
# R9's InterviewTurn lands with the next increment; these stand in for it so the
# R3-R5 mechanics (including a model-level XOR validator, A-d3) are exercisable
# today with the same shapes.


class Echo(BaseModel):
    """Return the echo payload."""

    value: str
    count: int = 1


class TurnLike(BaseModel):
    """A stand-in for R9's InterviewTurn: XOR between question and complete."""

    notes: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    question: str | None = None
    complete: bool = False

    @model_validator(mode="after")
    def _xor(self) -> TurnLike:
        if self.complete and self.question is not None:
            raise ValueError("a completed turn must not carry a question")
        if not self.complete and not (self.question or "").strip():
            raise ValueError("an unfinished turn needs a non-empty question")
        return self


class Multi(BaseModel):
    """Three required fields, so one payload yields three ordered problems."""

    alpha: int
    beta: int
    gamma: int


def raw_response(
    tool_calls: list[tuple[str, dict[str, Any]]] | None = None,
    text: str | None = None,
    stop_reason: str | None = "tool_use",
) -> LLMResponse:
    """Build an LLMResponse from (name, input) pairs, bypassing tool_response."""
    return LLMResponse(
        text=text,
        tool_calls=[ToolCall(name=name, input=payload) for name, payload in (tool_calls or [])],
        stop_reason=stop_reason,
    )


def last_user_message(client: Any, call_index: int = -1) -> str:
    """The content of the last user turn in a recorded request."""
    messages = client.calls[call_index].messages
    user_turns = [m for m in messages if m.role == "user"]
    assert user_turns, "recorded request carries no user message"
    return user_turns[-1].content


def normalize_ws(text: str) -> str:
    """Collapse all whitespace runs to single spaces (A-d2 allows wrapping)."""
    return " ".join(text.split())
