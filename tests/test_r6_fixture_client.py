"""R6: FixtureLLMClient — the deterministic offline transport.

Sequential script consumption, exception entries raised, call-recording
fidelity, the on_call hook, script exhaustion → AssertionError, and the
tool_response helper.
"""

from __future__ import annotations

import pytest

from draftsmith.llm.client import (
    LLMAuthError,
    LLMClient,
    LLMRequest,
    LLMResponse,
    LLMTransportError,
    Message,
    ToolSpec,
)
from draftsmith.llm.fixture import FixtureLLMClient, tool_response
from draftsmith.llm.structured import tool_name_for

from .conftest import Echo, TurnLike

SPEC = ToolSpec(name="echo", description="d", input_schema={"type": "object"})


def a_request(content: str = "hello") -> LLMRequest:
    return LLMRequest(
        system="SYSTEM",
        messages=[Message(role="user", content=content)],
        tools=[SPEC],
        tool_choice="echo",
        max_tokens=77,
    )


class TestSequencing:
    def test_r6_entries_returned_in_order(self) -> None:
        first = tool_response(Echo, {"value": "one"})
        second = tool_response(Echo, {"value": "two"})
        client = FixtureLLMClient([first, second])
        assert client.complete(a_request()) is first
        assert client.complete(a_request()) is second

    def test_r6_empty_script_is_immediately_exhausted(self) -> None:
        with pytest.raises(AssertionError):
            FixtureLLMClient([]).complete(a_request())

    def test_r6_default_construction_needs_no_script(self) -> None:
        client = FixtureLLMClient()
        assert client.calls == []
        assert client.remaining == 0

    def test_r6_add_appends_to_the_script(self) -> None:
        client = FixtureLLMClient()
        client.add(tool_response(Echo, {"value": "late"}))
        assert client.complete(a_request()).tool_calls[0].input == {"value": "late"}

    def test_r6_remaining_tracks_consumption(self) -> None:
        client = FixtureLLMClient([tool_response(Echo, {"value": "v"})] * 3)
        assert client.remaining == 3
        client.complete(a_request())
        assert client.remaining == 2

    def test_r6_construction_copies_the_script_list(self) -> None:
        script = [tool_response(Echo, {"value": "v"})]
        client = FixtureLLMClient(script)
        script.append(tool_response(Echo, {"value": "late"}))
        assert client.remaining == 1

    def test_r6_satisfies_the_llm_client_protocol(self) -> None:
        client: LLMClient = FixtureLLMClient([])
        assert hasattr(client, "complete")


class TestErrorEntries:
    @pytest.mark.parametrize(
        "error", [LLMTransportError("net down"), LLMAuthError("no creds")]
    )
    def test_r6_exception_entries_are_raised(self, error: Exception) -> None:
        client = FixtureLLMClient([error])  # type: ignore[list-item]
        with pytest.raises(type(error)) as excinfo:
            client.complete(a_request())
        assert excinfo.value is error

    def test_r6_raised_entry_still_records_the_call(self) -> None:
        client = FixtureLLMClient([LLMTransportError("net down")])
        with pytest.raises(LLMTransportError):
            client.complete(a_request("recorded anyway"))
        assert len(client.calls) == 1
        assert client.calls[0].messages[0].content == "recorded anyway"

    def test_r6_script_continues_after_an_error_entry(self) -> None:
        client = FixtureLLMClient(
            [LLMTransportError("blip"), tool_response(Echo, {"value": "after"})]
        )
        with pytest.raises(LLMTransportError):
            client.complete(a_request())
        assert client.complete(a_request()).tool_calls[0].input == {"value": "after"}


class TestCallRecording:
    def test_r6_full_request_captured(self) -> None:
        client = FixtureLLMClient([tool_response(Echo, {"value": "v"})])
        request = a_request("the whole ask")
        client.complete(request)
        recorded = client.calls[0]
        assert recorded is request
        assert recorded.system == "SYSTEM"
        assert recorded.tools == [SPEC]
        assert recorded.tool_choice == "echo"
        assert recorded.max_tokens == 77
        assert [m.content for m in recorded.messages] == ["the whole ask"]

    def test_r6_calls_accumulate_in_order(self) -> None:
        client = FixtureLLMClient([tool_response(Echo, {"value": "v"})] * 3)
        for i in range(3):
            client.complete(a_request(f"ask {i}"))
        assert [c.messages[0].content for c in client.calls] == ["ask 0", "ask 1", "ask 2"]

    def test_r6_recorded_requests_are_immutable_snapshots(self) -> None:
        from pydantic import ValidationError

        client = FixtureLLMClient([tool_response(Echo, {"value": "v"})])
        client.complete(a_request())
        with pytest.raises(ValidationError):
            client.calls[0].system = "tampered"  # type: ignore[misc]


class TestOnCallHook:
    def test_r6_hook_receives_each_request(self) -> None:
        seen: list[str] = []
        client = FixtureLLMClient(
            [tool_response(Echo, {"value": "v"})] * 2,
            on_call=lambda request: seen.append(request.messages[0].content),
        )
        client.complete(a_request("first"))
        client.complete(a_request("second"))
        assert seen == ["first", "second"]

    def test_r6_hook_runs_before_an_error_entry_is_raised(self) -> None:
        seen: list[int] = []
        client = FixtureLLMClient(
            [LLMTransportError("boom")], on_call=lambda _r: seen.append(1)
        )
        with pytest.raises(LLMTransportError):
            client.complete(a_request())
        assert seen == [1]

    def test_r6_hook_runs_even_when_the_script_is_exhausted(self) -> None:
        seen: list[int] = []
        client = FixtureLLMClient([], on_call=lambda _r: seen.append(1))
        with pytest.raises(AssertionError):
            client.complete(a_request())
        assert seen == [1]

    def test_r6_hook_exception_propagates(self) -> None:
        def boom(_request: LLMRequest) -> None:
            raise RuntimeError("hook failed")

        with pytest.raises(RuntimeError):
            FixtureLLMClient([tool_response(Echo, {"value": "v"})], on_call=boom).complete(
                a_request()
            )


class TestExhaustion:
    def test_r6_exhaustion_raises_assertion_error_not_llm_error(self) -> None:
        client = FixtureLLMClient([tool_response(Echo, {"value": "v"})])
        client.complete(a_request())
        with pytest.raises(AssertionError) as excinfo:
            client.complete(a_request())
        message = str(excinfo.value)
        assert "script exhausted" in message
        assert "call 2 requested" in message
        assert "1 scripted" in message

    def test_r6_exhaustion_is_not_an_llm_error_subclass(self) -> None:
        from draftsmith.llm.client import LLMError

        client = FixtureLLMClient([])
        with pytest.raises(AssertionError) as excinfo:
            client.complete(a_request())
        assert not isinstance(excinfo.value, LLMError)

    def test_r6_remaining_after_overrun_is_reported_as_negative(self) -> None:
        """Documented quirk: `remaining` is script minus calls, so an overrun
        drives it below zero (see report note S5)."""
        client = FixtureLLMClient([])
        with pytest.raises(AssertionError):
            client.complete(a_request())
        assert client.remaining == -1


class TestToolResponseHelper:
    def test_r6_builds_a_valid_single_tool_call_response(self) -> None:
        response = tool_response(Echo, {"value": "hi", "count": 2})
        assert isinstance(response, LLMResponse)
        assert len(response.tool_calls) == 1
        assert response.tool_calls[0].name == "echo"
        assert response.tool_calls[0].input == {"value": "hi", "count": 2}
        assert response.stop_reason == "tool_use"
        assert response.text is None

    def test_r6_tool_name_matches_structured_callers_derivation(self) -> None:
        assert tool_response(TurnLike, {}).tool_calls[0].name == tool_name_for(TurnLike)

    def test_r6_accepts_a_model_instance(self) -> None:
        turn = TurnLike(notes=["a"], question="Q?", complete=False)
        response = tool_response(turn)
        assert response.tool_calls[0].name == "turn_like"
        assert response.tool_calls[0].input["question"] == "Q?"
        assert response.tool_calls[0].input["notes"] == ["a"]

    def test_r6_instance_payload_override_wins(self) -> None:
        turn = TurnLike(question="Q?", complete=False)
        response = tool_response(turn, {"question": "override", "complete": False})
        assert response.tool_calls[0].input == {"question": "override", "complete": False}

    def test_r6_tool_name_override_for_wrong_name_scenarios(self) -> None:
        response = tool_response(Echo, {"value": "v"}, tool_name="some_other_tool")
        assert response.tool_calls[0].name == "some_other_tool"

    def test_r6_text_and_stop_reason_overrides(self) -> None:
        response = tool_response(Echo, {"value": "v"}, text="chatty", stop_reason="end_turn")
        assert response.text == "chatty"
        assert response.stop_reason == "end_turn"

    def test_r6_payload_is_not_validated_so_scenarios_can_script_invalid_ones(self) -> None:
        response = tool_response(Echo, {"totally": "wrong"})
        assert response.tool_calls[0].input == {"totally": "wrong"}

    def test_r6_missing_payload_defaults_to_empty_dict(self) -> None:
        assert tool_response(Echo).tool_calls[0].input == {}

    def test_r6_payload_mapping_is_copied(self) -> None:
        payload = {"value": "v"}
        response = tool_response(Echo, payload)
        payload["value"] = "mutated"
        assert response.tool_calls[0].input == {"value": "v"}
