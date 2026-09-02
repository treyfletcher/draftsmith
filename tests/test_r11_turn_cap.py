"""R11 (pinned): the 8-turn interview cap and forced completion.

AC4: eight turns answering `complete: false` leave INTERVIEW without a ninth
interview call, `forced_complete` is true, the exact assumption string is
appended last, the 8th question is discarded, and all eight turns' notes are
present in order.
"""

from __future__ import annotations

import pytest

from draftsmith.core.engine import (
    FORCED_COMPLETE_ASSUMPTION,
    MAX_INTERVIEW_TURNS,
    Engine,
)
from draftsmith.core.models import Session, StageId

from .conftest import build_engine, candidates_response, interview_response

PINNED_ASSUMPTION = (
    "Interview reached the 8-turn limit; unresolved details are assumed to "
    "follow AWS defaults."
)


def eight_incomplete_turns() -> list[object]:
    return [
        interview_response(notes=[f"note {index}"], question=f"Question {index}?")
        for index in range(MAX_INTERVIEW_TURNS)
    ]


def run_to_cap() -> tuple[Session, object, Engine]:
    engine, client = build_engine([*eight_incomplete_turns(), candidates_response()])
    session = engine.start_session("session-1")
    for index in range(MAX_INTERVIEW_TURNS - 1):
        session = engine.submit_message(session, f"answer {index}")
    return session, client, engine


class TestConstants:
    def test_r11_cap_is_eight(self) -> None:
        assert MAX_INTERVIEW_TURNS == 8

    def test_r11_assumption_string_is_pinned_verbatim(self) -> None:
        assert FORCED_COMPLETE_ASSUMPTION == PINNED_ASSUMPTION


class TestForcedCompletion:
    def test_ac4_eight_turns_then_no_ninth_interview_call(self) -> None:
        session, client, _engine = run_to_cap()
        interview_calls = [c for c in client.calls if c.tool_choice == "interview_turn"]
        assert len(interview_calls) == MAX_INTERVIEW_TURNS
        assert session.interview_turns == MAX_INTERVIEW_TURNS

    def test_a8_opening_turn_counts_toward_the_cap(self) -> None:
        """The user gets at most 7 answers in before the cap triggers."""
        session, _client, _engine = run_to_cap()
        user_turns = [m for m in session.transcript if m.role == "user"]
        assert len(user_turns) == MAX_INTERVIEW_TURNS - 1

    def test_ac4_forced_complete_flag_set(self) -> None:
        session, _client, _engine = run_to_cap()
        assert session.requirements.forced_complete is True

    def test_ac4_assumption_appended_last_and_exactly_once(self) -> None:
        session, _client, _engine = run_to_cap()
        assert session.requirements.assumptions[-1] == PINNED_ASSUMPTION
        assert session.requirements.assumptions.count(PINNED_ASSUMPTION) == 1

    def test_ac4_all_eight_turns_notes_present_in_order(self) -> None:
        session, _client, _engine = run_to_cap()
        assert session.requirements.notes == [f"note {i}" for i in range(MAX_INTERVIEW_TURNS)]

    def test_ac4_pending_question_discarded(self) -> None:
        session, _client, _engine = run_to_cap()
        last_question = f"Question {MAX_INTERVIEW_TURNS - 1}?"
        assert all(m.content != last_question for m in session.transcript)
        assert session.transcript[-1].role == "user"

    def test_ac4_transitions_to_candidates_then_selection(self) -> None:
        session, _client, _engine = run_to_cap()
        assert session.stage is StageId.SELECTION
        assert session.candidates is not None

    def test_ac4_no_confirmation_call_to_the_model(self) -> None:
        """Exactly 8 interview calls + 1 candidates call; nothing asks the model
        to confirm the forced completion."""
        _session, client, _engine = run_to_cap()
        assert len(client.calls) == MAX_INTERVIEW_TURNS + 1
        assert client.calls[-1].tool_choice == "candidate_set"

    def test_r11_seventh_turn_still_asks_a_question(self) -> None:
        engine, _client = build_engine([*eight_incomplete_turns(), candidates_response()])
        session = engine.start_session("s")
        for index in range(MAX_INTERVIEW_TURNS - 2):
            session = engine.submit_message(session, f"answer {index}")
        assert session.stage is StageId.INTERVIEW
        assert session.interview_turns == MAX_INTERVIEW_TURNS - 1
        assert session.requirements.forced_complete is False
        assert session.transcript[-1].content == f"Question {MAX_INTERVIEW_TURNS - 2}?"


class TestNaturalCompletionBoundary:
    def test_r11_eighth_turn_completing_naturally_is_not_forced(self) -> None:
        script = [
            interview_response(notes=[f"note {i}"], question=f"Question {i}?")
            for i in range(MAX_INTERVIEW_TURNS - 1)
        ]
        script.append(
            interview_response(notes=["final note"], question=None, complete=True)
        )
        script.append(candidates_response())
        engine, client = build_engine(script)
        session = engine.start_session("s")
        for index in range(MAX_INTERVIEW_TURNS - 1):
            session = engine.submit_message(session, f"answer {index}")

        assert session.stage is StageId.SELECTION
        assert session.interview_turns == MAX_INTERVIEW_TURNS
        assert session.requirements.forced_complete is False
        assert PINNED_ASSUMPTION not in session.requirements.assumptions
        assert session.requirements.notes[-1] == "final note"
        assert len(client.calls) == MAX_INTERVIEW_TURNS + 1

    def test_r11_early_natural_completion_never_forces(self) -> None:
        engine, _client = build_engine(
            [
                interview_response(question="Q1?"),
                interview_response(question=None, complete=True),
                candidates_response(),
            ]
        )
        session = engine.submit_message(engine.start_session("s"), "A1")
        assert session.requirements.forced_complete is False
        assert session.interview_turns == 2

    def test_r11_forced_turn_keeps_its_own_notes_and_assumptions(self) -> None:
        script = [
            interview_response(notes=[f"n{i}"], question=f"Q{i}?")
            for i in range(MAX_INTERVIEW_TURNS - 1)
        ]
        script.append(
            interview_response(
                notes=["last note"], assumptions=["last assumption"], question="ignored?"
            )
        )
        script.append(candidates_response())
        engine, _client = build_engine(script)
        session = engine.start_session("s")
        for index in range(MAX_INTERVIEW_TURNS - 1):
            session = engine.submit_message(session, f"answer {index}")
        assert "last note" in session.requirements.notes
        assert session.requirements.assumptions == ["last assumption", PINNED_ASSUMPTION]


class TestCapEdgeCases:
    def test_r11_region_from_the_forced_turn_is_still_accumulated(self) -> None:
        script = [
            interview_response(question=f"Q{i}?") for i in range(MAX_INTERVIEW_TURNS - 1)
        ]
        script.append(interview_response(question="ignored?", region="eu-west-1"))
        script.append(candidates_response())
        engine, _client = build_engine(script)
        session = engine.start_session("s")
        for index in range(MAX_INTERVIEW_TURNS - 1):
            session = engine.submit_message(session, f"answer {index}")
        assert session.requirements.region == "eu-west-1"

    def test_r11_hand_built_over_cap_session_force_completes_immediately(self) -> None:
        """Documented behavior for a session constructed past the cap (only
        reachable by a caller building one by hand): the turn still runs, then
        force-completes rather than looping. Pinned as implemented (see S9)."""
        engine, client = build_engine([interview_response(), candidates_response()])
        session = Session(
            session_id="s", stage=StageId.INTERVIEW, interview_turns=MAX_INTERVIEW_TURNS
        )
        result = engine.submit_message(session, "answer")
        assert result.stage is StageId.SELECTION
        assert result.requirements.forced_complete is True
        assert len(client.calls) == 2

    @pytest.mark.parametrize("turns", [1, 4, 7])
    def test_r11_below_cap_sessions_stay_in_interview(self, turns: int) -> None:
        script = [interview_response(question=f"Q{i}?") for i in range(turns)]
        engine, _client = build_engine(script)
        session = engine.start_session("s")
        for index in range(turns - 1):
            session = engine.submit_message(session, f"answer {index}")
        assert session.stage is StageId.INTERVIEW
        assert session.requirements.forced_complete is False
