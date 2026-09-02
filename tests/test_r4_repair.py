"""R4: the pinned repair-retry template.

Exactly one repair attempt; the repair request preserves the system prompt,
tool spec and tool_choice; the failing assistant turn is echoed then the user
repair turn appended; problem lines are `<dotted.loc>: <msg>` per pydantic
error (in order) or the single `expected exactly one <tool_name> tool call`.

Assertions normalize whitespace where the spec wraps a sentence (A-d2).
"""

from __future__ import annotations

import pytest
from pydantic import BaseModel, Field

from draftsmith.llm.client import Message
from draftsmith.llm.fixture import FixtureLLMClient, tool_response
from draftsmith.llm.structured import (
    RequestParts,
    StageError,
    StructuredCaller,
    repair_prompt,
)

from .conftest import Echo, Multi, TurnLike, normalize_ws, raw_response

PARTS = RequestParts(
    system="SYSTEM PROMPT",
    messages=[Message(role="user", content="original ask")],
    max_tokens=1234,
)

INSTRUCTION = (
    "Call the {name} tool again with a corrected payload that satisfies its "
    "input schema. Do not include any other content."
)


def run_until_failure(script: list[object], model: type[BaseModel] = Echo) -> FixtureLLMClient:
    client = FixtureLLMClient(list(script))  # type: ignore[arg-type]
    with pytest.raises(StageError):
        StructuredCaller("INTERVIEW").call(client, PARTS, model)
    return client


def repair_turn(client: FixtureLLMClient) -> str:
    return client.calls[1].messages[-1].content


class TestExactlyOneRepairAttempt:
    def test_r4_first_failure_buys_exactly_one_retry(self) -> None:
        client = run_until_failure([tool_response(Echo, {})] * 2)
        assert len(client.calls) == 2

    def test_r4_no_third_attempt_even_with_more_script_available(self) -> None:
        client = FixtureLLMClient(
            [
                tool_response(Echo, {}),
                tool_response(Echo, {}),
                tool_response(Echo, {"value": "would have worked"}),
            ]
        )
        with pytest.raises(StageError):
            StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        assert len(client.calls) == 2
        assert client.remaining == 1

    def test_r4_success_on_the_first_try_makes_no_repair_call(self) -> None:
        client = FixtureLLMClient([tool_response(Echo, {"value": "ok"})])
        StructuredCaller("INTERVIEW").call(client, PARTS, Echo)
        assert len(client.calls) == 1


class TestRepairRequestIsOtherwiseIdentical:
    def setup_client(self) -> FixtureLLMClient:
        return run_until_failure([tool_response(Echo, {})] * 2)

    def test_r4_same_system_prompt(self) -> None:
        client = self.setup_client()
        assert client.calls[1].system == client.calls[0].system == "SYSTEM PROMPT"

    def test_r4_same_tool_spec(self) -> None:
        client = self.setup_client()
        assert client.calls[1].tools == client.calls[0].tools
        assert client.calls[1].tools[0].input_schema == Echo.model_json_schema()

    def test_r4_same_tool_choice(self) -> None:
        client = self.setup_client()
        assert client.calls[1].tool_choice == client.calls[0].tool_choice == "echo"

    def test_r4_same_max_tokens(self) -> None:
        client = self.setup_client()
        assert client.calls[1].max_tokens == client.calls[0].max_tokens == 1234

    def test_r4_original_messages_preserved_then_two_appended(self) -> None:
        client = self.setup_client()
        first, second = client.calls[0].messages, client.calls[1].messages
        assert second[: len(first)] == first
        assert len(second) == len(first) + 2
        assert [m.role for m in second[-2:]] == ["assistant", "user"]


class TestAssistantEcho:
    def test_r4_failing_assistant_turn_is_echoed_before_the_repair_ask(self) -> None:
        client = run_until_failure(
            [raw_response(text="here is my answer, sorry"), raw_response(text="again")]
        )
        echo = client.calls[1].messages[-2]
        assert echo.role == "assistant"
        assert echo.content == "here is my answer, sorry"

    def test_a_d8_tool_calls_echoed_as_sorted_json_when_no_text(self) -> None:
        client = run_until_failure([tool_response(Echo, {"b": 2, "a": 1})] * 2)
        echo = client.calls[1].messages[-2].content
        assert echo == '[{"input": {"a": 1, "b": 2}, "name": "echo"}]'

    def test_a_d8_placeholder_when_response_is_empty(self) -> None:
        client = run_until_failure([raw_response([], text=None)] * 2)
        assert client.calls[1].messages[-2].content == "(no content)"

    def test_a_d8_whitespace_only_text_falls_through_to_tool_calls(self) -> None:
        client = run_until_failure(
            [tool_response(Echo, {"a": 1}, text="   \n  ")] * 2
        )
        assert client.calls[1].messages[-2].content.startswith("[{")


class TestTemplateShape:
    def test_r4_header_names_the_tool(self) -> None:
        client = run_until_failure([tool_response(Echo, {})] * 2)
        first_line = repair_turn(client).splitlines()[0]
        assert first_line == "Your previous response did not produce a valid echo tool call."

    def test_r4_problems_block_present(self) -> None:
        lines = repair_turn(run_until_failure([tool_response(Echo, {})] * 2)).splitlines()
        assert "Problems:" in lines
        assert lines.index("Problems:") == 1

    def test_r4_instruction_sentence_present_modulo_wrapping(self) -> None:
        """A-d2: the spec wraps this sentence across two lines; compare with
        whitespace normalized."""
        repair = repair_turn(run_until_failure([tool_response(Echo, {})] * 2))
        assert normalize_ws(INSTRUCTION.format(name="echo")) in normalize_ws(repair)

    def test_r4_full_template_order(self) -> None:
        repair = repair_turn(run_until_failure([tool_response(Echo, {})] * 2))
        normalized = normalize_ws(repair)
        assert normalized == normalize_ws(
            "Your previous response did not produce a valid echo tool call.\n"
            "Problems:\n"
            "- value: Field required\n"
            + INSTRUCTION.format(name="echo")
        )

    def test_r4_repair_prompt_helper_matches_the_template(self) -> None:
        built = repair_prompt("interview_turn", ["a: Field required", "b: bad"])
        assert built.splitlines()[0] == (
            "Your previous response did not produce a valid interview_turn tool call."
        )
        assert built.splitlines()[1] == "Problems:"
        assert built.splitlines()[2:4] == ["- a: Field required", "- b: bad"]
        assert normalize_ws(INSTRUCTION.format(name="interview_turn")) in normalize_ws(built)


class TestProblemLines:
    def test_r4_pydantic_error_renders_dotted_loc_and_msg(self) -> None:
        client = run_until_failure([tool_response(Echo, {"value": "v", "count": "x"})] * 2)
        assert "- count: Input should be a valid integer" in repair_turn(client)

    def test_r4_nested_loc_is_dotted(self) -> None:
        class Inner(BaseModel):
            depth: int

        class Outer(BaseModel):
            """Return the outer payload."""

            items: list[Inner] = Field(default_factory=list)

        client = run_until_failure(
            [tool_response(Outer, {"items": [{"depth": "no"}]})] * 2, model=Outer
        )
        assert "- items.0.depth: Input should be a valid integer" in repair_turn(client)

    def test_r4_multiple_errors_produce_multiple_lines_in_order(self) -> None:
        client = run_until_failure([tool_response(Multi, {})] * 2, model=Multi)
        problems = [ln for ln in repair_turn(client).splitlines() if ln.startswith("- ")]
        assert problems == [
            "- alpha: Field required",
            "- beta: Field required",
            "- gamma: Field required",
        ]

    def test_a_d3_model_validator_renders_as_root(self) -> None:
        client = run_until_failure(
            [tool_response(TurnLike, {"complete": True, "question": "hm?"})] * 2,
            model=TurnLike,
        )
        problems = [ln for ln in repair_turn(client).splitlines() if ln.startswith("- ")]
        assert problems == [
            "- <root>: Value error, a completed turn must not carry a question"
        ]

    @pytest.mark.parametrize(
        "script_factory",
        [
            pytest.param(lambda: [raw_response(text="no tool")] * 2, id="missing"),
            pytest.param(
                lambda: [tool_response(Echo, {"value": "v"}, tool_name="nope")] * 2,
                id="wrong_name",
            ),
            pytest.param(
                lambda: [raw_response([("echo", {"value": "a"}), ("echo", {"value": "b"})])] * 2,
                id="two_calls",
            ),
        ],
    )
    def test_r4_tool_call_shape_failures_use_the_single_pinned_line(
        self, script_factory: object
    ) -> None:
        client = run_until_failure(script_factory())  # type: ignore[operator]
        problems = [ln for ln in repair_turn(client).splitlines() if ln.startswith("- ")]
        assert problems == ["- expected exactly one echo tool call"]

    def test_r4_problem_lines_never_echo_payload_values(self) -> None:
        secret = "SUPER-SECRET-PAYLOAD-4c1f"
        client = run_until_failure([tool_response(Echo, {"value": secret, "count": "x"})] * 2)
        repair = repair_turn(client)
        problems = [ln for ln in repair.splitlines() if ln.startswith("- ")]
        assert all(secret not in line for line in problems)

    def test_r4_empty_error_list_falls_back_to_a_generic_line(self) -> None:
        from draftsmith.llm.structured import _problem_lines

        class NoErrors:
            def errors(self, **_kwargs: object) -> list[dict[str, object]]:
                return []

        assert _problem_lines(NoErrors()) == ["payload failed schema validation"]  # type: ignore[arg-type]
