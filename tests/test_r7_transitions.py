"""R7: the closed stage enum and the legal-transition set.

The exhaustive 5x5 transition matrix, and the pinned type distinction: an
illegal transition is a programming error (IllegalTransitionError), never a
StageError, so it can never be mapped to a retryable 502 (R36).
"""

from __future__ import annotations

import itertools

import pytest

from draftsmith.core.engine import (
    LEGAL_TRANSITIONS,
    IllegalTransitionError,
    UnknownCandidateError,
    WrongStageError,
)
from draftsmith.core.errors import StageError
from draftsmith.core.models import Session, StageId

from .conftest import build_engine, candidates_response, interview_response

ALL_STAGES = tuple(StageId)
EXPECTED_LEGAL = {
    (StageId.INTERVIEW, StageId.CANDIDATES),
    (StageId.CANDIDATES, StageId.SELECTION),
    (StageId.SELECTION, StageId.DESIGN),
    (StageId.DESIGN, StageId.COMPLETE),
}


class TestStageEnum:
    def test_r7_stage_ids_are_exactly_the_pinned_five(self) -> None:
        assert [stage.value for stage in ALL_STAGES] == [
            "INTERVIEW",
            "CANDIDATES",
            "SELECTION",
            "DESIGN",
            "COMPLETE",
        ]

    def test_r7_stage_id_is_a_closed_string_enum(self) -> None:
        assert StageId.INTERVIEW == "INTERVIEW"
        assert isinstance(StageId.DESIGN, str)
        with pytest.raises(ValueError):
            StageId("PLANNING")

    def test_r7_session_defaults_to_interview(self) -> None:
        assert Session(session_id="s").stage is StageId.INTERVIEW


class TestTransitionSet:
    def test_r7_legal_transitions_are_exactly_the_four_pinned_pairs(self) -> None:
        assert set(LEGAL_TRANSITIONS) == EXPECTED_LEGAL

    @pytest.mark.parametrize(
        ("source", "target"), sorted(itertools.product(ALL_STAGES, ALL_STAGES))
    )
    def test_r7_exhaustive_transition_matrix(self, source: StageId, target: StageId) -> None:
        """Every one of the 25 ordered pairs: legal exactly when pinned."""
        engine, _client = build_engine([])
        session = Session(session_id="s", stage=source)
        legal = (source, target) in EXPECTED_LEGAL
        if legal:
            engine._transition(session, target)
            assert session.stage is target
        else:
            with pytest.raises(IllegalTransitionError):
                engine._transition(session, target)
            assert session.stage is source  # unchanged on refusal

    @pytest.mark.parametrize("stage", ALL_STAGES)
    def test_r7_self_transitions_are_illegal(self, stage: StageId) -> None:
        engine, _client = build_engine([])
        with pytest.raises(IllegalTransitionError):
            engine._transition(Session(session_id="s", stage=stage), stage)

    @pytest.mark.parametrize("stage", ALL_STAGES)
    def test_r7_backwards_transitions_are_illegal(self, stage: StageId) -> None:
        engine, _client = build_engine([])
        for source, target in EXPECTED_LEGAL:
            if target is not stage:
                continue
            with pytest.raises(IllegalTransitionError):
                engine._transition(Session(session_id="s", stage=target), source)

    def test_r7_complete_is_terminal(self) -> None:
        assert not any(source is StageId.COMPLETE for source, _ in LEGAL_TRANSITIONS)


class TestErrorTypeDistinction:
    """R7 pins that an illegal transition is a *programming error*, not a
    StageError — the web layer maps StageError to a retryable 502 (R36), which
    must never happen for a state-machine bug."""

    def test_r7_illegal_transition_error_is_not_a_stage_error(self) -> None:
        assert not issubclass(IllegalTransitionError, StageError)
        assert not issubclass(StageError, IllegalTransitionError)

    def test_r7_illegal_transition_error_is_a_runtime_error(self) -> None:
        assert issubclass(IllegalTransitionError, RuntimeError)

    def test_r7_illegal_transition_carries_no_retryable_flag(self) -> None:
        engine, _client = build_engine([])
        with pytest.raises(IllegalTransitionError) as excinfo:
            engine._transition(Session(session_id="s"), StageId.DESIGN)
        assert not hasattr(excinfo.value, "retryable")

    def test_r7_catching_stage_error_does_not_catch_illegal_transition(self) -> None:
        engine, _client = build_engine([])
        with pytest.raises(IllegalTransitionError):
            try:
                engine._transition(Session(session_id="s"), StageId.COMPLETE)
            except StageError:  # pragma: no cover - must not catch
                pytest.fail("IllegalTransitionError was caught as a StageError")

    def test_r7_message_names_both_stages_without_payload_content(self) -> None:
        engine, _client = build_engine([])
        with pytest.raises(IllegalTransitionError) as excinfo:
            engine._transition(Session(session_id="s"), StageId.COMPLETE)
        message = str(excinfo.value)
        assert "INTERVIEW" in message and "COMPLETE" in message
        assert "\n" not in message

    @pytest.mark.parametrize(
        "error_type", [WrongStageError, UnknownCandidateError, IllegalTransitionError]
    )
    def test_r7_engine_errors_are_all_distinct_from_stage_error(
        self, error_type: type[Exception]
    ) -> None:
        assert not issubclass(error_type, StageError)


class TestTransitionsThroughTheEngine:
    def test_r7_happy_path_traverses_the_legal_sequence(self) -> None:
        engine, client = build_engine(
            [
                interview_response(question=None, complete=True),
                candidates_response(),
            ]
        )
        session = engine.start_session("s")
        assert session.stage is StageId.SELECTION  # INTERVIEW -> CANDIDATES -> SELECTION
        assert len(client.calls) == 2

    def test_r7_wrong_stage_operations_raise_wrong_stage_error(self) -> None:
        engine, _client = build_engine([])
        for stage in ALL_STAGES:
            session = Session(session_id="s", stage=stage)
            if stage is not StageId.INTERVIEW:
                with pytest.raises(WrongStageError):
                    engine.submit_message(session, "hi")
            if stage is not StageId.SELECTION:
                with pytest.raises(WrongStageError):
                    engine.select_candidate(session, "option_0")

    def test_r7_wrong_stage_error_reports_expected_and_actual(self) -> None:
        engine, _client = build_engine([])
        with pytest.raises(WrongStageError) as excinfo:
            engine.submit_message(Session(session_id="s", stage=StageId.COMPLETE), "hi")
        assert excinfo.value.expected is StageId.INTERVIEW
        assert excinfo.value.actual is StageId.COMPLETE

    def test_r7_wrong_stage_costs_no_llm_call(self) -> None:
        engine, client = build_engine([interview_response()])
        with pytest.raises(WrongStageError):
            engine.submit_message(Session(session_id="s", stage=StageId.DESIGN), "hi")
        assert client.calls == []
