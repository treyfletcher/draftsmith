"""R17: the four golden scenarios as ordinary offline pytest tests.

Assertions are structural (stage sequence, counts, closed enums, snapshot
membership, priced-or-unpriced) — never string equality on prose. Scenario (c)
additionally pins the R11 forced-complete path and (d) the R4 repair path.

:class:`TestDeliverablesRenderAC9` closes AC9's third clause on the same four
runs: all three deliverables render, and every component of the final design is
accounted for in both the cost document and the Terraform skeleton.
"""

from __future__ import annotations

import io
import zipfile

import pytest

from draftsmith.core.engine import FORCED_COMPLETE_ASSUMPTION, MAX_INTERVIEW_TURNS
from draftsmith.core.models import ComponentKind, StageId, WellArchitectedReview
from draftsmith.deliverables.bundle import DELIVERABLE_NAMES, ZIP_ENTRY_ORDER, build_bundle
from draftsmith.deliverables.cost import UnpricedReason, estimate
from draftsmith.deliverables.escape import escape
from draftsmith.deliverables.terraform import IDENTIFIER_PATTERN, MAIN_TF, identifiers

from .harness import (
    SCENARIO_NAMES,
    EvalRun,
    check_candidate_count,
    check_every_component_priced_or_unpriced,
    check_five_pillars,
    check_kinds_closed,
    check_region_in_snapshot,
    check_stage_sequence,
    default_source,
    load_scenario,
    run_scenario,
    structural_failures,
)

SOURCE = default_source()


@pytest.fixture(scope="module", params=SCENARIO_NAMES)
def run(request: pytest.FixtureRequest) -> EvalRun:
    return run_scenario(request.param, SOURCE)


class TestEveryScenario:
    def test_r17_no_structural_failures(self, run: EvalRun) -> None:
        assert structural_failures(run, SOURCE) == []

    def test_r17_stage_sequence_traversed(self, run: EvalRun) -> None:
        assert run.stage_sequence == [StageId.INTERVIEW, StageId.SELECTION, StageId.COMPLETE]
        assert run.session.stage is StageId.COMPLETE
        assert check_stage_sequence(run) == []

    def test_r17_candidate_count_within_two_to_three(self, run: EvalRun) -> None:
        assert 2 <= len(run.candidates.options) <= 3
        assert check_candidate_count(run) == []

    def test_r17_every_component_kind_in_the_closed_enum(self, run: EvalRun) -> None:
        closed = set(ComponentKind)
        assert all(component.kind in closed for component in run.design.components)
        assert check_kinds_closed(run) == []

    def test_r17_region_in_snapshot(self, run: EvalRun) -> None:
        assert run.design.region in SOURCE.supported_regions
        assert check_region_in_snapshot(run, SOURCE) == []

    def test_r17_five_pillars_present(self, run: EvalRun) -> None:
        review = run.design.well_architected
        for pillar in WellArchitectedReview.model_fields:
            assert getattr(review, pillar) is not None
        assert check_five_pillars(run) == []

    def test_r17_every_component_priced_or_unpriced_with_reason(self, run: EvalRun) -> None:
        est = estimate(run.design, SOURCE)
        names = sorted(component.name for component in run.design.components)
        accounted = sorted([p.name for p in est.priced] + [u.name for u in est.unpriced])
        assert accounted == names
        assert all(u.reason in set(UnpricedReason) for u in est.unpriced)
        assert check_every_component_priced_or_unpriced(run, SOURCE) == []

    def test_r17_deterministic_trace_across_two_runs(self, run: EvalRun) -> None:
        again = run_scenario(run.scenario, SOURCE)
        assert again.trace == run.trace
        assert again.tool_sequence == run.tool_sequence
        assert again.session.model_dump_json() == run.session.model_dump_json()
        assert [c.model_dump_json() for c in again.client.calls] == [
            c.model_dump_json() for c in run.client.calls
        ]

    def test_r17_fixture_script_fully_consumed(self, run: EvalRun) -> None:
        """No scripted entry is left over: the scenario asked for exactly the
        calls the engine made."""
        assert run.client.remaining == 0

    def test_r17_selection_echoes_the_scenario_choice(self, run: EvalRun) -> None:
        assert run.session.selection is not None
        assert run.session.selection.candidate_id == run.scenario.candidate_id
        assert run.candidates.get(run.scenario.candidate_id) is not None

    def test_r17_every_request_forces_one_tool(self, run: EvalRun) -> None:
        for request in run.client.calls:
            assert len(request.tools) == 1
            assert request.tool_choice == request.tools[0].name


class TestThreeTierWebApp:
    """Scenario (a): load balancer + EC2 + RDS."""

    def test_r17a_component_mix(self) -> None:
        run = run_scenario("three_tier_web_app", SOURCE)
        kinds = {component.kind for component in run.design.components}
        assert {
            ComponentKind.LOAD_BALANCER,
            ComponentKind.EC2_INSTANCE,
            ComponentKind.RDS_INSTANCE,
        } <= kinds

    def test_r17a_no_repair_and_no_forced_complete(self) -> None:
        run = run_scenario("three_tier_web_app", SOURCE)
        assert run.tool_sequence.count("candidate_set") == 1
        assert run.session.requirements.forced_complete is False
        assert run.scenario.expects_repair is False

    def test_r17a_priced_components_exist(self) -> None:
        run = run_scenario("three_tier_web_app", SOURCE)
        est = estimate(run.design, SOURCE)
        assert est.priced, "a three-tier design should price at least one component"
        assert est.total_monthly_usd > 0


class TestServerlessApi:
    """Scenario (b): Lambda + DynamoDB + S3 + SQS."""

    def test_r17b_component_mix(self) -> None:
        run = run_scenario("serverless_api", SOURCE)
        kinds = {component.kind for component in run.design.components}
        assert {
            ComponentKind.LAMBDA_FUNCTION,
            ComponentKind.DYNAMODB_TABLE,
            ComponentKind.S3_BUCKET,
            ComponentKind.SQS_QUEUE,
        } <= kinds

    def test_r17b_serverless_tables_are_exercised(self) -> None:
        run = run_scenario("serverless_api", SOURCE)
        est = estimate(run.design, SOURCE)
        priced_kinds = {p.kind for p in est.priced}
        unpriced_kinds = {u.kind for u in est.unpriced}
        assert (priced_kinds | unpriced_kinds) >= {
            ComponentKind.LAMBDA_FUNCTION,
            ComponentKind.DYNAMODB_TABLE,
        }


class TestVagueUserForcedComplete:
    """Scenario (c): the R11 8-turn cap."""

    @pytest.fixture(scope="class")
    def run_c(self) -> EvalRun:
        return run_scenario("vague_user_forced_complete", SOURCE)

    def test_r17c_exactly_eight_interview_calls(self, run_c: EvalRun) -> None:
        assert run_c.tool_sequence.count("interview_turn") == MAX_INTERVIEW_TURNS
        assert run_c.session.interview_turns == MAX_INTERVIEW_TURNS

    def test_r17c_no_ninth_interview_call(self, run_c: EvalRun) -> None:
        tools = run_c.tool_sequence
        assert tools[MAX_INTERVIEW_TURNS] == "candidate_set"

    def test_r17c_forced_complete_assumption_string(self, run_c: EvalRun) -> None:
        requirements = run_c.session.requirements
        assert requirements.forced_complete is True
        assert requirements.assumptions[-1] == FORCED_COMPLETE_ASSUMPTION
        assert requirements.assumptions.count(FORCED_COMPLETE_ASSUMPTION) == 1

    def test_r17c_scenario_declares_the_path(self, run_c: EvalRun) -> None:
        assert run_c.scenario.expects_forced_complete is True
        assert len(run_c.scenario.interview) == MAX_INTERVIEW_TURNS

    def test_r17c_pending_question_discarded(self, run_c: EvalRun) -> None:
        assert run_c.session.transcript[-1].role == "user"

    def test_r17c_forced_assumption_reaches_later_prompts(self, run_c: EvalRun) -> None:
        candidates_prompt = run_c.client.calls[MAX_INTERVIEW_TURNS].system
        assert FORCED_COMPLETE_ASSUMPTION in candidates_prompt


class TestRepairRetry:
    """Scenario (d): CANDIDATES first returns an invalid payload, then repairs."""

    @pytest.fixture(scope="class")
    def run_d(self) -> EvalRun:
        return run_scenario("repair_retry", SOURCE)

    def test_r17d_exactly_two_candidate_set_calls(self, run_d: EvalRun) -> None:
        assert run_d.tool_sequence.count("candidate_set") == 2
        assert run_d.tool_sequence.count("selection") == 1
        assert run_d.tool_sequence.count("final_design") == 1

    def test_r17d_second_call_carries_the_r4_repair_template(self, run_d: EvalRun) -> None:
        candidate_calls = [c for c in run_d.client.calls if c.tool_choice == "candidate_set"]
        first, second = candidate_calls
        repair = second.messages[-1]
        assert repair.role == "user"
        assert repair.content.startswith(
            "Your previous response did not produce a valid candidate_set tool call."
        )
        assert "Problems:" in repair.content
        assert "Call the candidate_set tool again with a corrected payload" in " ".join(
            repair.content.split()
        )
        # the failing assistant turn precedes the repair ask; the rest is unchanged
        assert second.messages[-2].role == "assistant"
        assert second.messages[: len(first.messages)] == first.messages
        assert second.system == first.system
        assert second.tool_choice == first.tool_choice == "candidate_set"

    def test_r17d_repair_problem_line_names_the_count_rule(self, run_d: EvalRun) -> None:
        candidate_calls = [c for c in run_d.client.calls if c.tool_choice == "candidate_set"]
        repair = candidate_calls[1].messages[-1].content
        problems = [line for line in repair.splitlines() if line.startswith("- ")]
        assert problems
        assert any(line.startswith("- options") for line in problems)

    def test_r17d_final_candidate_set_is_the_repaired_one(self, run_d: EvalRun) -> None:
        assert 2 <= len(run_d.candidates.options) <= 3
        assert run_d.scenario.expects_repair is True


class TestDeliverablesRenderAC9:
    """AC9: for every golden scenario the three deliverables render, and no
    component of the final design is dropped on the way into either of them."""

    @staticmethod
    def _main_tf(run: EvalRun) -> str:
        raw = build_bundle(run.session, SOURCE).terraform_zip
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            return zf.read(MAIN_TF).decode("utf-8")

    def test_ac9_all_three_deliverables_render(self, run: EvalRun) -> None:
        bundle = build_bundle(run.session, SOURCE)
        mapping = bundle.as_mapping()
        assert set(mapping) == set(DELIVERABLE_NAMES)
        assert bundle.architecture_md.startswith("# ")
        assert bundle.cost_estimate_md.startswith("# Monthly cost estimate")
        with zipfile.ZipFile(io.BytesIO(bundle.terraform_zip)) as zf:
            assert zf.testzip() is None
            assert [info.filename for info in zf.infolist()] == list(ZIP_ENTRY_ORDER)

    def test_ac9_every_component_appears_in_the_cost_document(self, run: EvalRun) -> None:
        """Priced or unpriced — R23 forbids silently dropping one, and R26's
        renderer must carry that through to the page."""
        cost_md = build_bundle(run.session, SOURCE).cost_estimate_md
        est = estimate(run.design, SOURCE)
        priced = {entry.name for entry in est.priced}
        unpriced = {entry.name for entry in est.unpriced}
        for component in run.design.components:
            assert component.name in priced | unpriced, component.name
            row = f"| {escape(component.name)} | {component.kind.value} |"
            assert row in cost_md, component.name

    def test_ac9_unpriced_components_carry_a_reason_in_the_document(
        self, run: EvalRun
    ) -> None:
        cost_md = build_bundle(run.session, SOURCE).cost_estimate_md
        est = estimate(run.design, SOURCE)
        if not est.unpriced:
            assert "## Unpriced components" not in cost_md
            return
        assert "## Unpriced components" in cost_md
        section = cost_md.split("## Unpriced components")[1].split("## Not included")[0]
        for entry in est.unpriced:
            assert escape(entry.name) in section
        rows = [line for line in section.splitlines() if line.startswith("| ")]
        assert len(rows) == len(est.unpriced) + 2  # header + separator

    def test_ac9_every_component_has_a_terraform_resource_or_stub(
        self, run: EvalRun
    ) -> None:
        main_tf = self._main_tf(run)
        component_identifiers = identifiers(run.design.components)
        assert len(component_identifiers) == len(run.design.components)
        for component, identifier in zip(
            run.design.components, component_identifiers, strict=True
        ):
            assert IDENTIFIER_PATTERN.match(identifier), identifier
            if component.kind is ComponentKind.OTHER:
                # R27: a marked stub comment, never a resource block.
                assert f"# STUB: no Terraform template for component {identifier}" in main_tf
                assert f'"{identifier}" {{' not in main_tf
            else:
                assert f'"{identifier}" {{' in main_tf, identifier

    def test_ac9_resource_blocks_match_the_non_other_components(
        self, run: EvalRun
    ) -> None:
        """No stray blocks either: the skeleton renders exactly what the design
        contains, in component order."""
        main_tf = self._main_tf(run)
        emitted = [
            line.split('"')[3]
            for line in main_tf.splitlines()
            if line.startswith("resource ")
        ]
        expected = [
            identifier
            for component, identifier in zip(
                run.design.components, identifiers(run.design.components), strict=True
            )
            if component.kind is not ComponentKind.OTHER
        ]
        assert emitted == expected

    def test_ac9_component_names_appear_in_the_architecture_document(
        self, run: EvalRun
    ) -> None:
        architecture_md = build_bundle(run.session, SOURCE).architecture_md
        section = architecture_md.split("## Components")[1].split("## Well-Architected")[0]
        rows = [line for line in section.splitlines() if line.startswith("| ")]
        assert len(rows) == len(run.design.components) + 2  # header + separator
        for component in run.design.components:
            assert escape(component.name) in section

    def test_ac9_deliverables_are_deterministic_per_scenario(self, run: EvalRun) -> None:
        assert build_bundle(run.session, SOURCE) == build_bundle(run.session, SOURCE)


class TestScenarioFilesAsData:
    @pytest.mark.parametrize("name", SCENARIO_NAMES)
    def test_r17_scenario_name_matches_its_file(self, name: str) -> None:
        assert load_scenario(name).name == name

    def test_r17_exactly_the_four_pinned_scenarios(self) -> None:
        assert SCENARIO_NAMES == (
            "three_tier_web_app",
            "serverless_api",
            "vague_user_forced_complete",
            "repair_retry",
        )
