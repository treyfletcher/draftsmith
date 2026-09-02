"""Tests of the eval harness itself (tests/evals/harness.py, R17 support code):
scenario schema strictness, build_script ordering, error splicing through the
engine, and the structural checkers' failure reporting.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from draftsmith.core.errors import StageError
from draftsmith.core.models import StageId
from draftsmith.llm.client import LLMAuthError, LLMResponse, LLMTransportError
from draftsmith.llm.fixture import FixtureLLMClient

from .harness import (
    SCENARIO_DIR,
    SCENARIO_NAMES,
    EvalRun,
    Scenario,
    TraceEvent,
    build_script,
    check_candidate_count,
    check_forced_complete,
    check_kinds_closed,
    check_region_in_snapshot,
    check_stage_sequence,
    default_source,
    load_all_scenarios,
    load_scenario,
    run_scenario,
    structural_failures,
)


def scenario_dict(name: str = "three_tier_web_app") -> dict[str, Any]:
    return json.loads((SCENARIO_DIR / f"{name}.json").read_text(encoding="utf-8"))


class TestSchema:
    @pytest.mark.parametrize("name", SCENARIO_NAMES)
    def test_scenario_files_validate(self, name: str) -> None:
        assert isinstance(load_scenario(name), Scenario)

    def test_load_by_path_and_by_name_agree(self) -> None:
        by_name = load_scenario("three_tier_web_app")
        by_path = load_scenario(SCENARIO_DIR / "three_tier_web_app.json")
        assert by_name == by_path

    def test_load_all_returns_the_pinned_order(self) -> None:
        assert [s.name for s in load_all_scenarios()] == list(SCENARIO_NAMES)

    @pytest.mark.parametrize(
        "field", ["name", "description", "session_id", "interview", "candidates",
                  "candidate_id", "selection", "design"]
    )
    def test_missing_required_field_rejected(self, field: str) -> None:
        data = scenario_dict()
        del data[field]
        with pytest.raises(ValidationError):
            Scenario.model_validate(data)

    def test_unknown_top_level_key_rejected(self) -> None:
        data = scenario_dict()
        data["surprise"] = True
        with pytest.raises(ValidationError):
            Scenario.model_validate(data)

    def test_unknown_interview_step_key_rejected(self) -> None:
        data = scenario_dict()
        data["interview"][0]["extra"] = "nope"
        with pytest.raises(ValidationError):
            Scenario.model_validate(data)

    def test_empty_interview_rejected(self) -> None:
        data = scenario_dict()
        data["interview"] = []
        with pytest.raises(ValidationError):
            Scenario.model_validate(data)

    def test_interview_step_needs_a_turn(self) -> None:
        data = scenario_dict()
        del data["interview"][0]["turn"]
        with pytest.raises(ValidationError):
            Scenario.model_validate(data)

    def test_payload_slots_are_not_validated_on_load(self) -> None:
        """Deliberate: invalid payloads are how scenario (d) scripts a repair."""
        data = scenario_dict()
        data["candidates"] = {"options": []}
        data["design"] = {"garbage": True}
        assert Scenario.model_validate(data).candidates == {"options": []}

    def test_scenario_is_frozen(self) -> None:
        scenario = load_scenario("three_tier_web_app")
        with pytest.raises(ValidationError):
            scenario.name = "renamed"  # type: ignore[misc]

    def test_malformed_json_file_rejected(self, tmp_path: Path) -> None:
        bad = tmp_path / "broken.json"
        bad.write_text("{not json", encoding="utf-8")
        with pytest.raises(json.JSONDecodeError):
            load_scenario(bad)

    def test_missing_scenario_name_rejected(self) -> None:
        with pytest.raises(FileNotFoundError):
            load_scenario("does_not_exist")

    def test_expectation_flags_default_false(self) -> None:
        data = scenario_dict()
        data.pop("expects_forced_complete", None)
        data.pop("expects_repair", None)
        scenario = Scenario.model_validate(data)
        assert scenario.expects_forced_complete is False
        assert scenario.expects_repair is False


class TestBuildScript:
    def test_ordering_interview_then_candidates_selection_design(self) -> None:
        scenario = load_scenario("three_tier_web_app")
        script = build_script(scenario)
        tools = [entry.tool_calls[0].name for entry in script if isinstance(entry, LLMResponse)]
        turns = len(scenario.interview)
        assert tools[:turns] == ["interview_turn"] * turns
        assert tools[turns:] == ["candidate_set", "selection", "final_design"]

    def test_list_slots_expand_in_order(self) -> None:
        scenario = load_scenario("repair_retry")
        script = build_script(scenario)
        tools = [entry.tool_calls[0].name for entry in script if isinstance(entry, LLMResponse)]
        assert tools.count("candidate_set") == 2
        first_index = tools.index("candidate_set")
        assert tools[first_index + 1] == "candidate_set"
        # payload order preserved: the invalid single-option set comes first
        candidate_entries = [
            e
            for e in script
            if isinstance(e, LLMResponse) and e.tool_calls[0].name == "candidate_set"
        ]
        assert len(candidate_entries[0].tool_calls[0].input["options"]) == 1
        assert len(candidate_entries[1].tool_calls[0].input["options"]) >= 2

    def test_script_length_matches_the_calls_made(self) -> None:
        for name in SCENARIO_NAMES:
            scenario = load_scenario(name)
            run = run_scenario(scenario, default_source())
            assert len(build_script(scenario)) == len(run.client.calls)

    def test_script_entries_are_fresh_objects_each_build(self) -> None:
        scenario = load_scenario("three_tier_web_app")
        assert build_script(scenario) == build_script(scenario)
        assert build_script(scenario)[0] is not build_script(scenario)[0]

    def test_script_is_a_plain_list_that_accepts_errors(self) -> None:
        script = build_script(load_scenario("three_tier_web_app"))
        script.insert(1, LLMTransportError("spliced"))
        assert isinstance(script[1], LLMTransportError)


class TestErrorSplicing:
    """An LLMError spliced into a scenario script reaches the engine as a
    StageError at the right stage, with the session rolled back (R5/R16)."""

    def drive(self, script: list[Any], scenario: Scenario) -> tuple[Any, FixtureLLMClient]:
        from draftsmith.core.engine import Engine
        from draftsmith.stages.provider import DefaultStageProvider
        from draftsmith.stages.vocabulary import vocabulary_from_source

        client = FixtureLLMClient(script)
        engine = Engine(client, DefaultStageProvider(vocabulary_from_source(default_source())))
        return engine, client

    def test_transport_error_at_the_opening_turn(self) -> None:
        scenario = load_scenario("three_tier_web_app")
        script = build_script(scenario)
        script.insert(0, LLMTransportError("down"))
        engine, client = self.drive(script, scenario)
        with pytest.raises(StageError) as excinfo:
            engine.start_session(scenario.session_id)
        assert excinfo.value.stage == "INTERVIEW"
        assert excinfo.value.retryable is True
        assert len(client.calls) == 1

    def test_auth_error_mid_interview_is_not_retryable(self) -> None:
        scenario = load_scenario("three_tier_web_app")
        script = build_script(scenario)
        script.insert(1, LLMAuthError("no creds"))
        engine, _client = self.drive(script, scenario)
        session = engine.start_session(scenario.session_id)
        before = session.model_dump_json()
        with pytest.raises(StageError) as excinfo:
            engine.submit_message(session, scenario.interview[0].user_message or "")
        assert excinfo.value.retryable is False
        assert session.model_dump_json() == before

    def test_error_spliced_before_candidates_rolls_back_the_interview(self) -> None:
        scenario = load_scenario("three_tier_web_app")
        script = build_script(scenario)
        turns = len(scenario.interview)
        script.insert(turns, LLMTransportError("candidates down"))
        engine, _client = self.drive(script, scenario)
        session = engine.start_session(scenario.session_id)
        for step in scenario.interview[:-2]:
            session = engine.submit_message(session, step.user_message or "")
        before = session.model_dump_json()
        with pytest.raises(StageError) as excinfo:
            engine.submit_message(session, scenario.interview[-2].user_message or "")
        assert excinfo.value.stage == "CANDIDATES"
        assert session.model_dump_json() == before
        assert session.stage is StageId.INTERVIEW

    def test_error_spliced_before_design_rolls_back_selection(self) -> None:
        scenario = load_scenario("three_tier_web_app")
        script = build_script(scenario)
        script.insert(len(script) - 1, LLMTransportError("design down"))
        engine, _client = self.drive(script, scenario)
        session = engine.start_session(scenario.session_id)
        for step in scenario.interview[:-1]:
            session = engine.submit_message(session, step.user_message or "")
        assert session.stage is StageId.SELECTION
        before = session.model_dump_json()
        with pytest.raises(StageError) as excinfo:
            engine.select_candidate(session, scenario.candidate_id)
        assert excinfo.value.stage == "DESIGN"
        assert session.model_dump_json() == before


class TestRunner:
    def test_trace_records_every_engine_call(self) -> None:
        run = run_scenario("three_tier_web_app", default_source())
        steps = [event.step for event in run.trace]
        assert steps[0] == "start_session"
        assert steps[-1] == "select_candidate"
        assert all(isinstance(event, TraceEvent) for event in run.trace)
        assert run.trace[0].stage_before is None
        assert run.trace[-1].stage_after is StageId.COMPLETE

    def test_llm_call_counter_in_the_trace_is_monotonic(self) -> None:
        run = run_scenario("three_tier_web_app", default_source())
        counts = [event.llm_calls_so_far for event in run.trace]
        assert counts == sorted(counts)
        assert counts[-1] == len(run.client.calls)

    def test_missing_user_message_on_a_non_final_step_is_a_test_bug(self) -> None:
        data = scenario_dict()
        data["interview"][0]["user_message"] = None
        scenario = Scenario.model_validate(data)
        with pytest.raises(AssertionError):
            run_scenario(scenario, default_source())

    def test_run_accepts_a_scenario_object_a_name_and_a_path(self) -> None:
        source = default_source()
        by_object = run_scenario(load_scenario("serverless_api"), source)
        by_name = run_scenario("serverless_api", source)
        by_path = run_scenario(SCENARIO_DIR / "serverless_api.json", source)
        assert by_object.tool_sequence == by_name.tool_sequence == by_path.tool_sequence

    def test_default_source_is_the_bundled_snapshot(self) -> None:
        source = default_source()
        assert set(source.supported_regions) >= {"us-east-1", "us-west-2", "eu-west-1"}


class TestStructuralCheckersReportFailures:
    """The checkers must actually catch what they claim to catch."""

    def run(self) -> EvalRun:
        return run_scenario("three_tier_web_app", default_source())

    def test_candidate_count_reported(self) -> None:
        run = self.run()
        from draftsmith.core.models import CandidateSet

        run.session.candidates = CandidateSet.model_construct(
            options=run.candidates.options[:1]  # bypass validation deliberately
        )
        assert check_candidate_count(run) == ["1 candidates"]

    def test_unknown_kind_reported(self) -> None:
        run = self.run()
        component = run.design.components[0]
        object.__setattr__(component, "kind", "not_a_kind")
        failures = check_kinds_closed(run)
        assert failures and "not_a_kind" in failures[0]

    def test_region_outside_snapshot_reported(self) -> None:
        run = self.run()
        object.__setattr__(run.design, "region", "ap-southeast-2")
        failures = check_region_in_snapshot(run, default_source())
        assert failures == ["region 'ap-southeast-2' not in snapshot"]

    def test_stage_sequence_failure_reported(self) -> None:
        run = self.run()
        run.trace = run.trace[:1]  # pretend the run stopped after the opening turn
        failures = check_stage_sequence(run)
        assert any("stage sequence" in f for f in failures)

    @pytest.mark.parametrize(
        "tail",
        [
            ["selection", "candidate_set", "final_design", "candidate_set"],  # wrong order
            ["candidate_set", "selection", "candidate_set", "final_design"],  # non-adjacent
            ["candidate_set", "candidate_set", "candidate_set", "final_design"],  # missing stage
        ],
    )
    def test_repair_scenario_sequence_checker_rejects_wrong_order(self, tail: list[str]) -> None:
        """S17: with expects_repair the checker must still require the pinned
        order with exactly one *adjacent* repeat — a set comparison would let a
        stage-ordering regression through."""
        run = run_scenario("repair_retry", default_source())
        interview = [c for c in run.client.calls if c.tool_choice == "interview_turn"]
        others = [c for c in run.client.calls if c.tool_choice != "interview_turn"]
        by_tool = {c.tool_choice: c for c in others}
        run.client.calls = interview + [by_tool[name] for name in tail]
        failures = check_stage_sequence(run)
        assert any("adjacent repair" in f for f in failures), failures

    def test_repair_scenario_sequence_checker_accepts_the_real_run(self) -> None:
        run = run_scenario("repair_retry", default_source())
        assert check_stage_sequence(run) == []

    def test_forced_complete_check_fails_on_a_natural_completion(self) -> None:
        run = self.run()
        failures = check_forced_complete(run)
        assert "forced_complete is False" in failures

    def test_structural_failures_aggregates(self) -> None:
        run = self.run()
        object.__setattr__(run.design, "region", "nowhere-1")
        failures = structural_failures(run, default_source())
        assert failures == ["region 'nowhere-1' not in snapshot"]
