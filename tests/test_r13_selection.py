"""R13: the SELECTION stage.

The chosen candidate id is validated against the stored set *before* any LLM
call; the model's echo of that id is a validation failure on mismatch and takes
the R4 repair path; selecting outside stage SELECTION is refused.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from draftsmith.core.engine import UnknownCandidateError, WrongStageError
from draftsmith.core.errors import StageError
from draftsmith.core.models import Selection, Session, StageId
from draftsmith.llm.structured import tool_name_for
from draftsmith.stages.selection import selection_model_for

from .conftest import (
    build_engine,
    design_response,
    reach_selection,
    selection_response,
)


class TestPreCheckBeforeAnyLlmCall:
    @pytest.mark.parametrize(
        "candidate_id",
        ["nope", "", "OPTION_0", "option_2", "option_0 ", "option_0\n", "../option_0"],
    )
    def test_r13_unknown_id_rejected_with_zero_llm_calls(self, candidate_id: str) -> None:
        engine, client, session = reach_selection([selection_response()])
        calls_before = len(client.calls)
        with pytest.raises(UnknownCandidateError):
            engine.select_candidate(session, candidate_id)
        assert len(client.calls) == calls_before

    def test_r13_unknown_candidate_error_carries_the_id_but_not_in_its_message(self) -> None:
        engine, _client, session = reach_selection()
        with pytest.raises(UnknownCandidateError) as excinfo:
            engine.select_candidate(session, "leaky-id")
        assert excinfo.value.candidate_id == "leaky-id"
        assert "leaky-id" not in str(excinfo.value)

    def test_r13_unknown_candidate_error_is_not_a_stage_error(self) -> None:
        assert not issubclass(UnknownCandidateError, StageError)

    def test_r13_unknown_id_leaves_the_session_untouched(self) -> None:
        engine, _client, session = reach_selection()
        before = session.model_dump_json()
        with pytest.raises(UnknownCandidateError):
            engine.select_candidate(session, "nope")
        assert session.model_dump_json() == before

    def test_r13_session_without_candidates_rejects_any_id(self) -> None:
        engine, client = build_engine([selection_response()])
        session = Session(session_id="s", stage=StageId.SELECTION)
        with pytest.raises(UnknownCandidateError):
            engine.select_candidate(session, "option_0")
        assert client.calls == []

    def test_r13_known_id_proceeds(self) -> None:
        engine, client, session = reach_selection([selection_response(), design_response()])
        result = engine.select_candidate(session, "option_0")
        assert result.stage is StageId.COMPLETE
        assert result.selection is not None
        assert result.selection.candidate_id == "option_0"
        assert len(client.calls) == 4


class TestWrongStage:
    @pytest.mark.parametrize(
        "stage", [StageId.INTERVIEW, StageId.CANDIDATES, StageId.DESIGN, StageId.COMPLETE]
    )
    def test_r13_selection_outside_selection_stage_refused(self, stage: StageId) -> None:
        engine, client = build_engine([selection_response()])
        session = Session(session_id="s", stage=stage)
        with pytest.raises(WrongStageError):
            engine.select_candidate(session, "option_0")
        assert client.calls == []

    def test_r13_wrong_stage_is_checked_before_the_candidate_id(self) -> None:
        """An unknown id in the wrong stage reports the stage problem."""
        engine, _client = build_engine([])
        session = Session(session_id="s", stage=StageId.INTERVIEW)
        with pytest.raises(WrongStageError):
            engine.select_candidate(session, "definitely-unknown")


class TestEchoValidation:
    def test_r13_matching_echo_accepted(self) -> None:
        model = selection_model_for("option_0")
        result = model.model_validate({"candidate_id": "option_0", "rationale": "why"})
        assert result.candidate_id == "option_0"

    @pytest.mark.parametrize("echoed", ["option_1", "", "Option_0", "option_0 ", "other"])
    def test_r13_mismatched_echo_rejected(self, echoed: str) -> None:
        model = selection_model_for("option_0")
        with pytest.raises(ValidationError):
            model.model_validate({"candidate_id": echoed, "rationale": "why"})

    def test_r13_echo_error_message_names_the_rule_not_the_value(self) -> None:
        """The app's rendering (R4 problem lines, `include_input=False`) is the
        contract; pydantic's own `str()` always embeds `input_value=`."""
        from draftsmith.llm.structured import _problem_lines

        model = selection_model_for("option_0")
        with pytest.raises(ValidationError) as excinfo:
            model.model_validate({"candidate_id": "leaky_echo", "rationale": "why"})
        lines = _problem_lines(excinfo.value)
        assert lines == [
            "<root>: Value error, candidate_id must echo the candidate the user selected"
        ]
        assert all("leaky_echo" not in line for line in lines)

    def test_r13_bound_model_keeps_the_selection_tool_name(self) -> None:
        assert tool_name_for(selection_model_for("option_0")) == tool_name_for(Selection)
        assert tool_name_for(Selection) == "selection"

    def test_r13_bound_model_is_a_selection_subclass(self) -> None:
        model = selection_model_for("option_0")
        assert issubclass(model, Selection)
        instance = model.model_validate({"candidate_id": "option_0", "rationale": "r"})
        assert isinstance(instance, Selection)

    def test_r13_each_binding_is_independent(self) -> None:
        first = selection_model_for("option_0")
        second = selection_model_for("option_1")
        assert first.model_validate({"candidate_id": "option_0", "rationale": "r"})
        with pytest.raises(ValidationError):
            second.model_validate({"candidate_id": "option_0", "rationale": "r"})

    def test_r13_rationale_is_required(self) -> None:
        with pytest.raises(ValidationError):
            selection_model_for("option_0").model_validate({"candidate_id": "option_0"})


class TestEchoMismatchThroughTheEngine:
    def test_r13_mismatch_repairs_then_succeeds(self) -> None:
        engine, client, session = reach_selection(
            [
                selection_response(candidate_id="option_1"),  # wrong echo
                selection_response(candidate_id="option_0"),  # corrected
                design_response(),
            ]
        )
        result = engine.select_candidate(session, "option_0")
        assert result.stage is StageId.COMPLETE
        assert result.selection is not None
        assert result.selection.candidate_id == "option_0"
        repair = client.calls[3].messages[-1].content
        assert "candidate_id must echo the candidate the user selected" in repair

    def test_r13_repeated_mismatch_fails_closed(self) -> None:
        wrong = selection_response(candidate_id="option_1")
        engine, _client, session = reach_selection([wrong, wrong])
        with pytest.raises(StageError) as excinfo:
            engine.select_candidate(session, "option_0")
        assert excinfo.value.stage == "SELECTION"
        assert excinfo.value.retryable is True

    def test_r13_selection_prompt_names_the_chosen_id_and_the_options(self) -> None:
        engine, client, session = reach_selection(
            [selection_response(candidate_id="option_1"), design_response()]
        )
        engine.select_candidate(session, "option_1")
        selection_prompt = client.calls[2].system
        assert "option_1" in selection_prompt
        assert "option_0" in selection_prompt  # the full candidate block
        assert "Option 1" in selection_prompt

    def test_r13_selection_and_design_run_in_one_request(self) -> None:
        engine, client, session = reach_selection([selection_response(), design_response()])
        result = engine.select_candidate(session, "option_0")
        assert [call.tool_choice for call in client.calls] == [
            "interview_turn",
            "candidate_set",
            "selection",
            "final_design",
        ]
        assert result.design is not None
