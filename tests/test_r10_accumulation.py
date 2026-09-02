"""R10: interview accumulation and transcript replay.

Notes/assumptions extend in turn order with duplicates preserved; the full
transcript is replayed on every interview call; region accumulates
last-non-null-wins (2026-08-28 amendment), covering the explicit-null form, the
omitted-field form, and the never-set case reaching the DESIGN prompt.
"""

from __future__ import annotations

from draftsmith.core.models import RequirementsSpec, Session, StageId
from draftsmith.stages.design import NO_INTENDED_REGION
from draftsmith.stages.interview import OPENING_USER_TURN

from .conftest import (
    build_engine,
    candidates_response,
    design_response,
    interview_response,
    selection_response,
)


def drive(script: list[object], answers: list[str]) -> tuple[Session, object]:
    engine, client = build_engine(script)
    session = engine.start_session("session-1")
    for answer in answers:
        session = engine.submit_message(session, answer)
    return session, client


class TestRequirementsSpecShape:
    def test_r10_fields_are_the_pinned_four(self) -> None:
        assert set(RequirementsSpec.model_fields) == {
            "notes",
            "assumptions",
            "region",
            "forced_complete",
        }

    def test_r10_defaults_are_empty_and_unset(self) -> None:
        spec = RequirementsSpec()
        assert spec.notes == [] and spec.assumptions == []
        assert spec.region is None and spec.forced_complete is False

    def test_r10_sessions_do_not_share_mutable_defaults(self) -> None:
        first, second = Session(session_id="a"), Session(session_id="b")
        first.requirements.notes.append("only-first")
        assert second.requirements.notes == []
        assert first.requirements is not second.requirements


class TestNotesAndAssumptions:
    def test_r10_appended_in_turn_order(self) -> None:
        session, _client = drive(
            [
                interview_response(notes=["n1"], assumptions=["a1"], question="Q1?"),
                interview_response(notes=["n2"], assumptions=["a2"], question="Q2?"),
                interview_response(notes=["n3"], assumptions=["a3"], question=None, complete=True),
                candidates_response(),
            ],
            ["answer 1", "answer 2"],
        )
        assert session.requirements.notes == ["n1", "n2", "n3"]
        assert session.requirements.assumptions == ["a1", "a2", "a3"]

    def test_r10_duplicates_preserved(self) -> None:
        session, _client = drive(
            [
                interview_response(notes=["dup", "dup"], assumptions=["same"], question="Q?"),
                interview_response(
                    notes=["dup"], assumptions=["same"], question=None, complete=True
                ),
                candidates_response(),
            ],
            ["answer"],
        )
        assert session.requirements.notes == ["dup", "dup", "dup"]
        assert session.requirements.assumptions == ["same", "same"]

    def test_r10_multi_item_turns_keep_intra_turn_order(self) -> None:
        session, _client = drive(
            [
                interview_response(notes=["b", "a", "c"], question=None, complete=True),
                candidates_response(),
            ],
            [],
        )
        assert session.requirements.notes == ["b", "a", "c"]

    def test_r10_empty_turns_add_nothing(self) -> None:
        session, _client = drive(
            [
                interview_response(question="Q?"),
                interview_response(question=None, complete=True),
                candidates_response(),
            ],
            ["answer"],
        )
        assert session.requirements.notes == []
        assert session.requirements.assumptions == []


class TestTranscriptReplay:
    def test_r10_opening_call_uses_the_synthetic_user_turn(self) -> None:
        """A-e2: providers need >=1 message; the synthetic turn is never stored."""
        engine, client = build_engine([interview_response(question="Q1?")])
        session = engine.start_session("s")
        assert [m.content for m in client.calls[0].messages] == [OPENING_USER_TURN]
        assert all(m.content != OPENING_USER_TURN for m in session.transcript)

    def test_r10_full_transcript_replayed_on_every_interview_call(self) -> None:
        engine, client = build_engine(
            [
                interview_response(question="Q1?"),
                interview_response(question="Q2?"),
                interview_response(question="Q3?"),
            ]
        )
        session = engine.start_session("s")
        session = engine.submit_message(session, "A1")
        session = engine.submit_message(session, "A2")

        assert [(m.role, m.content) for m in client.calls[1].messages] == [
            ("assistant", "Q1?"),
            ("user", "A1"),
        ]
        assert [(m.role, m.content) for m in client.calls[2].messages] == [
            ("assistant", "Q1?"),
            ("user", "A1"),
            ("assistant", "Q2?"),
            ("user", "A2"),
        ]

    def test_r10_transcript_stored_on_the_session_matches_the_replay(self) -> None:
        engine, _client = build_engine(
            [interview_response(question="Q1?"), interview_response(question="Q2?")]
        )
        session = engine.start_session("s")
        session = engine.submit_message(session, "A1")
        assert [(m.role, m.content) for m in session.transcript] == [
            ("assistant", "Q1?"),
            ("user", "A1"),
            ("assistant", "Q2?"),
        ]

    def test_r10_system_prompt_identical_across_interview_calls(self) -> None:
        engine, client = build_engine(
            [interview_response(question="Q1?"), interview_response(question="Q2?")]
        )
        engine.submit_message(engine.start_session("s"), "A1")
        assert client.calls[0].system == client.calls[1].system

    def test_a_e8_post_interview_stages_do_not_replay_the_transcript(self) -> None:
        engine, client = build_engine(
            [
                interview_response(question="Q1?"),
                interview_response(question=None, complete=True),
                candidates_response(),
            ]
        )
        session = engine.submit_message(engine.start_session("s"), "A1")
        assert session.stage is StageId.SELECTION
        candidates_call = client.calls[-1]
        assert len(candidates_call.messages) == 1
        assert candidates_call.messages[0].role == "user"


class TestRegionAccumulation:
    def test_r10_first_region_is_recorded(self) -> None:
        session, _client = drive(
            [
                interview_response(question=None, complete=True, region="us-west-2"),
                candidates_response(),
            ],
            [],
        )
        assert session.requirements.region == "us-west-2"

    def test_ac4_last_non_null_wins_with_explicit_null_between(self) -> None:
        """`us-west-2` -> explicit null -> `eu-west-1` ends at eu-west-1."""
        session, _client = drive(
            [
                interview_response(question="Q1?", region="us-west-2"),
                interview_response(question="Q2?", region=None),
                interview_response(question=None, complete=True, region="eu-west-1"),
                candidates_response(),
            ],
            ["A1", "A2"],
        )
        assert session.requirements.region == "eu-west-1"

    def test_ac4_omitted_field_does_not_reset_the_region(self) -> None:
        """The omitted-field form must behave exactly like the explicit null."""
        session, _client = drive(
            [
                interview_response(question="Q1?", region="us-west-2"),
                interview_response(question="Q2?"),  # region key absent entirely
                interview_response(question=None, complete=True),  # absent again
                candidates_response(),
            ],
            ["A1", "A2"],
        )
        assert session.requirements.region == "us-west-2"

    def test_ac4_explicit_null_does_not_reset_the_region(self) -> None:
        session, _client = drive(
            [
                interview_response(question="Q1?", region="us-west-2"),
                interview_response(question=None, complete=True, region=None),
                candidates_response(),
            ],
            ["A1"],
        )
        assert session.requirements.region == "us-west-2"

    def test_ac4_region_set_only_on_the_completing_turn(self) -> None:
        session, _client = drive(
            [
                interview_response(question="Q1?"),
                interview_response(question=None, complete=True, region="eu-west-1"),
                candidates_response(),
            ],
            ["A1"],
        )
        assert session.requirements.region == "eu-west-1"

    def test_ac4_never_set_stays_none(self) -> None:
        session, _client = drive(
            [
                interview_response(question="Q1?"),
                interview_response(question=None, complete=True),
                candidates_response(),
            ],
            ["A1"],
        )
        assert session.requirements.region is None

    def test_ac4_a_later_turn_corrects_an_earlier_answer(self) -> None:
        session, _client = drive(
            [
                interview_response(question="Q1?", region="us-east-1"),
                interview_response(question="Q2?", region="us-west-2"),
                interview_response(question=None, complete=True, region="eu-west-1"),
                candidates_response(),
            ],
            ["A1", "A2"],
        )
        assert session.requirements.region == "eu-west-1"

    def test_r9_unsupported_region_string_is_accepted_and_accumulated(self) -> None:
        session, _client = drive(
            [
                interview_response(question=None, complete=True, region="ap-southeast-4"),
                candidates_response(),
            ],
            [],
        )
        assert session.requirements.region == "ap-southeast-4"


class TestRegionReachesTheDesignPrompt:
    def full_run(self, region_script: list[object]) -> tuple[Session, object]:
        engine, client = build_engine(
            [*region_script, candidates_response(), selection_response(), design_response()]
        )
        session = engine.start_session("s")
        session = engine.select_candidate(session, "option_0")
        return session, client

    def test_ac4_accumulated_region_feeds_the_design_prompt(self) -> None:
        session, client = self.full_run(
            [interview_response(question=None, complete=True, region="eu-west-1")]
        )
        design_prompt = client.calls[-1].system
        assert "eu-west-1" in design_prompt
        assert NO_INTENDED_REGION not in design_prompt
        assert session.stage is StageId.COMPLETE

    def test_ac4_unset_region_yields_the_no_intended_region_line(self) -> None:
        _session, client = self.full_run([interview_response(question=None, complete=True)])
        assert NO_INTENDED_REGION in client.calls[-1].system

    def test_ac4_unset_region_still_reaches_a_successful_design(self) -> None:
        session, _client = self.full_run([interview_response(question=None, complete=True)])
        assert session.stage is StageId.COMPLETE
        assert session.design is not None
        assert session.requirements.region is None

    def test_r10_notes_and_assumptions_reach_the_candidates_prompt(self) -> None:
        engine, client = build_engine(
            [
                interview_response(
                    question=None, complete=True, notes=["needs HA"], assumptions=["small team"]
                ),
                candidates_response(),
            ]
        )
        engine.start_session("s")
        candidates_prompt = client.calls[-1].system
        assert "- needs HA" in candidates_prompt
        assert "- small team" in candidates_prompt
