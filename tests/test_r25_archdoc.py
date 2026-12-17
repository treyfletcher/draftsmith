"""R25: the architecture.md renderer — fixed section order and content.

Also pins R46's "no wall-clock timestamps anywhere": the only date-like token
in any rendered artifact is the pricing snapshot's own date.
"""

from __future__ import annotations

import re

import pytest

from draftsmith import __version__
from draftsmith.core.engine import FORCED_COMPLETE_ASSUMPTION
from draftsmith.deliverables.archdoc import (
    NO_ASSUMPTIONS,
    PILLAR_HEADINGS,
    MissingDesignError,
    render_architecture_md,
    sizing_summary,
)

from .deliverables_helpers import (
    PILLARS,
    SOURCE,
    all_kind_components,
    component,
    design,
    session,
)

SNAPSHOT_VERSION = SOURCE.meta.version
SNAPSHOT_DATE = SOURCE.meta.snapshot_date


def render(**kwargs) -> str:
    return render_architecture_md(session(**kwargs), SNAPSHOT_VERSION, SNAPSHOT_DATE)


def headings(markdown: str, level: int) -> list[str]:
    prefix = "#" * level + " "
    return [
        line[len(prefix) :]
        for line in markdown.splitlines()
        if line.startswith(prefix) and not line.startswith(prefix + "#")
    ]


class TestSectionOrder:
    def test_r25_h2_sections_in_the_pinned_order(self) -> None:
        assert headings(render(), 2) == [
            "Overview",
            "Requirements",
            "Assumptions",
            "Considered options",
            "Components",
            "Well-Architected review",
        ]

    def test_r25_title_is_the_single_h1_from_the_design(self) -> None:
        markdown = render(final_design=design(title="My Design"))
        assert headings(markdown, 1) == ["My Design"]
        assert markdown.splitlines()[0] == "# My Design"

    def test_r25_sections_appear_in_document_order(self) -> None:
        markdown = render()
        positions = [
            markdown.index(f"## {name}")
            for name in (
                "Overview",
                "Requirements",
                "Assumptions",
                "Considered options",
                "Components",
                "Well-Architected review",
            )
        ]
        assert positions == sorted(positions)

    def test_r25_document_ends_with_the_footer_line(self) -> None:
        markdown = render()
        assert markdown.endswith("\n")
        assert markdown.splitlines()[-1].startswith("draftsmith ")

    def test_r25_missing_design_raises_rather_than_half_rendering(self) -> None:
        broken = session()
        broken.design = None
        with pytest.raises(MissingDesignError):
            render_architecture_md(broken, SNAPSHOT_VERSION, SNAPSHOT_DATE)


class TestOverviewAndRequirements:
    def test_r25_overview_text_rendered(self) -> None:
        assert "A distinctive overview sentence." in render(
            final_design=design(overview="A distinctive overview sentence.")
        )

    def test_r25_requirements_render_notes_as_bullets_in_order(self) -> None:
        markdown = render(notes=["first note", "second note", "first note"])
        section = markdown.split("## Requirements")[1].split("## Assumptions")[0]
        assert [line for line in section.splitlines() if line.startswith("- ")] == [
            "- first note",
            "- second note",
            "- first note",
        ]

    def test_r25_empty_requirements_render_a_phrase_not_an_empty_list(self) -> None:
        section = render(notes=[]).split("## Requirements")[1].split("## Assumptions")[0]
        assert "None recorded" in section


class TestAssumptions:
    def test_r25_assumptions_render_as_bullets_in_order(self) -> None:
        markdown = render(assumptions=["assumed A", "assumed B"])
        section = markdown.split("## Assumptions")[1].split("## Considered options")[0]
        assert [line for line in section.splitlines() if line.startswith("- ")] == [
            "- assumed A",
            "- assumed B",
        ]

    def test_r25_none_recorded_when_empty(self) -> None:
        section = render(assumptions=[]).split("## Assumptions")[1].split("## Considered")[0]
        assert NO_ASSUMPTIONS in section
        assert NO_ASSUMPTIONS == "None recorded"
        assert not [line for line in section.splitlines() if line.startswith("- ")]

    def test_r25_forced_complete_assumption_string_appears_verbatim(self) -> None:
        markdown = render(
            assumptions=["small team", FORCED_COMPLETE_ASSUMPTION], forced_complete=True
        )
        section = markdown.split("## Assumptions")[1].split("## Considered options")[0]
        assert f"- {FORCED_COMPLETE_ASSUMPTION}" in section

    def test_r25_forced_complete_string_survives_escaping_unchanged(self) -> None:
        """The pinned string contains no escapable characters, so it must appear
        byte-for-byte."""
        assert FORCED_COMPLETE_ASSUMPTION in render(assumptions=[FORCED_COMPLETE_ASSUMPTION])


class TestConsideredOptions:
    def test_r25_every_candidate_rendered_with_summary_and_tradeoffs(self) -> None:
        section = render().split("## Considered options")[1].split("## Components")[0]
        assert "### Option A (selected)" in section
        assert "### Option B" in section
        assert "Summary A" in section and "Summary B" in section
        for tradeoff in ("tradeoff a1", "tradeoff a2", "tradeoff b1"):
            assert f"- {tradeoff}" in section

    def test_r25_only_the_selected_option_is_marked(self) -> None:
        section = render().split("## Considered options")[1].split("## Components")[0]
        assert section.count("(selected)") == 1
        assert "### Option B (selected)" not in section

    def test_r25_selection_rationale_is_quoted(self) -> None:
        markdown = render(rationale="Chosen for its operational simplicity.")
        section = markdown.split("## Considered options")[1].split("## Components")[0]
        assert "> Chosen for its operational simplicity." in section

    def test_r25_rationale_appears_under_the_selected_option_only(self) -> None:
        markdown = render(rationale="unique rationale text")
        section = markdown.split("## Considered options")[1].split("## Components")[0]
        assert section.count("unique rationale text") == 1
        chosen_block, other_block = section.split("### Option B")
        assert "unique rationale text" in chosen_block
        assert "unique rationale text" not in other_block

    def test_r25_multiline_rationale_stays_inside_the_blockquote(self) -> None:
        markdown = render(rationale="line one\nline two")
        section = markdown.split("## Considered options")[1].split("## Components")[0]
        quoted = [line for line in section.splitlines() if line.startswith(">")]
        assert quoted == ["> line one line two"]

    def test_r25_no_candidates_renders_a_phrase(self) -> None:
        bare = session()
        bare.candidates = None
        markdown = render_architecture_md(bare, SNAPSHOT_VERSION, SNAPSHOT_DATE)
        section = markdown.split("## Considered options")[1].split("## Components")[0]
        assert "None recorded" in section

    def test_r25_unselected_session_marks_nothing(self) -> None:
        markdown = render(selected=None)
        section = markdown.split("## Considered options")[1].split("## Components")[0]
        assert "(selected)" not in section


class TestComponentsTable:
    def test_r25_table_header_and_separator(self) -> None:
        section = render().split("## Components")[1].split("## Well-Architected")[0]
        rows = [line for line in section.splitlines() if line.startswith("|")]
        assert rows[0] == "| Component | Kind | Sizing |"
        assert rows[1] == "| --- | --- | --- |"

    def test_r25_one_row_per_component_in_order(self) -> None:
        markdown = render(final_design=design(all_kind_components()))
        section = markdown.split("## Components")[1].split("## Well-Architected")[0]
        rows = [line for line in section.splitlines() if line.startswith("|")][2:]
        assert len(rows) == 10
        kinds = [row.split("|")[2].strip() for row in rows]
        assert kinds == [
            "ec2_instance",
            "ebs_volume",
            "rds_instance",
            "nat_gateway",
            "load_balancer",
            "lambda_function",
            "dynamodb_table",
            "s3_bucket",
            "sqs_queue",
            "other",
        ]

    @pytest.mark.parametrize(
        "kind", sorted({entry["kind"] for entry in all_kind_components()})
    )
    def test_r25_sizing_summary_is_non_empty_for_every_kind(self, kind: str) -> None:
        from draftsmith.core.models import FinalDesign

        model = FinalDesign.model_validate(
            {
                "title": "t",
                "overview": "o",
                "region": "us-east-1",
                "components": [component(kind)],
                "well_architected": {p: {"notes": "n", "risks": []} for p in PILLARS},
            }
        )
        assert sizing_summary(model.components[0]).strip()

    def test_r25_sizing_summary_reports_unestablished_usage_honestly(self) -> None:
        from draftsmith.core.models import FinalDesign

        model = FinalDesign.model_validate(
            {
                "title": "t",
                "overview": "o",
                "region": "us-east-1",
                "components": [component("s3_bucket", est_storage_gb=None)],
                "well_architected": {p: {"notes": "n", "risks": []} for p in PILLARS},
            }
        )
        assert "not established" in sizing_summary(model.components[0])


class TestWellArchitectedSection:
    def test_r25_five_pillar_h3s_in_the_r15_order(self) -> None:
        markdown = render()
        section = markdown.split("## Well-Architected review")[1]
        assert [
            line[4:] for line in section.splitlines() if line.startswith("### ")
        ] == [heading for _attribute, heading in PILLAR_HEADINGS]

    def test_r25_pillar_headings_match_the_model_field_order(self) -> None:
        assert [attribute for attribute, _ in PILLAR_HEADINGS] == list(PILLARS)

    def test_r25_each_pillar_shows_notes_and_risks(self) -> None:
        markdown = render(
            final_design=design(pillar_notes="pillar note text", pillar_risks=["risk one"])
        )
        section = markdown.split("## Well-Architected review")[1]
        assert section.count("pillar note text") == 5
        assert section.count("- risk one") == 5
        assert section.count("Risks:") == 5

    def test_r25_pillar_with_no_risks_says_so(self) -> None:
        section = render().split("## Well-Architected review")[1]
        assert section.count("- None identified") == 5


class TestFooter:
    def test_r25_footer_names_version_snapshot_and_region(self) -> None:
        footer = render(final_design=design(region="eu-west-1")).splitlines()[-1]
        assert footer == (
            f"draftsmith {__version__} — pricing snapshot "
            f"{SNAPSHOT_VERSION} ({SNAPSHOT_DATE}) — region eu-west-1"
        )

    def test_r25_footer_uses_the_supplied_snapshot_metadata(self) -> None:
        markdown = render_architecture_md(session(), "9.9.9", "1999-12-31")
        assert "pricing snapshot 9.9.9 (1999-12-31)" in markdown.splitlines()[-1]


class TestNoWallClock:
    DATE_LIKE = re.compile(
        r"\d{4}-\d{2}-\d{2}"          # ISO date
        r"|\d{2}:\d{2}(:\d{2})?"      # clock time
        r"|\d{2}/\d{2}/\d{4}"         # US date
        r"|\b(19|20)\d{2}\b"          # bare year
    )

    def test_r46_only_the_snapshot_date_looks_like_a_date(self) -> None:
        markdown = render()
        found = {match.group(0) for match in self.DATE_LIKE.finditer(markdown)}
        assert found <= {SNAPSHOT_DATE, SNAPSHOT_DATE.split("-")[0]}

    def test_r46_no_clock_module_is_imported_by_the_renderers(self) -> None:
        from pathlib import Path

        import draftsmith.deliverables.archdoc as archdoc
        import draftsmith.deliverables.bundle as bundle
        import draftsmith.deliverables.cost as cost
        import draftsmith.deliverables.terraform as terraform

        for module in (archdoc, cost, terraform, bundle):
            text = Path(module.__file__).read_text(encoding="utf-8")
            for token in ("import time", "import datetime", "from datetime", "time.time", "utcnow"):
                assert token not in text, f"{module.__name__} references {token}"

    def test_r46_repeated_renders_are_byte_identical(self) -> None:
        assert render() == render()
