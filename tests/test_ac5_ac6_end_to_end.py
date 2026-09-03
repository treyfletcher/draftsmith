"""AC5/AC6: the full web session end to end, and byte-identical deliverables.

AC5 drives a real ``TestClient`` from ``POST /api/sessions`` to all three
downloads and then asserts the increment-3 deliverable contract *through HTTP*:
every ``FinalDesign`` component appears in ``cost-estimate.md`` priced or
unpriced, and has a Terraform resource or an ``other`` stub.

AC6 compares raw bytes across a regenerated bundle, across two independent app
instances, and across separate interpreters under differing ``PYTHONHASHSEED``.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from draftsmith.core.models import ComponentKind
from draftsmith.deliverables.bundle import DELIVERABLE_NAMES, ZIP_ENTRY_ORDER
from draftsmith.deliverables.escape import escape
from draftsmith.deliverables.terraform import IDENTIFIER_PATTERN, MAIN_TF, identifiers
from draftsmith.web.store import InMemorySessionStore

from .web_helpers import (
    DEFAULT_SCENARIO,
    app_client,
    assert_security_headers,
    drive_to_complete,
    scenario,
    user_messages,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

#: Every scenario whose script drives a complete session through the API.
E2E_SCENARIOS = ("three_tier_web_app", "serverless_api", "repair_retry")


def download_all(http, session_id: str) -> dict[str, bytes]:
    artifacts: dict[str, bytes] = {}
    for name in DELIVERABLE_NAMES:
        response = http.get(f"/api/sessions/{session_id}/deliverables/{name}")
        assert response.status_code == 200, (name, response.text)
        assert_security_headers(response)
        artifacts[name] = response.content
    return artifacts


class TestFullSessionAC5:
    @pytest.mark.parametrize("name", E2E_SCENARIOS)
    def test_ac5_create_to_download_is_all_2xx_with_the_pinned_progression(
        self, name: str
    ) -> None:
        stages: list[str] = []
        with app_client(scenario_name=name) as (http, _, _):
            created = http.post("/api/sessions")
            assert created.status_code == 201
            assert_security_headers(created)
            view = created.json()
            stages.append(view["stage"])
            session_id = view["session_id"]

            for message in user_messages(name):
                response = http.post(
                    f"/api/sessions/{session_id}/messages", json={"message": message}
                )
                assert response.status_code == 200, response.text
                assert_security_headers(response)
                view = response.json()
                stages.append(view["stage"])

            selected = http.post(
                f"/api/sessions/{session_id}/select",
                json={"candidate_id": scenario(name).candidate_id},
            )
            assert selected.status_code == 200
            stages.append(selected.json()["stage"])

            generated = http.post(f"/api/sessions/{session_id}/deliverables")
            assert generated.status_code == 200
            assert generated.json()["deliverables_ready"] is True

            artifacts = download_all(http, session_id)

        assert stages[0] == "INTERVIEW"
        assert stages[-2] == "SELECTION"
        assert stages[-1] == "COMPLETE"
        # monotone: never back to an earlier stage
        order = {"INTERVIEW": 0, "SELECTION": 1, "COMPLETE": 2}
        assert [order[stage] for stage in stages] == sorted(order[s] for s in stages)
        assert set(artifacts) == set(DELIVERABLE_NAMES)
        assert all(artifacts.values())

    @pytest.mark.parametrize("name", E2E_SCENARIOS)
    def test_ac5_the_zip_unpacks_to_the_three_terraform_files(self, name: str) -> None:
        with app_client(scenario_name=name) as (http, _, _):
            view = drive_to_complete(http, name)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            raw = http.get(f"/api/sessions/{session_id}/deliverables/terraform.zip").content
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            assert zf.testzip() is None
            assert [info.filename for info in zf.infolist()] == list(ZIP_ENTRY_ORDER)
            assert set(ZIP_ENTRY_ORDER) == {
                "terraform/versions.tf",
                "terraform/variables.tf",
                "terraform/main.tf",
            }

    @pytest.mark.parametrize("name", E2E_SCENARIOS)
    def test_ac5_every_component_is_priced_or_unpriced_in_the_cost_document(
        self, name: str
    ) -> None:
        """The increment-3 contract, re-asserted through the HTTP surface: the
        API must not be able to serve a cost document that dropped one."""
        with app_client(scenario_name=name) as (http, _, _):
            view = drive_to_complete(http, name)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            cost = http.get(
                f"/api/sessions/{session_id}/deliverables/cost-estimate.md"
            ).text
        components = view["design"]["components"]
        assert components
        priced = cost.split("## Components")[1].split("**Total")[0]
        unpriced = (
            cost.split("## Unpriced components")[1].split("## Not included")[0]
            if "## Unpriced components" in cost
            else ""
        )
        for component in components:
            row = f"| {escape(component['name'])} | {component['kind']} |"
            assert row in priced or row in unpriced, component["name"]

    @pytest.mark.parametrize("name", E2E_SCENARIOS)
    def test_ac5_every_component_has_a_terraform_resource_or_stub(self, name: str) -> None:
        with app_client(scenario_name=name) as (http, _, store):
            view = drive_to_complete(http, name)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            raw = http.get(f"/api/sessions/{session_id}/deliverables/terraform.zip").content
            stored = store.get(session_id)
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            main_tf = zf.read(MAIN_TF).decode("utf-8")
        assert stored is not None and stored.design is not None
        components = stored.design.components
        # The view's component list is what the page shows; the stored model is
        # what the renderer saw. They must describe the same components.
        assert [component.name for component in components] == [
            component["name"] for component in view["design"]["components"]
        ]
        for component, identifier in zip(
            components, identifiers(components), strict=True
        ):
            assert IDENTIFIER_PATTERN.match(identifier), identifier
            if component.kind is ComponentKind.OTHER:
                assert f"# STUB: no Terraform template for component {identifier}" in main_tf
                assert f'"{identifier}" {{' not in main_tf
            else:
                assert f'"{identifier}" {{' in main_tf, identifier

    @pytest.mark.parametrize("name", E2E_SCENARIOS)
    def test_ac5_the_architecture_document_names_every_component(self, name: str) -> None:
        with app_client(scenario_name=name) as (http, _, _):
            view = drive_to_complete(http, name)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            architecture = http.get(
                f"/api/sessions/{session_id}/deliverables/architecture.md"
            ).text
        section = architecture.split("## Components")[1].split("## Well-Architected")[0]
        for component in view["design"]["components"]:
            assert escape(component["name"]) in section

    def test_ac5_the_downloads_match_what_the_renderer_produces_directly(self) -> None:
        """The HTTP layer serves the bundle verbatim: no re-encoding, no BOM,
        no trailing whitespace introduced in transit."""
        from draftsmith.deliverables.bundle import build_bundle
        from draftsmith.pricing.snapshot import SnapshotPricingSource

        with app_client() as (http, _, store):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            artifacts = download_all(http, session_id)
            stored = store.get(session_id)
        assert stored is not None
        direct = build_bundle(stored, SnapshotPricingSource())
        assert artifacts["architecture.md"] == direct.architecture_md.encode("utf-8")
        assert artifacts["cost-estimate.md"] == direct.cost_estimate_md.encode("utf-8")
        assert artifacts["terraform.zip"] == direct.terraform_zip


class TestDeterminismAC6:
    def test_ac6_regeneration_returns_byte_identical_artifacts(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            first = download_all(http, session_id)
            http.post(f"/api/sessions/{session_id}/deliverables")
            second = download_all(http, session_id)
        assert first == second

    def test_ac6_repeated_downloads_are_byte_identical(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            digests = {
                tuple(
                    hashlib.sha256(value).hexdigest()
                    for value in download_all(http, session_id).values()
                )
                for _ in range(5)
            }
        assert len(digests) == 1

    def test_ac6_two_independent_app_instances_agree(self) -> None:
        """Separate apps, separate stores, separate session ids: the artifacts
        must still be identical byte for byte."""
        runs = []
        for _ in range(2):
            with app_client(store=InMemorySessionStore()) as (http, _, _):
                view = drive_to_complete(http)
                session_id = view["session_id"]
                http.post(f"/api/sessions/{session_id}/deliverables")
                runs.append(download_all(http, session_id))
        assert runs[0] == runs[1]

    def test_ac6_the_session_id_does_not_leak_into_any_artifact(self) -> None:
        """Two runs only agree because the server-generated id is nowhere in
        the output; pin that directly rather than inferring it."""
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            artifacts = download_all(http, session_id)
        for name, content in artifacts.items():
            assert session_id.encode() not in content, name

    DATE_LIKE = re.compile(
        r"\d{4}-\d{2}-\d{2}|\d{2}:\d{2}(:\d{2})?|\d{2}/\d{2}/\d{4}|\b(19|20)\d{2}\b"
    )

    def test_r46_no_wall_clock_timestamp_in_any_served_artifact(self) -> None:
        from draftsmith.pricing.snapshot import SnapshotPricingSource

        meta = SnapshotPricingSource().meta
        allowed = {meta.snapshot_date, meta.snapshot_date.split("-")[0]}
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            artifacts = download_all(http, session_id)
        for name in ("architecture.md", "cost-estimate.md"):
            text = artifacts[name].decode("utf-8")
            found = {match.group(0) for match in self.DATE_LIKE.finditer(text)}
            assert found <= allowed, (name, found - allowed)

    def test_r46_the_zip_entries_carry_the_dos_epoch_not_a_clock(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            raw = http.get(f"/api/sessions/{session_id}/deliverables/terraform.zip").content
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            for info in zf.infolist():
                assert info.date_time == (1980, 1, 1, 0, 0, 0), info.filename
                assert info.extra == b""


SUBPROCESS_SCRIPT = """
import hashlib, json, sys
sys.path.insert(0, {root!r})
from fastapi.testclient import TestClient
from tests.web_helpers import build, scenario, user_messages

app, _, _ = build()
with TestClient(app) as http:
    session_id = http.post("/api/sessions").json()["session_id"]
    for message in user_messages():
        http.post("/api/sessions/" + session_id + "/messages", json={{"message": message}})
    http.post("/api/sessions/" + session_id + "/select",
              json={{"candidate_id": scenario().candidate_id}})
    http.post("/api/sessions/" + session_id + "/deliverables")
    digests = {{}}
    for name in ("architecture.md", "cost-estimate.md", "terraform.zip"):
        content = http.get(
            "/api/sessions/" + session_id + "/deliverables/" + name).content
        digests[name] = hashlib.sha256(content).hexdigest()
print(json.dumps({{"digests": digests, "hashseed": sys.flags.hash_randomization}}))
"""


def run_in_subprocess(hashseed: str) -> dict[str, object]:
    env = dict(os.environ, PYTHONHASHSEED=hashseed)
    completed = subprocess.run(
        [sys.executable, "-c", SUBPROCESS_SCRIPT.format(root=str(REPO_ROOT))],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        env=env,
        check=True,
        timeout=180,
    )
    return json.loads(completed.stdout.strip().splitlines()[-1])


class TestCrossProcessDeterminismAC6:
    @pytest.fixture(scope="class")
    def results(self) -> list[dict[str, object]]:
        return [run_in_subprocess(seed) for seed in ("0", "1", "12345")]

    def test_ac6_all_hash_seeds_produce_the_same_artifacts(
        self, results: list[dict[str, object]]
    ) -> None:
        digests = [json.dumps(result["digests"], sort_keys=True) for result in results]
        assert len(set(digests)) == 1, digests

    def test_ac6_hash_randomization_was_really_varied(
        self, results: list[dict[str, object]]
    ) -> None:
        """Guard against a vacuous pass."""
        assert [result["hashseed"] for result in results] == [0, 1, 1]

    def test_ac6_the_subprocess_matches_this_process(
        self, results: list[dict[str, object]]
    ) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            local = {
                name: hashlib.sha256(content).hexdigest()
                for name, content in download_all(http, session_id).items()
            }
        assert results[0]["digests"] == local


class TestScenarioCoverageAC5:
    def test_ac5_the_default_scenario_is_a_full_three_tier_design(self) -> None:
        assert DEFAULT_SCENARIO == "three_tier_web_app"
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
        kinds = {component["kind"] for component in view["design"]["components"]}
        assert {"load_balancer", "ec2_instance", "rds_instance"} <= kinds

    def test_ac5_the_serverless_scenario_exercises_the_other_stub_path(self) -> None:
        with app_client(scenario_name="serverless_api") as (http, _, _):
            view = drive_to_complete(http, "serverless_api")
        kinds = [component["kind"] for component in view["design"]["components"]]
        assert "other" in kinds, "this scenario is what covers the R27 stub branch"

    def test_ac5_the_repair_scenario_costs_one_extra_llm_call(self) -> None:
        with app_client(scenario_name="repair_retry") as (http, llm, _):
            drive_to_complete(http, "repair_retry")
            assert [call.tool_choice for call in llm.calls].count("candidate_set") == 2
