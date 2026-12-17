"""R15: the FinalDesign model and the five-pillar Well-Architected review."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from draftsmith.core.errors import StageError
from draftsmith.core.models import (
    FinalDesign,
    PillarReview,
    WellArchitectedReview,
)
from draftsmith.llm.fixture import FixtureLLMClient, tool_response
from draftsmith.llm.structured import RequestParts, StructuredCaller, tool_name_for

from .conftest import design_payload

PARTS = RequestParts(system="prompt")

PILLARS = (
    "operational_excellence",
    "security",
    "reliability",
    "performance_efficiency",
    "cost_optimization",
)


class TestPillars:
    def test_r15_review_has_exactly_the_five_pinned_pillars(self) -> None:
        assert tuple(WellArchitectedReview.model_fields) == PILLARS

    @pytest.mark.parametrize("pillar", PILLARS)
    def test_r15_missing_pillar_rejected(self, pillar: str) -> None:
        payload = design_payload()["well_architected"]
        del payload[pillar]
        with pytest.raises(ValidationError):
            WellArchitectedReview.model_validate(payload)

    def test_r15_extra_pillar_is_ignored_not_stored(self) -> None:
        """The review model keeps pydantic's default extra policy (A-e6/S1):
        an invented sixth pillar is dropped rather than stored."""
        payload = design_payload()["well_architected"]
        payload["sustainability"] = {"notes": "n", "risks": []}
        review = WellArchitectedReview.model_validate(payload)
        assert not hasattr(review, "sustainability")

    def test_r15_all_five_pillars_present_and_typed(self) -> None:
        review = WellArchitectedReview.model_validate(design_payload()["well_architected"])
        for pillar in PILLARS:
            assert isinstance(getattr(review, pillar), PillarReview)

    def test_r15_pillar_notes_required_risks_default_empty(self) -> None:
        assert PillarReview(notes="n").risks == []
        with pytest.raises(ValidationError):
            PillarReview(risks=["r"])  # type: ignore[call-arg]

    def test_r15_pillar_risks_keep_order(self) -> None:
        assert PillarReview(notes="n", risks=["b", "a"]).risks == ["b", "a"]

    def test_r15_pillar_field_order_matches_the_render_order(self) -> None:
        """R25 renders the five pillars in this fixed order."""
        assert list(WellArchitectedReview.model_fields) == list(PILLARS)


class TestFinalDesignFields:
    def test_r15_valid_design_accepted(self) -> None:
        design = FinalDesign.model_validate(design_payload())
        assert design.title and design.overview
        assert design.region == "us-east-1"
        assert len(design.components) == 1

    @pytest.mark.parametrize(
        "field", ["title", "overview", "region", "components", "well_architected"]
    )
    def test_r15_required_fields(self, field: str) -> None:
        payload = design_payload()
        del payload[field]
        with pytest.raises(ValidationError):
            FinalDesign.model_validate(payload)

    def test_r15_at_least_one_component_required(self) -> None:
        with pytest.raises(ValidationError):
            FinalDesign.model_validate(design_payload(components=[]))

    def test_r15_many_components_accepted_in_order(self) -> None:
        components: list[dict[str, Any]] = [
            {
                "kind": "ec2_instance",
                "name": f"web-{index}",
                "summary": "s",
                "instance_type": "t3.micro",
                "count": 1,
            }
            for index in range(5)
        ]
        design = FinalDesign.model_validate(design_payload(components=components))
        assert [component.name for component in design.components] == [
            f"web-{index}" for index in range(5)
        ]

    def test_r15_invalid_component_rejects_the_whole_design(self) -> None:
        bad = [{"kind": "ec2_instance", "name": "n", "summary": "s"}]  # no instance_type
        with pytest.raises(ValidationError):
            FinalDesign.model_validate(design_payload(components=bad))

    @pytest.mark.parametrize(
        "region",
        ["us-east-1", "ap-southeast-4", "Mars-Central-1", "", "not a region", "x" * 300],
    )
    def test_r15_region_is_free_string_at_model_time(self, region: str) -> None:
        """R24 validates the region at cost time and downgrades rather than
        raising, so the model layer must accept anything."""
        assert FinalDesign.model_validate(design_payload(region=region)).region == region

    @pytest.mark.parametrize("bad", [None, 42, ["us-east-1"]])
    def test_r15_region_must_be_a_string(self, bad: Any) -> None:
        with pytest.raises(ValidationError):
            FinalDesign.model_validate(design_payload(region=bad))

    def test_r15_tool_name_is_final_design(self) -> None:
        assert tool_name_for(FinalDesign) == "final_design"

    def test_r15_free_text_title_and_overview_kept_verbatim(self) -> None:
        payload = design_payload()
        payload["title"] = "Design | with `markdown` [links](x)"
        assert FinalDesign.model_validate(payload).title == payload["title"]


class TestRepairPath:
    @pytest.mark.parametrize(
        ("mutate", "label"),
        [
            (lambda p: p.pop("well_architected"), "missing_review"),
            (lambda p: p["well_architected"].pop("security"), "missing_pillar"),
            (lambda p: p.update(components=[]), "no_components"),
            (lambda p: p.pop("region"), "missing_region"),
        ],
    )
    def test_r15_invalid_designs_repair_then_fail_closed(
        self, mutate: Any, label: str
    ) -> None:
        payload = design_payload()
        mutate(payload)
        bad = tool_response(FinalDesign, payload)
        client = FixtureLLMClient([bad, bad])
        with pytest.raises(StageError) as excinfo:
            StructuredCaller("DESIGN").call(client, PARTS, FinalDesign)
        assert excinfo.value.stage == "DESIGN"
        assert excinfo.value.retryable is True
        assert len(client.calls) == 2

    def test_r15_missing_pillar_names_the_pillar_in_the_repair_prompt(self) -> None:
        payload = design_payload()
        del payload["well_architected"]["reliability"]
        bad = tool_response(FinalDesign, payload)
        client = FixtureLLMClient([bad, bad])
        with pytest.raises(StageError):
            StructuredCaller("DESIGN").call(client, PARTS, FinalDesign)
        repair = client.calls[1].messages[-1].content
        assert "- well_architected.reliability: Field required" in repair

    def test_r15_invalid_then_valid_repairs_successfully(self) -> None:
        payload = design_payload()
        payload["components"] = []
        client = FixtureLLMClient(
            [tool_response(FinalDesign, payload), tool_response(FinalDesign, design_payload())]
        )
        design = StructuredCaller("DESIGN").call(client, PARTS, FinalDesign)
        assert len(design.components) == 1
