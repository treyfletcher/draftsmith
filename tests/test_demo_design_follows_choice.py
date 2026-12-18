"""The demo provider must design the approach the user picked.

SELECTION is its own stage so that the user's choice becomes an input to
DESIGN. The demo provider used to echo the chosen id back, state in its
rationale that "the option you chose is carried through to the design", and
then answer DESIGN with one constant whatever was chosen. The quickstart test
selected the second candidate and asserted only that three non-empty files
came back, so nothing could notice.

These tests assert on what the choice *changes*: the design, the cost estimate
and the Terraform.
"""

from __future__ import annotations

import io
import re
import zipfile
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from draftsmith.core.models import FinalDesign, StageId
from draftsmith.llm.client import LLMRequest, LLMResponse, Message, ToolSpec
from draftsmith.web.app import create_app
from draftsmith.web.provider import (
    DEMO_CANDIDATES,
    DEMO_DESIGNS,
    DEMO_DISCLOSURE,
    DESIGN_CHOSEN_ID_PATTERN,
    DemoLLMClient,
    create_app_from_env,
)
from draftsmith.web.store import InMemorySessionStore

CANDIDATE_IDS = [str(option["id"]) for option in DEMO_CANDIDATES["options"]]
FIRST_ID = CANDIDATE_IDS[0]

#: What each choice must and must not produce. Kinds are the design's component
#: kinds; resources are Terraform resource types in the rendered skeleton.
EXPECTED: dict[str, dict[str, set[str]]] = {
    "three-tier": {
        "kinds": {"ec2_instance", "rds_instance", "load_balancer"},
        "absent_kinds": {"lambda_function", "dynamodb_table"},
        "resources": {"aws_instance", "aws_db_instance"},
        "absent_resources": {"aws_lambda_function", "aws_dynamodb_table"},
    },
    "serverless": {
        "kinds": {"lambda_function", "dynamodb_table", "s3_bucket"},
        "absent_kinds": {"ec2_instance", "rds_instance", "nat_gateway"},
        "resources": {"aws_lambda_function", "aws_dynamodb_table", "aws_s3_bucket"},
        "absent_resources": {"aws_instance", "aws_db_instance", "aws_nat_gateway"},
    },
}


def design_request(system: str) -> LLMRequest:
    return LLMRequest(
        system=system,
        messages=[Message(role="user", content="Produce the final design.")],
        tools=[ToolSpec(name="final_design", description="d", input_schema={"type": "object"})],
        tool_choice="final_design",
    )


def demo_design_for(system: str) -> dict[str, Any]:
    return DemoLLMClient().complete(design_request(system)).tool_calls[0].input


def run_demo(http: TestClient, candidate_id: str) -> dict[str, Any]:
    """Drive the demo to COMPLETE having chosen ``candidate_id``; return the view."""
    session_id = http.post("/api/sessions").json()["session_id"]
    view: dict[str, Any] = {}
    for _ in range(4):
        view = http.post(f"/api/sessions/{session_id}/messages", json={"message": "x"}).json()
        if view["stage"] != StageId.INTERVIEW.value:
            break
    assert view["stage"] == StageId.SELECTION.value
    selected = http.post(f"/api/sessions/{session_id}/select", json={"candidate_id": candidate_id})
    assert selected.status_code == 200, selected.text
    view = selected.json()
    assert view["stage"] == StageId.COMPLETE.value
    return view


def deliverables(http: TestClient, session_id: str) -> dict[str, bytes]:
    assert http.post(f"/api/sessions/{session_id}/deliverables").status_code == 200
    return {
        name: http.get(f"/api/sessions/{session_id}/deliverables/{name}").content
        for name in ("architecture.md", "cost-estimate.md", "terraform.zip")
    }


def terraform_text(bundle: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
        return "\n".join(archive.read(name).decode("utf-8") for name in sorted(archive.namelist()))


def monthly_total(cost_markdown: bytes) -> Decimal:
    match = re.search(r"\*\*Total: ([0-9.]+) USD per month\*\*", cost_markdown.decode("utf-8"))
    assert match, "the cost estimate states a total"
    return Decimal(match.group(1))


class TestTheDesignTable:
    def test_every_offered_candidate_has_a_design_and_nothing_else_does(self) -> None:
        """A candidate with no design behind it would silently get the fallback."""
        assert set(DEMO_DESIGNS) == set(CANDIDATE_IDS)

    def test_this_file_covers_every_candidate(self) -> None:
        """The premise of the parametrized tests below."""
        assert set(EXPECTED) == set(CANDIDATE_IDS)

    @pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
    def test_each_design_is_a_valid_final_design(self, candidate_id: str) -> None:
        FinalDesign.model_validate(DEMO_DESIGNS[candidate_id])

    def test_the_designs_differ_in_their_components(self) -> None:
        kinds = [
            sorted(component["kind"] for component in DEMO_DESIGNS[candidate_id]["components"])
            for candidate_id in CANDIDATE_IDS
        ]
        assert len({tuple(k) for k in kinds}) == len(CANDIDATE_IDS)

    @pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
    def test_each_design_discloses_that_it_is_demo_output(self, candidate_id: str) -> None:
        descriptions = [
            component.get("description") for component in DEMO_DESIGNS[candidate_id]["components"]
        ]
        assert DEMO_DISCLOSURE in descriptions


class TestTheDemoClientReadsTheChoice:
    @pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
    def test_it_answers_with_the_selected_candidates_design(self, candidate_id: str) -> None:
        system = f"Preamble.\n\nSelected option: Some title ({candidate_id})\n\nMore."
        assert demo_design_for(system) == DEMO_DESIGNS[candidate_id]

    def test_a_title_containing_parentheses_does_not_confuse_it(self) -> None:
        system = "Selected option: Serverless (Lambda) API (serverless)\n"
        assert demo_design_for(system) == DEMO_DESIGNS["serverless"]

    def test_a_missing_line_falls_back_to_the_first_candidate(self) -> None:
        assert demo_design_for("no such line here") == DEMO_DESIGNS[FIRST_ID]

    def test_an_unknown_id_falls_back_to_the_first_candidate(self) -> None:
        assert demo_design_for("Selected option: Mystery (no-such-id)\n") == DEMO_DESIGNS[FIRST_ID]


class RecordingClient:
    """Delegates to the demo client and keeps every request it was sent."""

    def __init__(self) -> None:
        self.requests: list[LLMRequest] = []
        self._inner = DemoLLMClient()

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        return self._inner.complete(request)


class TestThePatternMatchesTheRealPrompt:
    """The unit tests above feed the client a line this file wrote. This one
    feeds it the prompt the DESIGN stage really renders, so a change to the
    template cannot leave the pattern matching nothing and every demo design
    quietly becoming the fallback."""

    @pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
    def test_the_rendered_design_prompt_names_the_chosen_id(self, candidate_id: str) -> None:
        recorder = RecordingClient()
        with TestClient(create_app(recorder, InMemorySessionStore())) as http:
            run_demo(http, candidate_id)
        design_prompts = [r.system for r in recorder.requests if r.tool_choice == "final_design"]
        assert len(design_prompts) == 1
        matches = DESIGN_CHOSEN_ID_PATTERN.findall(design_prompts[0])
        assert matches == [candidate_id]


class TestTheChoiceReachesEveryDeliverable:
    @pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
    def test_the_design_has_the_chosen_approachs_components(self, candidate_id: str) -> None:
        with TestClient(create_app_from_env({}, InMemorySessionStore())) as http:
            view = run_demo(http, candidate_id)
        kinds = {component["kind"] for component in view["design"]["components"]}
        assert EXPECTED[candidate_id]["kinds"] <= kinds
        assert not (EXPECTED[candidate_id]["absent_kinds"] & kinds)

    @pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
    def test_the_terraform_declares_the_chosen_approachs_resources(self, candidate_id: str) -> None:
        with TestClient(create_app_from_env({}, InMemorySessionStore())) as http:
            view = run_demo(http, candidate_id)
            hcl = terraform_text(deliverables(http, view["session_id"])["terraform.zip"])
        declared = set(re.findall(r'^resource "([a-z0-9_]+)"', hcl, flags=re.MULTILINE))
        assert EXPECTED[candidate_id]["resources"] <= declared
        assert not (EXPECTED[candidate_id]["absent_resources"] & declared)

    @pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
    def test_the_architecture_document_carries_the_disclosure(self, candidate_id: str) -> None:
        with TestClient(create_app_from_env({}, InMemorySessionStore())) as http:
            view = run_demo(http, candidate_id)
            document = deliverables(http, view["session_id"])["architecture.md"].decode("utf-8")
        assert DEMO_DISCLOSURE in document
        assert view["design"]["title"] in document

    def test_the_two_choices_produce_different_deliverables(self) -> None:
        produced: dict[str, dict[str, bytes]] = {}
        for candidate_id in CANDIDATE_IDS:
            with TestClient(create_app_from_env({}, InMemorySessionStore())) as http:
                view = run_demo(http, candidate_id)
                produced[candidate_id] = deliverables(http, view["session_id"])
        first, second = (produced[candidate_id] for candidate_id in CANDIDATE_IDS[:2])
        for name in ("architecture.md", "cost-estimate.md", "terraform.zip"):
            assert first[name] != second[name], name

    def test_the_serverless_sample_prices_its_components_and_costs_less(self) -> None:
        """Both totals are read from the rendered estimates, not written here.
        The serverless sample bills per request; at its sample volumes it must
        come out below a design that pays for idle servers around the clock —
        and above zero, or its components were not priced at all."""
        totals: dict[str, Decimal] = {}
        for candidate_id in CANDIDATE_IDS:
            with TestClient(create_app_from_env({}, InMemorySessionStore())) as http:
                view = run_demo(http, candidate_id)
                totals[candidate_id] = monthly_total(
                    deliverables(http, view["session_id"])["cost-estimate.md"]
                )
        assert Decimal(0) < totals["serverless"] < totals["three-tier"]

    @pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
    def test_every_component_of_a_priced_kind_is_priced(self, candidate_id: str) -> None:
        """A total above zero does not show this: one priced row is enough to
        make a sum positive. The demo's sizes and volumes are fixed samples, so
        nothing of a priced kind may land in the unpriced table — only the
        `other` components, which no snapshot can price."""
        with TestClient(create_app_from_env({}, InMemorySessionStore())) as http:
            view = run_demo(http, candidate_id)
            estimate = deliverables(http, view["session_id"])["cost-estimate.md"].decode("utf-8")
        priced, _, unpriced = estimate.partition("## Unpriced components")
        row = re.compile(r"^\| (?P<name>[^|]+) \| (?P<kind>[a-z0-9_]+) \| ", re.MULTILINE)
        priced_names = {m["name"] for m in row.finditer(priced)}
        unpriced_kinds = {m["kind"] for m in row.finditer(unpriced.split("\n## ")[0])}
        expected_priced = {
            component["name"]
            for component in view["design"]["components"]
            if component["kind"] != "other"
        }
        assert expected_priced, "the design has components of priced kinds"
        assert priced_names == expected_priced
        assert unpriced_kinds == {"other"}

    @pytest.mark.parametrize("candidate_id", CANDIDATE_IDS)
    def test_r46_each_choice_is_byte_identical_run_to_run(self, candidate_id: str) -> None:
        runs: list[dict[str, bytes]] = []
        for _ in range(2):
            with TestClient(create_app_from_env({}, InMemorySessionStore())) as http:
                view = run_demo(http, candidate_id)
                runs.append(deliverables(http, view["session_id"]))
        assert runs[0] == runs[1]
