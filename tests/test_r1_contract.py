"""R1: the provider-agnostic LLM contract.

Frozen models, required vs optional fields, role-literal enforcement,
tool_choice naming a tool, the models' extra-field policy, protocol
satisfaction, and an AST assertion that no provider SDK type or import appears
in llm/client.py.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest
from pydantic import ValidationError

from draftsmith.llm import client as client_module
from draftsmith.llm.client import (
    DEFAULT_MAX_TOKENS,
    LLMClient,
    LLMRequest,
    LLMResponse,
    Message,
    ToolCall,
    ToolSpec,
)
from draftsmith.llm.fixture import FixtureLLMClient

CLIENT_SOURCE = Path(client_module.__file__)

SPEC = ToolSpec(
    name="echo",
    description="Return the echo payload.",
    input_schema={"type": "object"},
)


def a_request(**overrides: object) -> LLMRequest:
    kwargs: dict[str, object] = {
        "system": "You are a solutions architect.",
        "messages": [Message(role="user", content="hello")],
        "tools": [SPEC],
        "tool_choice": "echo",
    }
    kwargs.update(overrides)
    return LLMRequest(**kwargs)  # type: ignore[arg-type]


class TestFrozenModels:
    @pytest.mark.parametrize(
        ("instance", "field", "value"),
        [
            (Message(role="user", content="hi"), "content", "tampered"),
            (SPEC, "name", "other"),
            (a_request(), "tool_choice", "other"),
            (ToolCall(name="echo", input={}), "name", "other"),
            (LLMResponse(), "text", "tampered"),
        ],
    )
    def test_r1_models_are_frozen(self, instance: object, field: str, value: str) -> None:
        with pytest.raises(ValidationError):
            setattr(instance, field, value)

    def test_r1_frozen_models_are_hashable_where_scalar(self) -> None:
        assert Message(role="user", content="hi") == Message(role="user", content="hi")

    def test_r1_list_fields_are_lists_per_a_d9(self) -> None:
        """A-d9: the spec pins list[...] for messages/tools/tool_calls, so the
        containers are lists — attribute rebinding is blocked, list *contents*
        remain mutable. Pinned as implemented; flagged as S3 in the report."""
        request = a_request()
        assert isinstance(request.messages, list)
        assert isinstance(request.tools, list)
        assert isinstance(LLMResponse().tool_calls, list)
        with pytest.raises(ValidationError):
            request.messages = []  # type: ignore[misc]

    def test_r1_construction_copies_caller_lists(self) -> None:
        """A caller's list is copied at validation, so later mutation of the
        original cannot reach into the model."""
        messages = [Message(role="user", content="hi")]
        request = a_request(messages=messages)
        messages.append(Message(role="user", content="late"))
        assert len(request.messages) == 1


class TestRequiredAndOptionalFields:
    @pytest.mark.parametrize("missing", ["system", "tool_choice", "messages"])
    def test_r1_request_required_fields(self, missing: str) -> None:
        kwargs: dict[str, object] = {"system": "s", "tool_choice": "echo", "messages": []}
        del kwargs[missing]
        with pytest.raises(ValidationError):
            LLMRequest(**kwargs)  # type: ignore[arg-type]

    def test_r1_request_optional_fields_default(self) -> None:
        request = LLMRequest(system="s", tool_choice="echo", messages=[])
        assert request.tools == []
        assert request.max_tokens == DEFAULT_MAX_TOKENS

    def test_a_d7_default_max_tokens_value(self) -> None:
        assert DEFAULT_MAX_TOKENS == 4096

    @pytest.mark.parametrize("missing", ["name", "description", "input_schema"])
    def test_r1_toolspec_required_fields(self, missing: str) -> None:
        kwargs: dict[str, object] = {
            "name": "echo",
            "description": "d",
            "input_schema": {"type": "object"},
        }
        del kwargs[missing]
        with pytest.raises(ValidationError):
            ToolSpec(**kwargs)  # type: ignore[arg-type]

    def test_r1_toolcall_requires_name_and_input(self) -> None:
        with pytest.raises(ValidationError):
            ToolCall(name="echo")  # type: ignore[call-arg]
        with pytest.raises(ValidationError):
            ToolCall(input={})  # type: ignore[call-arg]

    def test_r1_response_fields_all_optional(self) -> None:
        response = LLMResponse()
        assert response.text is None
        assert response.tool_calls == []
        assert response.stop_reason is None

    def test_r1_toolcall_input_is_raw_and_unvalidated(self) -> None:
        """Deliberate per the PR: a bad payload must become a repairable
        validation failure, not an adapter crash."""
        call = ToolCall(name="echo", input={"anything": [1, {"nested": None}]})
        assert call.input["anything"][1]["nested"] is None

    def test_r1_message_content_required(self) -> None:
        with pytest.raises(ValidationError):
            Message(role="user")  # type: ignore[call-arg]


class TestRoleLiteral:
    @pytest.mark.parametrize("role", ["user", "assistant"])
    def test_r1_valid_roles_accepted(self, role: str) -> None:
        assert Message(role=role, content="c").role == role  # type: ignore[arg-type]

    @pytest.mark.parametrize("role", ["system", "tool", "User", "", "developer", None, 1])
    def test_r1_invalid_roles_rejected(self, role: object) -> None:
        with pytest.raises(ValidationError):
            Message(role=role, content="c")  # type: ignore[arg-type]


class TestToolChoice:
    def test_r1_tool_choice_names_a_tool_in_the_request(self) -> None:
        request = a_request()
        assert request.tool_choice in {tool.name for tool in request.tools}

    def test_r1_tool_choice_is_a_plain_string_not_a_provider_encoding(self) -> None:
        assert isinstance(a_request().tool_choice, str)

    def test_r1_tool_choice_naming_an_absent_tool_is_not_model_enforced(self) -> None:
        """Documented behavior: the model does not cross-validate tool_choice
        against tools; StructuredCaller always builds them together (R3).
        Flagged as S2 in the report."""
        request = a_request(tool_choice="not_a_tool")
        assert request.tool_choice not in {tool.name for tool in request.tools}


class TestExtraFieldPolicy:
    @pytest.mark.parametrize(
        "factory",
        [
            lambda: Message(role="user", content="c", surprise=1),
            lambda: ToolSpec(name="n", description="d", input_schema={}, surprise=1),
            lambda: LLMResponse(surprise=1),
            lambda: ToolCall(name="n", input={}, surprise=1),
        ],
    )
    def test_r1_unknown_fields_are_ignored_not_stored(self, factory: object) -> None:
        """The models configure only frozen=True, so pydantic's default
        extra='ignore' applies: unknown keys are dropped, never surfaced.
        Pinned as implemented; flagged as S1 in the report."""
        model = factory()  # type: ignore[operator]
        assert not hasattr(model, "surprise")
        assert "surprise" not in model.model_dump()


class TestProtocol:
    def test_r1_protocol_has_exactly_one_method(self) -> None:
        methods = [
            name
            for name, value in vars(LLMClient).items()
            if callable(value) and not name.startswith("_")
        ]
        assert methods == ["complete"]

    def test_r1_complete_signature_is_request_to_response(self) -> None:
        signature = inspect.signature(LLMClient.complete)
        params = list(signature.parameters)
        assert params == ["self", "request"]
        assert signature.parameters["request"].annotation in (LLMRequest, "LLMRequest")
        assert signature.return_annotation in (LLMResponse, "LLMResponse")

    def test_r1_fixture_client_satisfies_the_protocol(self) -> None:
        fixture: LLMClient = FixtureLLMClient([])
        assert callable(fixture.complete)


class TestNoProviderSdkTypes:
    """R1: no provider SDK type appears anywhere in this module's signatures."""

    FORBIDDEN = ("boto3", "botocore", "anthropic", "openai", "bedrock")

    def module_ast(self) -> ast.Module:
        return ast.parse(CLIENT_SOURCE.read_text(encoding="utf-8"))

    def test_r1_no_sdk_imports_in_client_module(self) -> None:
        imported: set[str] = set()
        for node in ast.walk(self.module_ast()):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        assert imported <= {"__future__", "typing", "pydantic"}, imported
        assert not imported & set(self.FORBIDDEN)

    def test_r1_no_sdk_token_in_any_annotation(self) -> None:
        annotations: list[str] = []
        for node in ast.walk(self.module_ast()):
            if isinstance(node, ast.AnnAssign) and node.annotation is not None:
                annotations.append(ast.unparse(node.annotation))
            elif isinstance(node, ast.FunctionDef):
                annotations.extend(
                    ast.unparse(arg.annotation)
                    for arg in node.args.args
                    if arg.annotation is not None
                )
                if node.returns is not None:
                    annotations.append(ast.unparse(node.returns))
        assert annotations, "no annotations found — the AST walk is broken"
        lowered = " ".join(annotations).lower()
        for token in self.FORBIDDEN:
            assert token not in lowered

    def test_r1_client_module_imports_nothing_from_draftsmith(self) -> None:
        source = CLIENT_SOURCE.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("draftsmith")
            if isinstance(node, ast.Import):
                assert all(not a.name.startswith("draftsmith") for a in node.names)
