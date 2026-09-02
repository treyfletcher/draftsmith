"""R9 (pinned): the InterviewTurn model and its XOR validator, plus the
2026-08-28 amendment's `region` field.

AC3 (extended): both XOR violation directions fail validation and therefore
take the R4 repair path; `region` participates in no XOR rule and is free-string
at model time.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from draftsmith.core.errors import StageError
from draftsmith.core.models import InterviewTurn
from draftsmith.llm.fixture import FixtureLLMClient
from draftsmith.llm.structured import RequestParts, StructuredCaller, tool_name_for

from .conftest import interview_payload, interview_response

PARTS = RequestParts(system="prompt")


def validate(**kwargs: object) -> InterviewTurn:
    return InterviewTurn.model_validate(interview_payload(**kwargs))  # type: ignore[arg-type]


class TestFieldShape:
    def test_r9_fields_are_exactly_the_pinned_set(self) -> None:
        assert set(InterviewTurn.model_fields) == {
            "notes",
            "assumptions",
            "question",
            "complete",
            "region",
        }

    def test_r9_notes_and_assumptions_default_empty(self) -> None:
        turn = InterviewTurn(question="Q?", complete=False)
        assert turn.notes == [] and turn.assumptions == []

    def test_r9_question_and_complete_are_required(self) -> None:
        with pytest.raises(ValidationError):
            InterviewTurn(complete=False)  # type: ignore[call-arg]
        with pytest.raises(ValidationError):
            InterviewTurn(question="Q?")  # type: ignore[call-arg]

    def test_r9_tool_name_is_interview_turn(self) -> None:
        assert tool_name_for(InterviewTurn) == "interview_turn"

    def test_r9_notes_and_assumptions_keep_order_and_duplicates(self) -> None:
        turn = validate(notes=["a", "a", "b"], assumptions=["x", "x"])
        assert turn.notes == ["a", "a", "b"]
        assert turn.assumptions == ["x", "x"]


class TestXorMatrix:
    @pytest.mark.parametrize(
        ("question", "complete", "valid"),
        [
            ("What are you building?", False, True),   # incomplete + question
            (None, True, True),                        # complete + no question
            ("Still asking?", True, False),            # complete + question
            (None, False, False),                      # incomplete + no question
            ("", False, False),                        # incomplete + empty question
            ("   ", False, False),                     # incomplete + whitespace question
            ("", True, False),                         # complete + empty-string question
        ],
    )
    def test_ac3_xor_matrix(self, question: str | None, complete: bool, valid: bool) -> None:
        if valid:
            turn = validate(question=question, complete=complete)
            assert turn.complete is complete
        else:
            with pytest.raises(ValidationError):
                validate(question=question, complete=complete)

    def test_ac3_violation_messages_name_fields_not_values(self) -> None:
        """Security (and BUG-2 containment): the validator messages must not
        interpolate model-supplied text."""
        from draftsmith.llm.structured import _problem_lines

        secret = "SECRET-QUESTION-TEXT-91af"
        with pytest.raises(ValidationError) as excinfo:
            validate(question=secret, complete=True)
        # The app's R4 rendering is the contract (`include_input=False`);
        # pydantic's own `str()` always embeds the input payload.
        lines = _problem_lines(excinfo.value)
        assert lines == ["<root>: Value error, question must be null when complete is true"]
        assert all(secret not in line for line in lines)

    def test_ac3_violations_take_the_repair_path(self) -> None:
        """A schema-valid-but-XOR-invalid payload repairs like any other (R4)."""
        client = FixtureLLMClient(
            [
                interview_response(question="Still asking?", complete=True),
                interview_response(question=None, complete=True, notes=["fixed"]),
            ]
        )
        turn = StructuredCaller("INTERVIEW").call(client, PARTS, InterviewTurn)
        assert turn.complete is True and turn.notes == ["fixed"]
        assert len(client.calls) == 2
        repair = client.calls[1].messages[-1].content
        assert "<root>: Value error, question must be null when complete is true" in repair

    def test_ac3_repeated_violation_fails_closed(self) -> None:
        bad = interview_response(question=None, complete=False)
        client = FixtureLLMClient([bad, bad])
        with pytest.raises(StageError) as excinfo:
            StructuredCaller("INTERVIEW").call(client, PARTS, InterviewTurn)
        assert excinfo.value.retryable is True
        assert "\n" not in excinfo.value.detail


class TestRegionField:
    def test_r9_region_defaults_to_none_when_omitted(self) -> None:
        assert validate().region is None

    def test_r9_region_omission_is_always_valid(self) -> None:
        payload = interview_payload(question=None, complete=True)
        assert "region" not in payload
        assert InterviewTurn.model_validate(payload).region is None

    @pytest.mark.parametrize(
        ("question", "complete"),
        [("Which region?", False), (None, True)],
    )
    def test_ac3_region_settable_on_questioning_and_completing_turns(
        self, question: str | None, complete: bool
    ) -> None:
        """The amendment pins that region is outside the XOR rule."""
        turn = validate(question=question, complete=complete, region="eu-west-1")
        assert turn.region == "eu-west-1"

    @pytest.mark.parametrize(
        "region",
        [
            "us-east-1",
            "ap-southeast-4",       # a real region outside the snapshot
            "Mars-Central-1",       # not a region at all
            "not a region",
            "us-east-1 ",           # stray whitespace
            "",                     # empty string
            "региона",              # non-ASCII
            "x" * 500,              # absurdly long
        ],
    )
    def test_r9_region_is_free_string_at_model_time(self, region: str) -> None:
        """No snapshot validation in the stage layer — that is cost time (R24),
        matching FinalDesign.region."""
        assert validate(region=region).region == region

    def test_r9_region_explicit_null_is_valid(self) -> None:
        assert validate(region=None).region is None

    @pytest.mark.parametrize("bad", [42, ["us-east-1"], {"name": "us-east-1"}, True])
    def test_r9_region_must_be_a_string_or_null(self, bad: object) -> None:
        with pytest.raises(ValidationError):
            validate(region=bad)

    def test_r9_region_violating_xor_still_fails(self) -> None:
        """Setting region does not rescue an XOR violation."""
        with pytest.raises(ValidationError):
            validate(question=None, complete=False, region="us-east-1")
