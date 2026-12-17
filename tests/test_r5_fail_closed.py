"""R5: fail-closed behavior.

Repair-also-fails → StageError(retryable=True) with a single-line detail and no
partial object; client errors wrap per their class without consuming the repair
budget (A9); each call() has its own budget; the caller mutates nothing it was
handed.
"""

from __future__ import annotations

import pytest

from draftsmith.core.errors import StageError as ReExportedStageError
from draftsmith.llm.client import (
    LLMAuthError,
    LLMError,
    LLMResponseError,
    LLMTransportError,
    Message,
)
from draftsmith.llm.fixture import FixtureLLMClient, tool_response
from draftsmith.llm.structured import (
    MAX_DETAIL_CHARS,
    RequestParts,
    StageError,
    StructuredCaller,
)

from .conftest import Echo, raw_response

PARTS = RequestParts(system="SYSTEM", messages=[Message(role="user", content="ask")])


class TestRepairAlsoFails:
    def test_r5_second_validation_failure_raises_stage_error(self) -> None:
        client = FixtureLLMClient([tool_response(Echo, {})] * 2)
        with pytest.raises(StageError) as excinfo:
            StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        error = excinfo.value
        assert error.stage == "INTERVIEW"
        assert error.retryable is True
        assert len(client.calls) == 2

    def test_r5_detail_is_a_single_line(self) -> None:
        client = FixtureLLMClient([tool_response(Echo, {})] * 2)
        with pytest.raises(StageError) as excinfo:
            StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        detail = excinfo.value.detail
        assert "\n" not in detail
        assert "\r" not in detail
        assert len(detail.splitlines()) == 1

    def test_r5_detail_names_the_tool_and_the_problem(self) -> None:
        client = FixtureLLMClient([tool_response(Echo, {})] * 2)
        with pytest.raises(StageError) as excinfo:
            StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        detail = excinfo.value.detail
        assert "echo" in detail
        assert "after one repair attempt" in detail
        assert "value: Field required" in detail

    def test_r5_str_includes_stage_and_detail(self) -> None:
        error = StageError("DESIGN", "something went wrong", retryable=True)
        assert str(error) == "DESIGN: something went wrong"

    def test_r5_never_returns_a_partial_object(self) -> None:
        """The half-valid payload must never surface as a partially filled
        model: only StageError leaves the call."""
        half_valid = tool_response(Echo, {"count": 7})  # `value` missing
        client = FixtureLLMClient([half_valid, half_valid])
        with pytest.raises(StageError):
            result = StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
            assert result is None  # pragma: no cover - unreachable

    def test_r5_stage_label_is_carried_through(self) -> None:
        for stage in ("INTERVIEW", "CANDIDATES", "SELECTION", "DESIGN"):
            client = FixtureLLMClient([tool_response(Echo, {})] * 2)
            with pytest.raises(StageError) as excinfo:
                StructuredCaller(stage).call(client, PARTS, Echo)
            assert excinfo.value.stage == stage


class TestClientErrorWrapping:
    @pytest.mark.parametrize(
        ("error", "retryable"),
        [
            (LLMTransportError("connection reset"), True),
            (LLMResponseError("unparseable payload"), True),
            (LLMAuthError("no credentials found"), False),
        ],
    )
    def test_r5_client_errors_wrap_with_the_right_retryable(
        self, error: LLMError, retryable: bool
    ) -> None:
        client = FixtureLLMClient([error])
        with pytest.raises(StageError) as excinfo:
            StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        assert excinfo.value.retryable is retryable
        assert type(error).__name__ in excinfo.value.detail

    @pytest.mark.parametrize(
        "error",
        [
            LLMTransportError("boom"),
            LLMResponseError("boom"),
            LLMAuthError("boom"),
        ],
    )
    def test_a9_client_error_does_not_consume_the_repair_budget(
        self, error: LLMError
    ) -> None:
        """A9/R5: a client error aborts the call after exactly one provider
        call — it never spends the repair attempt on a retry."""
        client = FixtureLLMClient([error, tool_response(Echo, {"value": "unused"})])
        with pytest.raises(StageError):
            StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        assert len(client.calls) == 1
        assert client.remaining == 1

    def test_r5_client_error_during_the_repair_attempt_also_wraps(self) -> None:
        client = FixtureLLMClient(
            [tool_response(Echo, {}), LLMTransportError("died on retry")]
        )
        with pytest.raises(StageError) as excinfo:
            StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        assert excinfo.value.retryable is True
        assert "LLMTransportError" in excinfo.value.detail
        assert len(client.calls) == 2

    def test_r5_wrapped_detail_is_single_line_and_capped(self) -> None:
        client = FixtureLLMClient([LLMTransportError("x" * 5000)])
        with pytest.raises(StageError) as excinfo:
            StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        detail = excinfo.value.detail
        assert len(detail) <= MAX_DETAIL_CHARS
        assert "\n" not in detail

    def test_r5_base_llm_error_wraps_as_not_retryable(self) -> None:
        client = FixtureLLMClient([LLMError("generic")])
        with pytest.raises(StageError) as excinfo:
            StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        assert excinfo.value.retryable is False

    def test_r5_non_llm_exceptions_are_not_swallowed(self) -> None:
        """A non-LLMError from the transport is a programming error, not a
        stage failure: it must propagate rather than masquerade as StageError."""

        class Rogue:
            def complete(self, request: object) -> object:
                raise KeyError("bug in the adapter")

        with pytest.raises(KeyError):
            StructuredCaller("INTERVIEW").call(Rogue(), PARTS, Echo)  # type: ignore[arg-type]


class TestIndependentRepairBudgets:
    def test_a9_each_call_gets_its_own_single_repair(self) -> None:
        """Two sequential calls on one caller instance: each may repair once."""
        client = FixtureLLMClient(
            [
                tool_response(Echo, {}),                      # call 1, attempt 1: invalid
                tool_response(Echo, {"value": "first"}),      # call 1, repair: ok
                tool_response(Echo, {}),                      # call 2, attempt 1: invalid
                tool_response(Echo, {"value": "second"}),     # call 2, repair: ok
            ]
        )
        caller = StructuredCaller("INTERVIEW")
        assert caller.call(client, PARTS, Echo).value == "first"
        assert caller.call(client, PARTS, Echo).value == "second"
        assert len(client.calls) == 4

    def test_a9_a_failed_call_does_not_poison_the_next_one(self) -> None:
        client = FixtureLLMClient(
            [
                tool_response(Echo, {}),
                tool_response(Echo, {}),                  # call 1 fails after 2 attempts
                tool_response(Echo, {"value": "later"}),  # call 2 succeeds immediately
            ]
        )
        caller = StructuredCaller("INTERVIEW")
        with pytest.raises(StageError):
            caller.call(client, PARTS, Echo)
        assert caller.call(client, PARTS, Echo).value == "later"
        assert len(client.calls) == 3

    def test_r5_repair_messages_do_not_leak_into_the_next_call(self) -> None:
        client = FixtureLLMClient(
            [
                tool_response(Echo, {}),
                tool_response(Echo, {"value": "first"}),
                tool_response(Echo, {"value": "second"}),
            ]
        )
        caller = StructuredCaller("INTERVIEW")
        caller.call(client, PARTS, Echo)
        caller.call(client, PARTS, Echo)
        assert client.calls[2].messages == client.calls[0].messages


class TestNoMutation:
    def test_r5_request_parts_are_not_mutated(self) -> None:
        parts = RequestParts(system="SYSTEM", messages=[Message(role="user", content="ask")])
        before = parts.model_dump()
        client = FixtureLLMClient([tool_response(Echo, {}), tool_response(Echo, {"value": "v"})])
        StructuredCaller("INTERVIEW").call(client, parts, Echo)
        assert parts.model_dump() == before
        assert len(parts.messages) == 1

    def test_r5_caller_supplied_message_list_is_not_mutated(self) -> None:
        messages = [Message(role="user", content="ask")]
        parts = RequestParts(system="SYSTEM", messages=messages)
        client = FixtureLLMClient([tool_response(Echo, {}), tool_response(Echo, {"value": "v"})])
        StructuredCaller("INTERVIEW").call(client, parts, Echo)
        assert len(messages) == 1
        assert messages[0].content == "ask"

    def test_r5_caller_is_stateless_across_calls(self) -> None:
        caller = StructuredCaller("INTERVIEW")
        before = dict(vars(caller))
        client = FixtureLLMClient([tool_response(Echo, {"value": "v"})])
        caller.call(client, PARTS, Echo)
        assert dict(vars(caller)) == before

    def test_r5_output_model_is_untouched(self) -> None:
        schema_before = Echo.model_json_schema()
        client = FixtureLLMClient([tool_response(Echo, {"value": "v"})])
        StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        assert Echo.model_json_schema() == schema_before


class TestStageErrorReExport:
    def test_a_d1_core_errors_reexports_the_same_class_object(self) -> None:
        """A-d1: StageError is defined in llm/structured.py and re-exported from
        core/errors.py so R44's 'llm imports no other subpackage' stays literal.
        Both import paths must yield the identical class (see report note S4)."""
        assert ReExportedStageError is StageError

    def test_a_d1_except_and_isinstance_work_via_either_path(self) -> None:
        client = FixtureLLMClient([tool_response(Echo, {})] * 2)
        with pytest.raises(ReExportedStageError) as excinfo:
            StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        assert isinstance(excinfo.value, StageError)

    def test_r5_stage_error_carries_the_three_pinned_attributes(self) -> None:
        error = StageError("DESIGN", "detail here", retryable=False)
        assert (error.stage, error.detail, error.retryable) == (
            "DESIGN",
            "detail here",
            False,
        )


class TestUnreachableGuard:
    def test_r5_no_third_attempt_path_exists(self) -> None:
        """The loop is pinned to two attempts; a third scripted entry stays
        unconsumed (guarding against an off-by-one in the retry loop)."""
        client = FixtureLLMClient(
            [raw_response(text="bad"), raw_response(text="bad"), raw_response(text="bad")]
        )
        with pytest.raises(StageError):
            StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        assert client.remaining == 1
