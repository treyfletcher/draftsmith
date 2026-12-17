"""R16 (pinned): commit-on-success.

A StageError at any point must leave the session handed to the engine exactly
as it was — stage, transcript, accumulated requirements, counters, stored
models — so the identical request can be retried. Asserted by deep byte
comparison of `model_dump_json()` before and after an injected failure at every
stage, plus a successful replay afterwards.
"""

from __future__ import annotations

from typing import Any

import pytest

from draftsmith.core.errors import StageError
from draftsmith.core.models import Session, StageId
from draftsmith.llm.client import LLMAuthError, LLMTransportError

from .conftest import (
    build_engine,
    candidates_response,
    design_payload,
    design_response,
    interview_response,
    selection_response,
)

INVALID_INTERVIEW = {"notes": [], "assumptions": [], "question": None, "complete": False}


def invalid_interview() -> Any:
    from draftsmith.core.models import InterviewTurn
    from draftsmith.llm.fixture import tool_response

    return tool_response(InterviewTurn, INVALID_INTERVIEW)


def invalid_candidates() -> Any:
    from draftsmith.core.models import CandidateSet
    from draftsmith.llm.fixture import tool_response

    return tool_response(CandidateSet, {"options": []})


def invalid_selection() -> Any:
    return selection_response(candidate_id="not_the_choice")


def invalid_design() -> Any:
    from draftsmith.core.models import FinalDesign
    from draftsmith.llm.fixture import tool_response

    return tool_response(FinalDesign, design_payload(components=[]))


class TestNoMutationOnSuccess:
    def test_r16_submit_message_returns_a_new_session(self) -> None:
        engine, _client = build_engine(
            [interview_response(question="Q1?"), interview_response(question="Q2?")]
        )
        first = engine.start_session("s")
        before = first.model_dump_json()
        second = engine.submit_message(first, "answer")
        assert second is not first
        assert first.model_dump_json() == before

    def test_r16_select_candidate_returns_a_new_session(self) -> None:
        engine, _client = build_engine(
            [
                interview_response(question=None, complete=True),
                candidates_response(),
                selection_response(),
                design_response(),
            ]
        )
        session = engine.start_session("s")
        before = session.model_dump_json()
        result = engine.select_candidate(session, "option_0")
        assert result is not session
        assert session.model_dump_json() == before
        assert session.stage is StageId.SELECTION
        assert result.stage is StageId.COMPLETE

    def test_r16_nested_models_are_deep_copied(self) -> None:
        engine, _client = build_engine(
            [
                interview_response(question="Q1?", notes=["first"]),
                interview_response(question="Q2?", notes=["second"]),
            ]
        )
        first = engine.start_session("s")
        second = engine.submit_message(first, "answer")
        assert first.requirements is not second.requirements
        assert first.requirements.notes == ["first"]
        assert second.requirements.notes == ["first", "second"]
        second.requirements.notes.append("mutation")
        assert first.requirements.notes == ["first"]

    def test_r16_transcript_lists_are_independent(self) -> None:
        engine, _client = build_engine(
            [interview_response(question="Q1?"), interview_response(question="Q2?")]
        )
        first = engine.start_session("s")
        second = engine.submit_message(first, "answer")
        assert first.transcript is not second.transcript
        assert len(first.transcript) == 1
        assert len(second.transcript) == 3


class TestRollbackOnFailure:
    @pytest.mark.parametrize(
        ("failure", "label"),
        [
            (lambda: LLMTransportError("upstream down"), "transport"),
            (lambda: LLMAuthError("no credentials"), "auth"),
            (invalid_interview, "validation"),
        ],
    )
    def test_r16_interview_failure_leaves_the_session_byte_identical(
        self, failure: Any, label: str
    ) -> None:
        entry = failure()
        engine, _client = build_engine(
            [
                interview_response(question="Q1?", notes=["kept"], region="us-east-1"),
                entry,
                entry,  # the repair attempt fails too (validation case)
            ]
        )
        session = engine.start_session("s")
        before = session.model_dump_json()
        with pytest.raises(StageError):
            engine.submit_message(session, "an answer")
        assert session.model_dump_json() == before

    def test_r16_mid_chain_candidates_failure_rolls_back_the_interview_turn(self) -> None:
        """The interview completion is rolled back too: the whole request is
        atomic (A2/R37), so a retry replays the interview turn as well."""
        engine, _client = build_engine(
            [
                interview_response(question="Q1?", notes=["turn one"]),
                interview_response(question=None, complete=True, notes=["turn two"]),
                LLMTransportError("candidates stage down"),
            ]
        )
        session = engine.start_session("s")
        before = session.model_dump_json()
        with pytest.raises(StageError) as excinfo:
            engine.submit_message(session, "an answer")
        assert excinfo.value.stage == "CANDIDATES"
        assert session.model_dump_json() == before
        assert session.stage is StageId.INTERVIEW
        assert session.requirements.notes == ["turn one"]
        assert session.interview_turns == 1
        assert session.candidates is None

    @pytest.mark.parametrize(
        ("failure_factory", "expected_stage"),
        [
            (lambda: [invalid_selection(), invalid_selection()], "SELECTION"),
            (lambda: [LLMTransportError("down")], "SELECTION"),
            (lambda: [selection_response(), invalid_design(), invalid_design()], "DESIGN"),
            (lambda: [selection_response(), LLMTransportError("down")], "DESIGN"),
        ],
    )
    def test_r16_selection_and_design_failures_roll_back(
        self, failure_factory: Any, expected_stage: str
    ) -> None:
        engine, _client = build_engine(
            [
                interview_response(question=None, complete=True, notes=["kept"]),
                candidates_response(),
                *failure_factory(),
            ]
        )
        session = engine.start_session("s")
        before = session.model_dump_json()
        with pytest.raises(StageError) as excinfo:
            engine.select_candidate(session, "option_0")
        assert excinfo.value.stage == expected_stage
        assert session.model_dump_json() == before
        assert session.stage is StageId.SELECTION
        assert session.selection is None
        assert session.design is None

    def test_r16_design_failure_does_not_leave_a_partial_selection(self) -> None:
        """The SELECTION stage succeeded inside the same request; its result
        must not survive the DESIGN failure."""
        engine, _client = build_engine(
            [
                interview_response(question=None, complete=True),
                candidates_response(),
                selection_response(),
                invalid_design(),
                invalid_design(),
            ]
        )
        session = engine.start_session("s")
        with pytest.raises(StageError):
            engine.select_candidate(session, "option_0")
        assert session.selection is None
        assert session.stage is StageId.SELECTION

    def test_r16_start_session_failure_stores_nothing(self) -> None:
        """A3/R34: a failed opening turn means there is no session at all."""
        engine, client = build_engine([LLMTransportError("down")])
        with pytest.raises(StageError):
            engine.start_session("s")
        assert len(client.calls) == 1

    def test_r16_no_partial_accumulation_from_the_failing_turn(self) -> None:
        engine, _client = build_engine(
            [
                interview_response(question="Q1?", notes=["kept"], assumptions=["kept too"]),
                invalid_interview(),
                invalid_interview(),
            ]
        )
        session = engine.start_session("s")
        with pytest.raises(StageError):
            engine.submit_message(session, "an answer")
        assert session.requirements.notes == ["kept"]
        assert session.requirements.assumptions == ["kept too"]
        assert session.interview_turns == 1
        assert [m.role for m in session.transcript] == ["assistant"]

    def test_r16_failed_region_update_is_rolled_back(self) -> None:
        engine, _client = build_engine(
            [
                interview_response(question="Q1?", region="us-east-1"),
                interview_response(question="Q2?", region="eu-west-1"),
                LLMTransportError("down"),
            ]
        )
        session = engine.start_session("s")
        session = engine.submit_message(session, "answer one")
        assert session.requirements.region == "eu-west-1"
        before = session.model_dump_json()
        with pytest.raises(StageError):
            engine.submit_message(session, "answer two")
        assert session.model_dump_json() == before
        assert session.requirements.region == "eu-west-1"


class TestRetryAfterFailure:
    def test_ac2_identical_request_replays_successfully(self) -> None:
        """The engine half of AC2: after a StageError, re-sending the same
        request against a now-working script succeeds."""
        engine, client = build_engine(
            [
                interview_response(question="Q1?", notes=["turn one"]),
                interview_response(question=None, complete=True, notes=["turn two"]),
                LLMTransportError("candidates down"),
                # the identical request replays the whole chain (A2)
                interview_response(question=None, complete=True, notes=["turn two"]),
                candidates_response(),
            ]
        )
        session = engine.start_session("s")
        with pytest.raises(StageError):
            engine.submit_message(session, "an answer")

        result = engine.submit_message(session, "an answer")
        assert result.stage is StageId.SELECTION
        assert result.requirements.notes == ["turn one", "turn two"]
        assert result.interview_turns == 2
        assert len(client.calls) == 5

    def test_ac2_retry_after_a_selection_failure(self) -> None:
        engine, _client = build_engine(
            [
                interview_response(question=None, complete=True),
                candidates_response(),
                LLMTransportError("down"),
                selection_response(),
                design_response(),
            ]
        )
        session = engine.start_session("s")
        with pytest.raises(StageError):
            engine.select_candidate(session, "option_0")
        result = engine.select_candidate(session, "option_0")
        assert result.stage is StageId.COMPLETE
        assert result.design is not None

    def test_r16_multiple_failures_leave_the_session_stable(self) -> None:
        engine, _client = build_engine(
            [
                interview_response(question="Q1?", notes=["kept"]),
                LLMTransportError("down"),
                LLMTransportError("down again"),
                interview_response(question="Q2?", notes=["later"]),
            ]
        )
        session = engine.start_session("s")
        before = session.model_dump_json()
        for _ in range(2):
            with pytest.raises(StageError):
                engine.submit_message(session, "an answer")
            assert session.model_dump_json() == before
        result = engine.submit_message(session, "an answer")
        assert result.requirements.notes == ["kept", "later"]


class TestSessionEquality:
    def test_r16_dump_comparison_detects_any_field_change(self) -> None:
        """Guard for the rollback assertions: `model_dump_json()` really does
        change when any part of the session changes."""
        session = Session(session_id="s")
        baseline = session.model_dump_json()
        for mutate in (
            lambda s: s.transcript.append(s.transcript[0] if s.transcript else None),
            lambda s: s.requirements.notes.append("n"),
            lambda s: setattr(s, "interview_turns", 3),
            lambda s: setattr(s, "stage", StageId.CANDIDATES),
        ):
            fresh = Session(session_id="s")
            try:
                mutate(fresh)
            except (IndexError, TypeError):  # pragma: no cover - first lambda on empty
                continue
            assert fresh.model_dump_json() != baseline
