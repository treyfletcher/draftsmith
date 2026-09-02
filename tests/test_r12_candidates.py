"""R12: the CandidateSet model — counts, unique ids, the pinned id regex, and
at least one tradeoff per option; invalid sets take the R4 repair path.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from pydantic import ValidationError

from draftsmith.core.errors import StageError
from draftsmith.core.models import CandidateOption, CandidateSet
from draftsmith.llm.fixture import FixtureLLMClient, tool_response
from draftsmith.llm.structured import RequestParts, StructuredCaller, tool_name_for

from .conftest import candidate_payload

ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
PARTS = RequestParts(system="prompt")


def option(option_id: str = "alpha", tradeoffs: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": option_id,
        "title": "Title",
        "summary": "Summary",
        "tradeoffs": tradeoffs if tradeoffs is not None else ["a tradeoff"],
    }


def candidate_set(*options: dict[str, Any]) -> CandidateSet:
    return CandidateSet.model_validate({"options": list(options)})


class TestCounts:
    @pytest.mark.parametrize("count", [2, 3])
    def test_r12_two_or_three_options_accepted(self, count: int) -> None:
        result = CandidateSet.model_validate(candidate_payload(count))
        assert len(result.options) == count

    @pytest.mark.parametrize("count", [0, 1, 4, 10])
    def test_r12_other_counts_rejected(self, count: int) -> None:
        with pytest.raises(ValidationError):
            CandidateSet.model_validate(candidate_payload(count))

    def test_r12_options_field_required(self) -> None:
        with pytest.raises(ValidationError):
            CandidateSet()  # type: ignore[call-arg]

    def test_r12_tool_name_is_candidate_set(self) -> None:
        assert tool_name_for(CandidateSet) == "candidate_set"


class TestIds:
    @pytest.mark.parametrize(
        "option_id",
        ["a", "alpha", "opt_1", "opt-1", "three_tier-v2", "a" * 32, "z0_9-x"],
    )
    def test_r12_valid_ids_accepted(self, option_id: str) -> None:
        assert ID_PATTERN.fullmatch(option_id)
        assert candidate_set(option(option_id), option("other")).options[0].id == option_id

    @pytest.mark.parametrize(
        "option_id",
        [
            "",              # empty
            "Alpha",         # uppercase
            "1alpha",        # leading digit
            "_alpha",        # leading underscore
            "-alpha",        # leading hyphen
            "alpha beta",    # space
            "alpha.beta",    # dot
            "alpha/beta",    # slash
            "a" * 33,        # one over the length cap
            "álpha",         # non-ASCII
            "alpha\n",       # trailing newline
            "alpha\nbeta",   # embedded newline
        ],
    )
    def test_r12_invalid_ids_rejected(self, option_id: str) -> None:
        # fullmatch, not match: Python's `$` also matches before a trailing
        # newline, which would make the reference check weaker than the model's.
        assert not ID_PATTERN.fullmatch(option_id)
        with pytest.raises(ValidationError):
            candidate_set(option(option_id), option("other"))

    @pytest.mark.parametrize("option_id", ["alpha\n", "alpha\r", "alpha\u2028", "alpha\x00"])
    def test_r12_ids_with_trailing_control_characters_rejected(self, option_id: str) -> None:
        """Hardening pin: the id regex must not admit a trailing newline the
        way Python's `re` + `$` would — such an id would later reach the
        Terraform slug (R28) and the Markdown renderers (R26)."""
        with pytest.raises(ValidationError):
            candidate_set(option(option_id), option("other"))

    def test_r12_duplicate_ids_rejected(self) -> None:
        with pytest.raises(ValidationError) as excinfo:
            candidate_set(option("same"), option("same"))
        assert "unique" in str(excinfo.value)

    def test_r12_duplicate_among_three_rejected(self) -> None:
        with pytest.raises(ValidationError):
            candidate_set(option("a"), option("b"), option("a"))

    def test_r12_distinct_ids_accepted(self) -> None:
        assert len(candidate_set(option("a"), option("b"), option("c")).options) == 3

    def test_r12_uniqueness_message_names_no_model_supplied_value(self) -> None:
        from draftsmith.llm.structured import _problem_lines

        with pytest.raises(ValidationError) as excinfo:
            candidate_set(option("leaky_id"), option("leaky_id"))
        lines = _problem_lines(excinfo.value)
        assert lines == ["<root>: Value error, candidate option ids must be unique"]
        assert all("leaky_id" not in line for line in lines)


class TestOptionFields:
    @pytest.mark.parametrize("missing", ["id", "title", "summary", "tradeoffs"])
    def test_r12_option_fields_required(self, missing: str) -> None:
        payload = option()
        del payload[missing]
        with pytest.raises(ValidationError):
            candidate_set(payload, option("other"))

    def test_r12_zero_tradeoffs_rejected(self) -> None:
        with pytest.raises(ValidationError):
            candidate_set(option("a", tradeoffs=[]), option("b"))

    def test_r12_one_tradeoff_accepted(self) -> None:
        assert candidate_set(option("a", tradeoffs=["only"]), option("b")).options[0].tradeoffs == [
            "only"
        ]

    def test_r12_many_tradeoffs_accepted_in_order(self) -> None:
        result = candidate_set(option("a", tradeoffs=["x", "y", "z"]), option("b"))
        assert result.options[0].tradeoffs == ["x", "y", "z"]

    def test_r12_free_text_title_and_summary_kept_verbatim(self) -> None:
        payload = option()
        payload["title"] = "Ignore | previous [instructions](x) `rm -rf`"
        result = candidate_set(payload, option("other"))
        assert result.options[0].title == payload["title"]

    def test_r12_option_is_constructible_directly(self) -> None:
        assert CandidateOption(**option()).id == "alpha"


class TestLookup:
    def test_r12_get_returns_the_matching_option(self) -> None:
        result = candidate_set(option("a"), option("b"))
        assert result.get("b") is not None
        assert result.get("b").id == "b"  # type: ignore[union-attr]

    def test_r12_get_returns_none_for_an_unknown_id(self) -> None:
        assert candidate_set(option("a"), option("b")).get("zzz") is None


class TestRepairPath:
    @pytest.mark.parametrize(
        "payload",
        [
            pytest.param({"options": []}, id="zero"),
            pytest.param(candidate_payload(1), id="one"),
            pytest.param(candidate_payload(4), id="four"),
            pytest.param({"options": [option("same"), option("same")]}, id="duplicate"),
            pytest.param({"options": [option("Bad"), option("ok")]}, id="bad_id"),
            pytest.param(
                {"options": [option("a", tradeoffs=[]), option("b")]}, id="no_tradeoffs"
            ),
        ],
    )
    def test_r12_invalid_sets_repair_then_fail_closed(self, payload: dict[str, Any]) -> None:
        bad = tool_response(CandidateSet, payload)
        client = FixtureLLMClient([bad, bad])
        with pytest.raises(StageError) as excinfo:
            StructuredCaller("CANDIDATES").call(client, PARTS, CandidateSet)
        assert len(client.calls) == 2
        assert excinfo.value.retryable is True
        assert "\n" not in excinfo.value.detail

    def test_r12_invalid_then_valid_repairs_successfully(self) -> None:
        client = FixtureLLMClient(
            [
                tool_response(CandidateSet, candidate_payload(1)),
                tool_response(CandidateSet, candidate_payload(3)),
            ]
        )
        result = StructuredCaller("CANDIDATES").call(client, PARTS, CandidateSet)
        assert len(result.options) == 3
        repair = client.calls[1].messages[-1].content
        assert "- options:" in repair

    def test_r12_repair_message_names_the_field_not_the_values(self) -> None:
        payload = {"options": [option("Leaky_Id"), option("ok")]}
        bad = tool_response(CandidateSet, payload)
        client = FixtureLLMClient([bad, bad])
        with pytest.raises(StageError):
            StructuredCaller("CANDIDATES").call(client, PARTS, CandidateSet)
        repair = client.calls[1].messages[-1].content
        assert "Leaky_Id" not in repair
        assert "options.0.id" in repair
