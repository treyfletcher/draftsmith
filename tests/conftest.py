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
from draftsmith.llm.fixture import tool_response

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
# `TurnLike` predates R9's real InterviewTurn (increment 1a) and is kept as the
# LLM-layer's model-validator stand-in so those tests stay independent of the
# domain models; R9 itself is tested against the real `InterviewTurn`.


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


# --- Engine / stage helpers (increment 1b, R7-R16) ----------------------------


#: Sentinel meaning "omit this key entirely" (distinct from an explicit null).
OMIT = object()


def interview_payload(
    question: str | None = "What are you building?",
    complete: bool = False,
    notes: list[str] | None = None,
    assumptions: list[str] | None = None,
    region: Any = OMIT,
) -> dict[str, Any]:
    """An InterviewTurn payload; `region` omitted entirely unless supplied."""
    payload: dict[str, Any] = {
        "notes": notes if notes is not None else [],
        "assumptions": assumptions if assumptions is not None else [],
        "question": question,
        "complete": complete,
    }
    if region is not OMIT:
        payload["region"] = region
    return payload


def interview_response(**kwargs: Any) -> LLMResponse:
    """A scripted InterviewTurn tool call."""
    from draftsmith.core.models import InterviewTurn

    return tool_response(InterviewTurn, interview_payload(**kwargs))


def candidate_payload(count: int = 2) -> dict[str, Any]:
    return {
        "options": [
            {
                "id": f"option_{index}",
                "title": f"Option {index}",
                "summary": f"Summary {index}",
                "tradeoffs": [f"tradeoff {index}"],
            }
            for index in range(count)
        ]
    }


def candidates_response(count: int = 2) -> LLMResponse:
    from draftsmith.core.models import CandidateSet

    return tool_response(CandidateSet, candidate_payload(count))


def selection_response(candidate_id: str = "option_0", rationale: str = "Best fit.") -> LLMResponse:
    from draftsmith.core.models import Selection

    return tool_response(Selection, {"candidate_id": candidate_id, "rationale": rationale})


def pillar_payload() -> dict[str, Any]:
    return {"notes": "reviewed", "risks": []}


def design_payload(
    components: list[dict[str, Any]] | None = None,
    region: str = "us-east-1",
) -> dict[str, Any]:
    return {
        "title": "Three-tier web app",
        "overview": "An overview.",
        "region": region,
        "components": components
        if components is not None
        else [
            {
                "kind": "ec2_instance",
                "name": "web",
                "summary": "web tier",
                "instance_type": "t3.micro",
                "count": 2,
            }
        ],
        "well_architected": {
            pillar: pillar_payload()
            for pillar in (
                "operational_excellence",
                "security",
                "reliability",
                "performance_efficiency",
                "cost_optimization",
            )
        },
    }


def design_response(**kwargs: Any) -> LLMResponse:
    from draftsmith.core.models import FinalDesign

    return tool_response(FinalDesign, design_payload(**kwargs))


def build_engine(script: list[Any], vocabulary: Any | None = None) -> tuple[Any, Any]:
    """An Engine over a FixtureLLMClient script; returns (engine, client)."""
    from draftsmith.core.engine import Engine
    from draftsmith.llm.fixture import FixtureLLMClient
    from draftsmith.stages.provider import DefaultStageProvider

    client = FixtureLLMClient(list(script))
    provider = (
        DefaultStageProvider(vocabulary=vocabulary)
        if vocabulary is not None
        else DefaultStageProvider()
    )
    return Engine(client, provider), client


def reach_selection(extra_script: list[Any] | None = None) -> tuple[Any, Any, Any]:
    """Drive a session to SELECTION in two LLM calls; returns (engine, client, session)."""
    script = [
        interview_response(question=None, complete=True, notes=["needs HA"]),
        candidates_response(),
        *(extra_script or []),
    ]
    engine, client = build_engine(script)
    return engine, client, engine.start_session("session-1")
