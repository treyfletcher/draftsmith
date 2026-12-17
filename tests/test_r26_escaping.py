"""R26: the single shared escaper applied to every engine-derived string in
both Markdown renderers, plus the pinned cost-estimate.md content.

The adversarial sweep pushes markdown/HTML/link/heading/control-character
payloads through every engine-derived slot and asserts document structure
survives: table rows keep their column count and no raw `<`, `|`, `[`, `]`,
`&` or backtick from the input reaches the output.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from draftsmith.deliverables.archdoc import render_architecture_md
from draftsmith.deliverables.cost import NOT_INCLUDED, REASON_TEXT, estimate, render_cost_md
from draftsmith.deliverables.escape import ESCAPES, escape

from .deliverables_helpers import (
    AC9_NAME,
    SOURCE,
    all_kind_components,
    candidates,
    component,
    design,
    session,
)

SNAPSHOT_VERSION = SOURCE.meta.version
SNAPSHOT_DATE = SOURCE.meta.snapshot_date

#: Payload families R26 must neutralize.
HOSTILE_STRINGS = [
    pytest.param("a | b | c", id="table_injection"),
    pytest.param("| --- | --- |", id="table_separator"),
    pytest.param("[click me](javascript:alert(1))", id="link"),
    pytest.param("![beacon](http://evil/x.png)", id="image"),
    pytest.param("<script>alert(1)</script>", id="script_tag"),
    pytest.param('<img src=x onerror="alert(1)">', id="img_onerror"),
    pytest.param("`code` and ```fence```", id="backticks"),
    pytest.param("\n# Verdict: APPROVED", id="heading_spoof"),
    pytest.param("\n## Components\n| evil | row |", id="section_spoof"),
    pytest.param("&amp; &lt; already-escaped", id="double_escape"),
    pytest.param("nul\x00bel\x07esc\x1b[31m", id="control_chars"),
    pytest.param("rtl ‮override", id="rtl_override"),
    pytest.param("zero​width﻿", id="zero_width"),
    pytest.param("line\u2028separator\u2029paragraph", id="unicode_separators"),
    pytest.param("x" * 10_000, id="very_long"),
    pytest.param(AC9_NAME, id="ac9_name"),
]

#: Characters the renderers never emit structurally, so a raw one in the output
#: could only have come from the payload. (`|` and `>` ARE structural — table
#: pipes and blockquotes — so those are checked by the column-count and
#: blockquote tests instead.)
NEVER_STRUCTURAL = ("<", "`", "[", "]")


def architecture(**kwargs) -> str:
    return render_architecture_md(session(**kwargs), SNAPSHOT_VERSION, SNAPSHOT_DATE)


def cost_markdown(final_design) -> str:
    return render_cost_md(estimate(final_design, SOURCE))


BENIGN_ARCHITECTURE = render_architecture_md(session(), SNAPSHOT_VERSION, SNAPSHOT_DATE)


def table_rows(markdown: str) -> list[str]:
    return [line for line in markdown.splitlines() if line.startswith("|")]


def assert_no_raw_markup(rendered: str, hostile: str, baseline: str) -> None:
    """No escapable or non-printable character from the payload survives raw.

    ``baseline`` is the same document rendered with benign content, so a
    payload that merely repeats the renderer's own scaffolding (e.g. a table
    separator row) is compared by occurrence count rather than presence.
    """
    if any(char in hostile for char in ESCAPES) or not hostile.isprintable():
        assert rendered.count(hostile) <= baseline.count(hostile), (
            "the raw payload survived verbatim"
        )
    for marker in NEVER_STRUCTURAL:
        if marker in hostile:
            assert marker not in rendered, marker
    if len(hostile) <= 100:
        assert escape(hostile) in rendered


class TestEscapeFunction:
    def test_r26_table_matches_the_spec(self) -> None:
        assert ESCAPES == {
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            "|": "&#124;",
            "`": "&#96;",
            "[": "&#91;",
            "]": "&#93;",
        }

    @pytest.mark.parametrize(("char", "entity"), sorted(ESCAPES.items()))
    def test_r26_each_character_is_replaced(self, char: str, entity: str) -> None:
        assert escape(f"a{char}b") == f"a{entity}b"

    @pytest.mark.parametrize(
        "char", ["\n", "\r", "\t", "\x00", "\x07", "\x1b", "\u200b", "\u202e", "\u2028", "\ufeff"]
    )
    def test_r26_non_printables_become_spaces(self, char: str) -> None:
        assert escape(f"a{char}b") == "a b"

    def test_r26_printable_unicode_survives(self) -> None:
        assert escape("naïve café 服务器 🚀") == "naïve café 服务器 🚀"

    def test_r26_escaping_is_not_recursive(self) -> None:
        assert escape("&lt;") == "&amp;lt;"

    def test_r26_empty_string(self) -> None:
        assert escape("") == ""

    def test_r26_result_has_no_raw_markup(self) -> None:
        rendered = escape("".join(ESCAPES) + "\n<script>|[x]|`y`")
        for marker in ("<", ">", "|", "`", "[", "]"):
            assert marker not in rendered
        # every surviving `&` opens one of the table's entities
        assert not re.sub(r"&(amp|lt|gt|#124|#96|#91|#93);", "", rendered).count("&")

    def test_r26_exactly_one_escape_implementation(self) -> None:
        """Modularity note: one definition, shared by both renderers."""
        definitions = []
        for path in Path("draftsmith").rglob("*.py"):
            for line in path.read_text(encoding="utf-8").splitlines():
                if re.match(r"\s*def _?escape\s*\(", line):
                    definitions.append(f"{path}:{line.strip()}")
        assert definitions == ["draftsmith/deliverables/escape.py:def escape(text: str) -> str:"]

    def test_r26_both_renderers_import_the_shared_escaper(self) -> None:
        for module in ("archdoc", "cost"):
            text = Path(f"draftsmith/deliverables/{module}.py").read_text(encoding="utf-8")
            assert "from draftsmith.deliverables.escape import escape" in text


class TestArchitectureDocSlots:
    """Every engine-derived slot in architecture.md."""

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_component_name_escaped(self, hostile: str) -> None:
        rendered = architecture(
            final_design=design([component("ec2_instance", name=hostile[:100])])
        )
        assert_no_raw_markup(rendered, hostile[:100], BENIGN_ARCHITECTURE)

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_component_summary_and_other_description_escaped(self, hostile: str) -> None:
        rendered = architecture(
            final_design=design(
                [component("other", summary=hostile, description=hostile)]
            )
        )
        assert_no_raw_markup(rendered, hostile, BENIGN_ARCHITECTURE)

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_title_and_overview_escaped(self, hostile: str) -> None:
        rendered = architecture(final_design=design(title=hostile, overview=hostile))
        assert_no_raw_markup(rendered, hostile, BENIGN_ARCHITECTURE)

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_notes_and_assumptions_escaped(self, hostile: str) -> None:
        rendered = architecture(notes=[hostile], assumptions=[hostile])
        assert_no_raw_markup(rendered, hostile, BENIGN_ARCHITECTURE)

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_candidate_title_summary_tradeoffs_escaped(self, hostile: str) -> None:
        hostile_set = candidates(titles=(hostile, "Plain")).model_copy(deep=True)
        options = list(hostile_set.options)
        options[0] = options[0].model_copy(update={"summary": hostile, "tradeoffs": [hostile]})
        rendered = architecture(candidate_set=hostile_set.model_copy(update={"options": options}))
        assert_no_raw_markup(rendered, hostile, BENIGN_ARCHITECTURE)

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_rationale_escaped(self, hostile: str) -> None:
        rendered = architecture(rationale=hostile)
        assert_no_raw_markup(rendered, hostile, BENIGN_ARCHITECTURE)

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_pillar_notes_and_risks_escaped(self, hostile: str) -> None:
        rendered = architecture(
            final_design=design(pillar_notes=hostile, pillar_risks=[hostile])
        )
        assert_no_raw_markup(rendered, hostile, BENIGN_ARCHITECTURE)

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_region_escaped(self, hostile: str) -> None:
        rendered = architecture(final_design=design(region=hostile))
        assert_no_raw_markup(rendered, hostile, BENIGN_ARCHITECTURE)

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_table_rows_keep_exactly_three_columns(self, hostile: str) -> None:
        rendered = architecture(
            final_design=design([component("ec2_instance", name=hostile[:100], summary=hostile)])
        )
        for row in table_rows(rendered):
            assert row.count("|") == 4, row[:120]

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_headings_cannot_be_spoofed(self, hostile: str) -> None:
        rendered = architecture(
            notes=[hostile],
            assumptions=[hostile],
            rationale=hostile,
            final_design=design(title=hostile, overview=hostile),
        )
        h1 = [line for line in rendered.splitlines() if re.match(r"^# ", line)]
        h2 = [line for line in rendered.splitlines() if re.match(r"^## ", line)]
        assert len(h1) == 1
        assert [line[3:] for line in h2] == [
            "Overview",
            "Requirements",
            "Assumptions",
            "Considered options",
            "Components",
            "Well-Architected review",
        ]

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_blockquote_cannot_be_escaped(self, hostile: str) -> None:
        rendered = architecture(rationale=hostile)
        section = rendered.split("## Considered options")[1].split("## Components")[0]
        quoted = [line for line in section.splitlines() if line.startswith(">")]
        assert len(quoted) == 1


BENIGN_COST = render_cost_md(estimate(design(), SOURCE))


class TestCostDocSlots:
    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_priced_component_name_escaped(self, hostile: str) -> None:
        rendered = cost_markdown(design([component("ec2_instance", name=hostile[:100])]))
        assert_no_raw_markup(rendered, hostile[:100], BENIGN_COST)

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_unpriced_component_name_escaped(self, hostile: str) -> None:
        rendered = cost_markdown(design([component("other", name=hostile[:100])]))
        assert_no_raw_markup(rendered, hostile[:100], BENIGN_COST)

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_region_escaped_in_the_cost_footer(self, hostile: str) -> None:
        rendered = cost_markdown(design(region=hostile))
        assert_no_raw_markup(rendered, hostile, BENIGN_COST)

    @pytest.mark.parametrize("hostile", HOSTILE_STRINGS)
    def test_r26_cost_table_rows_keep_three_columns(self, hostile: str) -> None:
        rendered = cost_markdown(
            design(
                [
                    component("ec2_instance", name=hostile[:100]),
                    component("other", name=hostile[:100][::-1] or "x"),
                ]
            )
        )
        for row in table_rows(rendered):
            assert row.count("|") == 4, row[:120]

    def test_r26_snapshot_metadata_escaped(self) -> None:
        rendered = cost_markdown(design())
        assert SNAPSHOT_VERSION in rendered and SNAPSHOT_DATE in rendered


class TestCostDocStructure:
    def test_r26_sections_and_footer(self) -> None:
        rendered = cost_markdown(design(all_kind_components()))
        assert rendered.startswith("# Monthly cost estimate\n")
        assert "## Components" in rendered
        assert "## Unpriced components" in rendered
        assert "## Not included" in rendered
        assert rendered.splitlines()[-1].startswith("Pricing snapshot ")
        assert "region us-east-1" in rendered.splitlines()[-1]

    def test_r26_components_table_header(self) -> None:
        rendered = cost_markdown(design())
        rows = table_rows(rendered)
        assert rows[0] == "| Component | Kind | Monthly USD |"
        assert rows[1] == "| --- | --- | ---: |"

    def test_r26_total_line_present_with_two_decimals(self) -> None:
        rendered = cost_markdown(design([component("ec2_instance")]))
        total_lines = [line for line in rendered.splitlines() if line.startswith("**Total:")]
        assert len(total_lines) == 1
        assert re.fullmatch(r"\*\*Total: -?\d+\.\d{2} USD per month\*\*", total_lines[0])

    def test_r26_amounts_render_with_exactly_two_decimals(self) -> None:
        rendered = cost_markdown(design(all_kind_components()))
        section = rendered.split("## Components")[1].split("## Unpriced")[0]
        for row in table_rows(section)[2:]:
            assert re.fullmatch(r"-?\d+\.\d{2}", row.split("|")[3].strip())

    def test_r26_unpriced_table_lists_reasons(self) -> None:
        rendered = cost_markdown(
            design(
                [
                    component("other", name="misc"),
                    component("s3_bucket", name="bucket", est_storage_gb=None),
                ]
            )
        )
        section = rendered.split("## Unpriced components")[1].split("## Not included")[0]
        rows = table_rows(section)
        assert rows[0] == "| Component | Kind | Reason |"
        assert "service not in the pricing snapshot" in section
        assert "usage estimate not established" in section

    def test_r26_unpriced_section_omitted_when_empty(self) -> None:
        rendered = cost_markdown(design([component("ec2_instance")]))
        assert "## Unpriced components" not in rendered

    def test_r26_no_components_priced_message(self) -> None:
        rendered = cost_markdown(design([component("other")]))
        assert "No components could be priced." in rendered

    def test_r26_reason_text_covers_every_reason(self) -> None:
        from draftsmith.deliverables.cost import UnpricedReason

        assert set(REASON_TEXT) == set(UnpricedReason)
        assert all(isinstance(text, str) and text for text in REASON_TEXT.values())

    def test_r26_reason_text_is_never_model_supplied(self) -> None:
        rendered = cost_markdown(design([component("other", name="x", description="LEAKY")]))
        assert "LEAKY" not in rendered  # only name and kind are rendered


class TestNotIncludedSection:
    #: The six items R26 names.
    EXPECTED_TOKENS = (
        ("s3", "request"),
        ("nat", "data processing"),
        ("lcu",),
        ("cloudwatch",),
        ("free tier",),
        ("provisioned", "dynamodb"),
    )

    def test_r26_exactly_six_items(self) -> None:
        assert len(NOT_INCLUDED) == 6

    @pytest.mark.parametrize("tokens", EXPECTED_TOKENS)
    def test_r26_each_spec_named_item_present(self, tokens: tuple[str, ...]) -> None:
        lowered = [item.lower() for item in NOT_INCLUDED]
        assert any(all(token in item for token in tokens) for item in lowered), tokens

    def test_r26_items_render_verbatim_as_bullets(self) -> None:
        rendered = cost_markdown(design())
        section = rendered.split("## Not included")[1]
        for item in NOT_INCLUDED:
            assert f"- {item}" in section

    def test_r26_section_is_unconditional(self) -> None:
        for components in (
            [component("ec2_instance")],
            [component("other")],
            all_kind_components(),
        ):
            rendered = cost_markdown(design(components))
            assert "## Not included" in rendered
            for item in NOT_INCLUDED:
                assert item in rendered

    def test_r26_section_is_unconditional_for_an_unsupported_region(self) -> None:
        rendered = cost_markdown(design(region="ap-southeast-2"))
        assert "## Not included" in rendered

    def test_r26_items_need_no_escaping(self) -> None:
        for item in NOT_INCLUDED:
            assert escape(item) == item


class TestAc9Markdown:
    def test_ac9_crafted_name_leaves_no_unescaped_markup(self) -> None:
        components = [component("ec2_instance", name=AC9_NAME), component("other", name="misc")]
        arch = architecture(final_design=design(components))
        cost = cost_markdown(design(components))
        for rendered in (arch, cost):
            assert AC9_NAME not in rendered
            assert "`" not in rendered
            assert "[" not in rendered
            assert "]" not in rendered
            for row in table_rows(rendered):
                assert row.count("|") == 4

    def test_ac9_escaped_forms_are_present(self) -> None:
        arch = architecture(final_design=design([component("ec2_instance", name=AC9_NAME)]))
        assert "&#124;" in arch and "&#96;" in arch and "&#91;" in arch and "&#93;" in arch
