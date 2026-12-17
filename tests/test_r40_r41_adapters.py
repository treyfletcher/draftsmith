"""R40/R41: the two provider adapters — laziness, protocol, and the wire mapping.

Neither `boto3` nor `anthropic` is installed in this environment, which is the
point: every test here runs on plain dicts and injected transport stubs, so the
whole request/response mapping is exercised with no SDK and no network (AC12,
AC13, R45).

The built request is asserted **key by key** against each provider's documented
shape rather than by equality with a blob, so a wrong key name fails with the
key named.
"""

from __future__ import annotations

import ast
import inspect
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, ClassVar

import pytest

from draftsmith.adapters import (
    FALLBACK_LABEL,
    MAX_ADAPTER_MESSAGE_CHARS,
    ProviderUnavailableError,
    adapter_message,
    safe_class_name,
    sdk_installed,
)
from draftsmith.adapters import anthropic as anthropic_adapter
from draftsmith.adapters import bedrock as bedrock_adapter
from draftsmith.llm.client import (
    LLMAuthError,
    LLMClient,
    LLMError,
    LLMRequest,
    LLMResponse,
    LLMResponseError,
    LLMTransportError,
    Message,
    ToolSpec,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
ADAPTERS = (bedrock_adapter, anthropic_adapter)
SDK_ROOTS = ("boto3", "botocore", "anthropic")

TOOL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"question": {"type": "string"}, "complete": {"type": "boolean"}},
    "required": ["question", "complete"],
    "additionalProperties": False,
}


def executable_source(module: Any) -> str:
    """The module's code with docstrings and comments dropped.

    Both adapters *document* what they refuse to do (`never passes api_key=`),
    so a raw grep for the forbidden construct finds the promise as well as its
    violation. Only the executable text can tell them apart.
    """
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            body[0] = ast.Expr(value=ast.Constant(value=Ellipsis))
    return ast.unparse(ast.fix_missing_locations(tree))


def a_request(**overrides: Any) -> LLMRequest:
    payload: dict[str, Any] = {
        "system": "You are a senior AWS solutions architect.",
        "messages": [
            Message(role="assistant", content="What are you building?"),
            Message(role="user", content="An internal ordering app."),
        ],
        "tools": [
            ToolSpec(
                name="interview_turn",
                description="Record the turn.",
                input_schema=dict(TOOL_SCHEMA),
            )
        ],
        "tool_choice": "interview_turn",
        "max_tokens": 4096,
    }
    payload.update(overrides)
    return LLMRequest(**payload)


class BoomError(Exception):
    """A stand-in SDK exception; `response`/`status_code` are duck-typed.

    Named with the conventional ``Error`` suffix because that is what real SDK
    exception classes look like and what the R42 class-name guard requires
    (BUG-9); these tests are about `failure_shape`'s duck-typing, not about the
    guard, so the name should not be the thing under test.
    """

    def __init__(self, message: str = "boom", **attributes: Any) -> None:
        super().__init__(message)
        for name, value in attributes.items():
            setattr(self, name, value)


class StubRuntime:
    """A Bedrock runtime stub: returns a canned dict or raises."""

    def __init__(self, result: Any = None, error: BaseException | None = None) -> None:
        self.result = result
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def converse(self, **payload: Any) -> Any:
        self.calls.append(payload)
        if self.error is not None:
            raise self.error
        return self.result


class StubMessages:
    def __init__(self, outer: StubMessagesApi) -> None:
        self._outer = outer

    def create(self, **payload: Any) -> Any:
        self._outer.calls.append(payload)
        if self._outer.error is not None:
            raise self._outer.error
        return self._outer.result


class StubMessagesApi:
    """An Anthropic client stub exposing `.messages.create`."""

    def __init__(self, result: Any = None, error: BaseException | None = None) -> None:
        self.result = result
        self.error = error
        self.calls: list[dict[str, Any]] = []
        self.messages = StubMessages(self)


class TestProtocolAndLazinessR40:
    @pytest.mark.parametrize(
        ("module", "client_name"),
        [(bedrock_adapter, "BedrockClient"), (anthropic_adapter, "AnthropicClient")],
    )
    def test_r40_the_client_satisfies_the_llm_client_protocol(
        self, module: Any, client_name: str
    ) -> None:
        client_type = getattr(module, client_name)
        signature = inspect.signature(client_type.complete)
        assert list(signature.parameters) == ["self", "request"]
        assert signature.parameters["request"].annotation in {"LLMRequest", LLMRequest}
        assert signature.return_annotation in {"LLMResponse", LLMResponse}
        instance = (
            client_type("m", runtime=StubRuntime())
            if client_name == "BedrockClient"
            else client_type("m", messages_api=StubMessagesApi())
        )
        assert callable(instance.complete)
        # Structural conformance, checked the way the codebase consumes it: a
        # variable annotated `LLMClient` accepts it, and mypy verifies that.
        accepted: LLMClient = instance
        assert accepted is instance

    @pytest.mark.parametrize("module", ADAPTERS, ids=["bedrock", "anthropic"])
    def test_r1_no_provider_type_appears_in_a_public_signature(self, module: Any) -> None:
        """R1: the seam stays SDK-free — every annotation is a builtin, an
        `llm` type, or `Any`."""
        source = Path(module.__file__).read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
                continue
            annotations = [
                ast.unparse(argument.annotation)
                for argument in node.args.args + node.args.kwonlyargs
                if argument.annotation is not None
            ]
            if node.returns is not None:
                annotations.append(ast.unparse(node.returns))
            for annotation in annotations:
                for token in SDK_ROOTS:
                    assert token not in annotation, (node.name, annotation)

    def test_r40_neither_sdk_is_installed_in_this_environment(self) -> None:
        """The premise of every other test here. If this ever fails, the
        laziness tests below stop proving anything and must be re-read."""
        assert not sdk_installed("boto3")
        assert not sdk_installed("anthropic")

    @pytest.mark.parametrize(
        "module_path",
        [
            "draftsmith",
            "draftsmith.web",
            "draftsmith.web.app",
            "draftsmith.web.provider",
            "draftsmith.web.__main__",
            "draftsmith.adapters",
            "draftsmith.adapters.bedrock",
            "draftsmith.adapters.anthropic",
        ],
    )
    def test_r40_importing_a_module_never_imports_an_sdk(self, module_path: str) -> None:
        """AC12, checked in a fresh interpreter per module so an earlier import
        in this process cannot mask an eager one."""
        code = (
            "import sys, importlib;"
            f"importlib.import_module({module_path!r});"
            "print(sorted(m for m in sys.modules "
            f"if m.split('.')[0] in {SDK_ROOTS!r}))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=True,
        )
        assert completed.stdout.strip() == "[]", completed.stdout

    @pytest.mark.parametrize(
        ("module", "builder", "sdk", "extra"),
        [
            (bedrock_adapter, "build_runtime", "boto3", "draftsmith[aws]"),
            (anthropic_adapter, "build_messages_api", "anthropic", "draftsmith[anthropic]"),
        ],
    )
    def test_r40_building_a_transport_without_the_sdk_names_the_extra(
        self, module: Any, builder: str, sdk: str, extra: str
    ) -> None:
        with pytest.raises(ProviderUnavailableError) as excinfo:
            getattr(module, builder)()
        message = str(excinfo.value)
        assert sdk in message
        assert extra in message
        assert "\n" not in message
        assert len(message) <= MAX_ADAPTER_MESSAGE_CHARS

    @pytest.mark.parametrize("module", ADAPTERS, ids=["bedrock", "anthropic"])
    def test_r40_the_sdk_import_is_inside_a_function(self, module: Any) -> None:
        """Module-level `import boto3` would defeat R40 however careful the
        rest of the module is, so pin the *placement*, not just the effect."""
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        for node in tree.body:  # top level only
            assert not isinstance(node, ast.Import) or all(
                alias.name.split(".")[0] not in SDK_ROOTS for alias in node.names
            ), ast.unparse(node)
            assert not isinstance(node, ast.ImportFrom) or (
                node.module or ""
            ).split(".")[0] not in SDK_ROOTS

    def test_r40_each_sdk_appears_in_exactly_one_module(self) -> None:
        """R44's rule, re-checked over the new files from the package side."""
        package = REPO_ROOT / "draftsmith"
        pairs = (
            ("boto3", "adapters/bedrock.py"),
            ("anthropic", "adapters/anthropic.py"),
        )
        for sdk, expected in pairs:
            importers = set()
            for path in sorted(package.rglob("*.py")):
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    names: list[str] = []
                    if isinstance(node, ast.Import):
                        names = [alias.name for alias in node.names]
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        names = [node.module]
                    if any(name.split(".")[0] == sdk for name in names):
                        importers.add(str(path.relative_to(package)))
            assert importers == {expected}, (sdk, importers)

    def test_r40_no_adapter_accepts_a_credential_argument(self) -> None:
        """Security considerations, "Key hygiene": no key parameter anywhere."""
        for module in ADAPTERS:
            source = Path(module.__file__).read_text(encoding="utf-8")
            code = executable_source(module)
            for node in ast.walk(ast.parse(source)):
                if not isinstance(node, ast.FunctionDef):
                    continue
                names = [
                    argument.arg
                    for argument in node.args.args + node.args.kwonlyargs
                ]
                for name in names:
                    lowered = name.lower()
                    assert "key" not in lowered or lowered == "api_key_present", name
                    assert "secret" not in lowered and "token" not in lowered, name
            assert "api_key=" not in code, "a key is passed to the SDK"


class TestBedrockBuildRequestR41:
    def test_r41_top_level_key_set_matches_the_converse_shape(self) -> None:
        payload = bedrock_adapter.build_request(a_request(), "model-x")
        assert set(payload) == {
            "modelId",
            "messages",
            "inferenceConfig",
            "system",
            "toolConfig",
        }

    def test_r41_model_and_inference_config(self) -> None:
        payload = bedrock_adapter.build_request(a_request(max_tokens=1234), "model-x")
        assert payload["modelId"] == "model-x"
        assert payload["inferenceConfig"] == {"maxTokens": 1234}

    def test_r41_messages_use_the_content_block_form(self) -> None:
        payload = bedrock_adapter.build_request(a_request(), "m")
        assert payload["messages"] == [
            {"role": "assistant", "content": [{"text": "What are you building?"}]},
            {"role": "user", "content": [{"text": "An internal ordering app."}]},
        ]

    def test_r41_system_is_a_list_of_text_blocks(self) -> None:
        payload = bedrock_adapter.build_request(a_request(system="be brief"), "m")
        assert payload["system"] == [{"text": "be brief"}]

    def test_r41_tool_config_and_forced_tool_choice(self) -> None:
        payload = bedrock_adapter.build_request(a_request(), "m")
        tool_config = payload["toolConfig"]
        assert set(tool_config) == {"tools", "toolChoice"}
        assert tool_config["toolChoice"] == {"tool": {"name": "interview_turn"}}
        spec = tool_config["tools"][0]["toolSpec"]
        assert set(spec) == {"name", "description", "inputSchema"}
        assert spec["name"] == "interview_turn"
        assert spec["description"] == "Record the turn."
        assert spec["inputSchema"] == {"json": TOOL_SCHEMA}

    def test_r41_empty_system_and_tools_are_omitted(self) -> None:
        payload = bedrock_adapter.build_request(
            a_request(system="", tools=[], tool_choice=""), "m"
        )
        assert "system" not in payload
        assert "toolConfig" not in payload
        assert set(payload) == {"modelId", "messages", "inferenceConfig"}

    def test_r41_tools_without_a_forced_choice_omit_tool_choice(self) -> None:
        payload = bedrock_adapter.build_request(a_request(tool_choice=""), "m")
        assert "toolChoice" not in payload["toolConfig"]

    def test_r41_the_built_payload_does_not_alias_the_request_schema(self) -> None:
        """A frozen request must survive an SDK that mutates what it is given."""
        request = a_request()
        payload = bedrock_adapter.build_request(request, "m")
        payload["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]["injected"] = True
        assert "injected" not in request.tools[0].input_schema

    def test_r41_build_request_is_total_and_deterministic(self) -> None:
        """A-k8: no validation, no exceptions, and the same input twice gives
        equal output."""
        request = a_request(system="", messages=[], tools=[], tool_choice="")
        assert bedrock_adapter.build_request(request, "m") == bedrock_adapter.build_request(
            request, "m"
        )

    def test_r41_the_payload_is_json_serialisable(self) -> None:
        json.dumps(bedrock_adapter.build_request(a_request(), "m"))


class TestAnthropicBuildRequestR41:
    def test_r41_top_level_key_set_matches_the_messages_shape(self) -> None:
        payload = anthropic_adapter.build_request(a_request(), "model-y")
        assert set(payload) == {"model", "max_tokens", "messages", "system", "tools", "tool_choice"}

    def test_r41_model_and_max_tokens(self) -> None:
        payload = anthropic_adapter.build_request(a_request(max_tokens=99), "model-y")
        assert payload["model"] == "model-y"
        assert payload["max_tokens"] == 99

    def test_r41_messages_use_plain_string_content(self) -> None:
        payload = anthropic_adapter.build_request(a_request(), "m")
        assert payload["messages"] == [
            {"role": "assistant", "content": "What are you building?"},
            {"role": "user", "content": "An internal ordering app."},
        ]

    def test_r41_system_is_a_plain_string(self) -> None:
        payload = anthropic_adapter.build_request(a_request(system="be brief"), "m")
        assert payload["system"] == "be brief"

    def test_r41_tools_and_forced_tool_choice(self) -> None:
        payload = anthropic_adapter.build_request(a_request(), "m")
        assert payload["tool_choice"] == {"type": "tool", "name": "interview_turn"}
        tool = payload["tools"][0]
        assert set(tool) == {"name", "description", "input_schema"}
        assert tool["name"] == "interview_turn"
        assert tool["input_schema"] == TOOL_SCHEMA

    def test_r41_empty_system_and_tools_are_omitted(self) -> None:
        payload = anthropic_adapter.build_request(
            a_request(system="", tools=[], tool_choice=""), "m"
        )
        assert set(payload) == {"model", "max_tokens", "messages"}

    def test_r41_the_built_payload_does_not_alias_the_request_schema(self) -> None:
        request = a_request()
        payload = anthropic_adapter.build_request(request, "m")
        payload["tools"][0]["input_schema"]["injected"] = True
        assert "injected" not in request.tools[0].input_schema

    def test_r41_the_payload_is_json_serialisable(self) -> None:
        json.dumps(anthropic_adapter.build_request(a_request(), "m"))


def bedrock_payload(*, content: Any = None, stop_reason: str = "tool_use") -> dict[str, Any]:
    blocks = content if content is not None else [
        {"toolUse": {"name": "interview_turn", "input": {"complete": False}}}
    ]
    return {
        "output": {"message": {"role": "assistant", "content": blocks}},
        "stopReason": stop_reason,
    }


def anthropic_payload(*, content: Any = None, stop_reason: str = "tool_use") -> dict[str, Any]:
    blocks = content if content is not None else [
        {"type": "tool_use", "name": "interview_turn", "input": {"complete": False}}
    ]
    return {"content": blocks, "stop_reason": stop_reason}


class TestBedrockParseResponseR41:
    def test_r41_tool_use_round_trip(self) -> None:
        response = bedrock_adapter.parse_response(bedrock_payload())
        assert isinstance(response, LLMResponse)
        assert response.text is None
        assert response.stop_reason == "tool_use"
        assert len(response.tool_calls) == 1
        assert response.tool_calls[0].name == "interview_turn"
        assert response.tool_calls[0].input == {"complete": False}

    def test_r41_text_and_tool_use_together(self) -> None:
        response = bedrock_adapter.parse_response(
            bedrock_payload(
                content=[
                    {"text": "Thinking."},
                    {"toolUse": {"name": "interview_turn", "input": {"complete": True}}},
                ]
            )
        )
        assert response.text == "Thinking."
        assert len(response.tool_calls) == 1

    def test_r41_an_empty_tool_input_is_preserved_verbatim(self) -> None:
        """R1/R3: validating the payload is StructuredCaller's job, so `{}`
        must reach it rather than becoming an adapter error."""
        response = bedrock_adapter.parse_response(
            bedrock_payload(content=[{"toolUse": {"name": "t", "input": {}}}])
        )
        assert response.tool_calls[0].input == {}

    def test_r41_two_tool_calls_are_both_returned(self) -> None:
        """The adapter reports what arrived; R3 is where "exactly one" lives."""
        response = bedrock_adapter.parse_response(
            bedrock_payload(
                content=[
                    {"toolUse": {"name": "a", "input": {}}},
                    {"toolUse": {"name": "b", "input": {}}},
                ]
            )
        )
        assert [call.name for call in response.tool_calls] == ["a", "b"]

    def test_r41_unknown_block_types_are_skipped(self) -> None:
        """A-k5: a new provider block type must not be an outage."""
        response = bedrock_adapter.parse_response(
            bedrock_payload(
                content=[
                    {"reasoningContent": {"text": "internal"}},
                    {"toolUse": {"name": "t", "input": {}}},
                ]
            )
        )
        assert len(response.tool_calls) == 1

    @pytest.mark.parametrize("stop_reason", sorted(bedrock_adapter.KNOWN_STOP_REASONS))
    def test_r41_every_documented_stop_reason_parses(self, stop_reason: str) -> None:
        response = bedrock_adapter.parse_response(bedrock_payload(stop_reason=stop_reason))
        assert response.stop_reason == stop_reason

    @pytest.mark.parametrize(
        ("label", "payload"),
        [
            ("no output", {"stopReason": "tool_use"}),
            ("non-mapping output", {"output": [], "stopReason": "tool_use"}),
            ("non-mapping message", {"output": {"message": 3}, "stopReason": "tool_use"}),
            ("empty content", bedrock_payload(content=[])),
            ("non-list content", bedrock_payload(content={"text": "x"})),
            ("only unknown blocks", bedrock_payload(content=[{"reasoningContent": {}}])),
            ("tool use not a mapping", bedrock_payload(content=[{"toolUse": "nope"}])),
            ("missing tool name", bedrock_payload(content=[{"toolUse": {"input": {}}}])),
            ("empty tool name", bedrock_payload(content=[{"toolUse": {"name": "", "input": {}}}])),
            ("missing tool input", bedrock_payload(content=[{"toolUse": {"name": "t"}}])),
            (
                "non-dict tool input",
                bedrock_payload(content=[{"toolUse": {"name": "t", "input": ["a"]}}]),
            ),
            ("unknown stop reason", bedrock_payload(stop_reason="banana")),
            ("missing stop reason", {"output": {"message": {"content": [{"text": "x"}]}}}),
        ],
    )
    def test_r41_malformed_payloads_raise_llm_response_error(
        self, label: str, payload: dict[str, Any]
    ) -> None:
        with pytest.raises(LLMResponseError) as excinfo:
            bedrock_adapter.parse_response(payload)
        assert "\n" not in str(excinfo.value), label
        assert excinfo.value.__cause__ is None
        assert excinfo.value.__context__ is None


class TestAnthropicParseResponseR41:
    def test_r41_tool_use_round_trip(self) -> None:
        response = anthropic_adapter.parse_response(anthropic_payload())
        assert response.text is None
        assert response.stop_reason == "tool_use"
        assert response.tool_calls[0].name == "interview_turn"
        assert response.tool_calls[0].input == {"complete": False}

    def test_r41_text_and_tool_use_together(self) -> None:
        response = anthropic_adapter.parse_response(
            anthropic_payload(
                content=[
                    {"type": "text", "text": "Thinking."},
                    {"type": "tool_use", "name": "t", "input": {}},
                ]
            )
        )
        assert response.text == "Thinking."
        assert len(response.tool_calls) == 1

    def test_r41_thinking_blocks_are_skipped(self) -> None:
        response = anthropic_adapter.parse_response(
            anthropic_payload(
                content=[
                    {"type": "thinking", "thinking": "internal"},
                    {"type": "tool_use", "name": "t", "input": {}},
                ]
            )
        )
        assert len(response.tool_calls) == 1

    @pytest.mark.parametrize("stop_reason", sorted(anthropic_adapter.KNOWN_STOP_REASONS))
    def test_r41_every_documented_stop_reason_parses(self, stop_reason: str) -> None:
        assert (
            anthropic_adapter.parse_response(anthropic_payload(stop_reason=stop_reason)).stop_reason
            == stop_reason
        )

    @pytest.mark.parametrize(
        ("label", "payload"),
        [
            ("no content", {"stop_reason": "tool_use"}),
            ("empty content", anthropic_payload(content=[])),
            ("non-list content", anthropic_payload(content="text")),
            ("only unknown blocks", anthropic_payload(content=[{"type": "thinking"}])),
            ("missing tool name", anthropic_payload(content=[{"type": "tool_use", "input": {}}])),
            (
                "empty tool name",
                anthropic_payload(content=[{"type": "tool_use", "name": "", "input": {}}]),
            ),
            ("missing tool input", anthropic_payload(content=[{"type": "tool_use", "name": "t"}])),
            (
                "non-dict tool input",
                anthropic_payload(content=[{"type": "tool_use", "name": "t", "input": 5}]),
            ),
            ("unknown stop reason", anthropic_payload(stop_reason="banana")),
            ("missing stop reason", {"content": [{"type": "text", "text": "x"}]}),
        ],
    )
    def test_r41_malformed_payloads_raise_llm_response_error(
        self, label: str, payload: dict[str, Any]
    ) -> None:
        with pytest.raises(LLMResponseError) as excinfo:
            anthropic_adapter.parse_response(payload)
        assert "\n" not in str(excinfo.value), label
        assert excinfo.value.__cause__ is None
        assert excinfo.value.__context__ is None

    def test_r41_a_pydantic_like_object_is_dumped_before_parsing(self) -> None:
        class Dumpable:
            def model_dump(self) -> dict[str, Any]:
                return anthropic_payload()

        assert anthropic_adapter.parse_response(
            anthropic_adapter.response_payload(Dumpable())
        ).stop_reason == "tool_use"

    @pytest.mark.parametrize("raw", [object(), None, 5, "text"])
    def test_r41_an_undumpable_object_is_a_response_error(self, raw: object) -> None:
        with pytest.raises(LLMResponseError):
            anthropic_adapter.response_payload(raw)

    def test_r41_a_model_dump_that_raises_is_a_response_error(self) -> None:
        class Exploding:
            def model_dump(self) -> dict[str, Any]:
                raise RuntimeError("sk-ant-secret-in-the-exception")

        with pytest.raises(LLMResponseError) as excinfo:
            anthropic_adapter.response_payload(Exploding())
        assert "sk-ant" not in str(excinfo.value)


class TestClassificationR41:
    @pytest.mark.parametrize("code", sorted(bedrock_adapter.AUTH_ERROR_CODES))
    def test_r41_every_bedrock_auth_code_is_an_auth_error(self, code: str) -> None:
        assert isinstance(
            bedrock_adapter.classify_failure(exception_name="ClientError", error_code=code),
            LLMAuthError,
        )

    @pytest.mark.parametrize("code", sorted(bedrock_adapter.TRANSPORT_ERROR_CODES))
    def test_r41_every_bedrock_transport_code_is_a_transport_error(self, code: str) -> None:
        assert isinstance(
            bedrock_adapter.classify_failure(exception_name="ClientError", error_code=code),
            LLMTransportError,
        )

    @pytest.mark.parametrize("name", sorted(bedrock_adapter.AUTH_EXCEPTION_NAMES))
    def test_r41_every_bedrock_auth_exception_is_an_auth_error(self, name: str) -> None:
        assert isinstance(bedrock_adapter.classify_failure(exception_name=name), LLMAuthError)

    @pytest.mark.parametrize("name", sorted(bedrock_adapter.TRANSPORT_EXCEPTION_NAMES))
    def test_r41_every_bedrock_transport_exception_is_a_transport_error(self, name: str) -> None:
        assert isinstance(bedrock_adapter.classify_failure(exception_name=name), LLMTransportError)

    @pytest.mark.parametrize("name", sorted(bedrock_adapter.CONFIG_EXCEPTION_NAMES))
    def test_a_k10_a_region_misconfiguration_is_a_non_retryable_auth_error(
        self, name: str
    ) -> None:
        error = bedrock_adapter.classify_failure(exception_name=name)
        assert isinstance(error, LLMAuthError)
        assert error.retryable is False
        assert "AWS_REGION" in str(error)

    @pytest.mark.parametrize(
        ("names", "expected"),
        [
            (bedrock_adapter.AUTH_EXCEPTION_NAMES, LLMAuthError),
            (bedrock_adapter.CONFIG_EXCEPTION_NAMES, LLMAuthError),
            (bedrock_adapter.TRANSPORT_EXCEPTION_NAMES, LLMTransportError),
        ],
        ids=["auth", "config", "transport"],
    )
    def test_r41_bedrock_name_tables_classify_through_the_production_path(
        self, names: frozenset[str], expected: type[LLMError]
    ) -> None:
        """The tables are keyed on real botocore class names, and the path that
        actually runs is `failure_from_exception`, not `classify_failure`.

        Pinned separately because the two can diverge: `failure_shape` used to
        sanitize the class name before classification, which silently demoted
        every table entry that does not end in Error/Exception (botocore's
        `ProfileNotFound`) to the generic retryable default. Direct
        `classify_failure` tests could not see it.
        """
        for name in sorted(names):
            exc = type(name, (Exception,), {})()
            error = bedrock_adapter.failure_from_exception(exc)
            assert isinstance(error, expected), f"{name} classified as {type(error).__name__}"

    @pytest.mark.parametrize(
        ("names", "expected"),
        [
            (anthropic_adapter.AUTH_EXCEPTION_NAMES, LLMAuthError),
            (anthropic_adapter.TRANSPORT_EXCEPTION_NAMES, LLMTransportError),
        ],
        ids=["auth", "transport"],
    )
    def test_r41_anthropic_name_tables_classify_through_the_production_path(
        self, names: frozenset[str], expected: type[LLMError]
    ) -> None:
        for name in sorted(names):
            exc = type(name, (Exception,), {})()
            error = anthropic_adapter.failure_from_exception(exc)
            assert isinstance(error, expected), f"{name} classified as {type(error).__name__}"

    def test_r41_the_bedrock_tables_do_not_overlap(self) -> None:
        """Tables like these rot by accumulating a code in two of them; the
        first match would then silently win."""
        assert not (bedrock_adapter.AUTH_ERROR_CODES & bedrock_adapter.TRANSPORT_ERROR_CODES)
        names = [
            bedrock_adapter.AUTH_EXCEPTION_NAMES,
            bedrock_adapter.TRANSPORT_EXCEPTION_NAMES,
            bedrock_adapter.CONFIG_EXCEPTION_NAMES,
        ]
        for index, first in enumerate(names):
            for second in names[index + 1 :]:
                assert not (first & second)

    def test_r41_the_anthropic_tables_do_not_overlap(self) -> None:
        assert not (
            anthropic_adapter.AUTH_EXCEPTION_NAMES & anthropic_adapter.TRANSPORT_EXCEPTION_NAMES
        )

    @pytest.mark.parametrize("name", sorted(anthropic_adapter.AUTH_EXCEPTION_NAMES))
    def test_r41_every_anthropic_auth_exception_is_an_auth_error(self, name: str) -> None:
        assert isinstance(anthropic_adapter.classify_failure(exception_name=name), LLMAuthError)

    @pytest.mark.parametrize("name", sorted(anthropic_adapter.TRANSPORT_EXCEPTION_NAMES))
    def test_r41_every_anthropic_transport_exception_is_transport(self, name: str) -> None:
        assert isinstance(
            anthropic_adapter.classify_failure(exception_name=name), LLMTransportError
        )

    @pytest.mark.parametrize("module", ADAPTERS, ids=["bedrock", "anthropic"])
    @pytest.mark.parametrize(
        ("status", "expected"),
        [
            (401, LLMAuthError),
            (403, LLMAuthError),
            (429, LLMTransportError),
            (500, LLMTransportError),
            (503, LLMTransportError),
            (400, LLMResponseError),
            (404, LLMResponseError),
            (422, LLMResponseError),
        ],
    )
    def test_r41_status_codes_map_to_the_taxonomy(
        self, module: Any, status: int, expected: type[Exception]
    ) -> None:
        error = module.classify_failure(exception_name="SomeError", status_code=status)
        assert isinstance(error, expected), (status, type(error).__name__)

    @pytest.mark.parametrize("module", ADAPTERS, ids=["bedrock", "anthropic"])
    def test_a_k3_an_unrecognized_failure_is_retryable_transport(self, module: Any) -> None:
        error = module.classify_failure(exception_name="SomethingBrandNew")
        assert isinstance(error, LLMTransportError)
        assert error.retryable is True

    @pytest.mark.parametrize("module", ADAPTERS, ids=["bedrock", "anthropic"])
    def test_r41_only_auth_is_non_retryable(self, module: Any) -> None:
        assert module.classify_failure(exception_name="X", status_code=403).retryable is False
        assert module.classify_failure(exception_name="X", status_code=429).retryable is True

    def test_r41_bedrock_failure_shape_reads_a_client_error(self) -> None:
        exc = BoomError(
            response={
                "Error": {"Code": "ThrottlingException", "Message": "slow down"},
                "ResponseMetadata": {"HTTPStatusCode": 429},
            }
        )
        assert bedrock_adapter.failure_shape(exc) == ("BoomError", "ThrottlingException", 429)

    @pytest.mark.parametrize(
        "response",
        [None, "not a mapping", {"Error": "not a mapping"}, {"ResponseMetadata": {}}, {}],
    )
    def test_r41_bedrock_failure_shape_drops_unexpected_types(self, response: Any) -> None:
        name, code, status = bedrock_adapter.failure_shape(BoomError(response=response))
        assert name == "BoomError"
        assert code is None
        assert status is None

    def test_r41_bedrock_failure_shape_rejects_a_bool_status(self) -> None:
        """`True` is an `int` in Python; an HTTP status it is not."""
        exc = BoomError(response={"ResponseMetadata": {"HTTPStatusCode": True}})
        assert bedrock_adapter.failure_shape(exc)[2] is None

    def test_r41_anthropic_failure_shape_reads_status_code(self) -> None:
        assert anthropic_adapter.failure_shape(BoomError(status_code=429)) == ("BoomError", 429)
        assert anthropic_adapter.failure_shape(BoomError()) == ("BoomError", None)
        assert anthropic_adapter.failure_shape(BoomError(status_code=True))[1] is None


class TestClientShellsR41:
    def test_r41_bedrock_complete_sends_the_built_payload(self) -> None:
        runtime = StubRuntime(result=bedrock_payload())
        client = bedrock_adapter.BedrockClient("model-x", runtime=runtime)
        response = client.complete(a_request())
        assert runtime.calls == [bedrock_adapter.build_request(a_request(), "model-x")]
        assert response.tool_calls[0].name == "interview_turn"

    def test_r41_anthropic_complete_sends_the_built_payload(self) -> None:
        api = StubMessagesApi(result=anthropic_payload())
        client = anthropic_adapter.AnthropicClient("model-y", messages_api=api)
        response = client.complete(a_request())
        assert api.calls == [anthropic_adapter.build_request(a_request(), "model-y")]
        assert response.tool_calls[0].name == "interview_turn"

    def test_r41_a_non_mapping_bedrock_result_is_a_response_error(self) -> None:
        client = bedrock_adapter.BedrockClient("m", runtime=StubRuntime(result=["nope"]))
        with pytest.raises(LLMResponseError):
            client.complete(a_request())

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (BoomError(response={"Error": {"Code": "ThrottlingException"}}), LLMTransportError),
            (BoomError(response={"Error": {"Code": "AccessDeniedException"}}), LLMAuthError),
            (
                BoomError(response={"ResponseMetadata": {"HTTPStatusCode": 400}}),
                LLMResponseError,
            ),
        ],
    )
    def test_r41_a_bedrock_sdk_exception_maps_to_the_taxonomy(
        self, error: BaseException, expected: type[Exception]
    ) -> None:
        client = bedrock_adapter.BedrockClient("m", runtime=StubRuntime(error=error))
        with pytest.raises(expected):
            client.complete(a_request())

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (BoomError(status_code=429), LLMTransportError),
            (BoomError(status_code=401), LLMAuthError),
            (BoomError(status_code=400), LLMResponseError),
        ],
    )
    def test_r41_an_anthropic_sdk_exception_maps_to_the_taxonomy(
        self, error: BaseException, expected: type[Exception]
    ) -> None:
        client = anthropic_adapter.AnthropicClient("m", messages_api=StubMessagesApi(error=error))
        with pytest.raises(expected):
            client.complete(a_request())

    @pytest.mark.parametrize("module", ADAPTERS, ids=["bedrock", "anthropic"])
    def test_r2_complete_raises_only_taxonomy_types(self, module: Any) -> None:
        """R2: whatever the SDK does, `complete` raises one of the three."""
        from draftsmith.llm.client import LLMError

        transports = [
            BoomError("plain"),
            KeyError("weird"),
            ValueError("odd"),
            RuntimeError("unexpected"),
        ]
        for error in transports:
            client = (
                module.BedrockClient("m", runtime=StubRuntime(error=error))
                if module is bedrock_adapter
                else module.AnthropicClient("m", messages_api=StubMessagesApi(error=error))
            )
            with pytest.raises(LLMError):
                client.complete(a_request())


class TestApiKeyPresenceR40:
    @pytest.mark.parametrize(
        ("environ", "expected"),
        [
            ({}, False),
            ({"ANTHROPIC_API_KEY": ""}, False),
            ({"ANTHROPIC_API_KEY": "   "}, False),
            ({"ANTHROPIC_API_KEY": "sk-ant-real"}, True),
        ],
    )
    def test_r40_presence_only_never_the_value(
        self, environ: dict[str, str], expected: bool
    ) -> None:
        assert anthropic_adapter.api_key_present(environ) is expected

    def test_r40_the_key_value_is_never_returned_anywhere(self) -> None:
        code = executable_source(anthropic_adapter)
        # The variable is read only through the presence check.
        assert code.count("API_KEY_ENV") <= 4
        assert "api_key=" not in code
        # `api_key_present` returns a bool, never the value.
        assert inspect.signature(anthropic_adapter.api_key_present).return_annotation in {
            "bool",
            bool,
        }


class TestSharedHelpers:
    def test_adapter_message_shape(self) -> None:
        assert adapter_message("Label", "summary") == "Label: summary"
        assert adapter_message("Label", "summary", status=503) == "Label: summary (HTTP 503)"

    def test_adapter_message_is_flattened_and_capped(self) -> None:
        message = adapter_message("A" * 300, "b\nc")
        assert "\n" not in message
        assert len(message) <= MAX_ADAPTER_MESSAGE_CHARS

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("ClientError", "ClientError"),
            ("ValidationException", "ValidationException"),
            ("APITimeoutError", "APITimeoutError"),
        ],
    )
    def test_safe_class_name_accepts_class_names(self, name: str, expected: str) -> None:
        assert safe_class_name(type(name, (Exception,), {})()) == expected

    #: Real exception class names from botocore, the Anthropic SDK and the
    #: standard library. The guard is a heuristic on shape, so the only honest
    #: way to tune it is against the names it must not eat.
    REAL_SDK_EXCEPTION_NAMES: ClassVar[tuple[str, ...]] = (
        "ClientError", "ValidationException", "ThrottlingException",
        "AccessDeniedException", "NoCredentialsError", "PartialCredentialsError",
        "CredentialRetrievalError", "SSOTokenLoadError", "TokenRetrievalError",
        "UnauthorizedSSOTokenError", "EndpointConnectionError", "ConnectTimeoutError",
        "ReadTimeoutError", "ConnectionClosedError", "HTTPClientError",
        "IncompleteReadError", "SSLError", "ProxyConnectionError",
        "ResponseStreamingError", "EndpointResolutionError", "InvalidRegionError",
        "NoRegionError", "ParamValidationError", "WaiterError", "UnknownServiceError",
        "DataNotFoundError", "S3UploadFailedError", "AuthenticationError",
        "PermissionDeniedError", "RateLimitError", "InternalServerError",
        "APIConnectionError", "APITimeoutError", "APIConnectionTimeoutError",
        "APIResponseValidationError", "APIStatusError", "BadRequestError",
        "NotFoundError", "ConflictError", "UnprocessableEntityError",
        "ModelNotReadyException", "ServiceQuotaExceededException",
        "UnrecognizedClientException", "ExpiredTokenException",
        "InvalidSignatureException", "ModelTimeoutException", "TypeError",
        "ValueError", "RuntimeError", "OSError", "RecursionError",
        "JSONDecodeError", "SSLEOFError", "SSLCertVerificationError",
        "SSLZeroReturnError", "ZeroDivisionError", "UnicodeDecodeError",
        "NotImplementedError", "KeyError", "IndexError",
    )

    def test_safe_class_name_keeps_every_real_sdk_exception_name(self) -> None:
        """Tightening the guard must not start eating legitimate names.

        `SSLEOFError` (a six-character uppercase run) and `HTTPClientError` are
        the ones that bound how strict the run limit can be.
        """
        eaten = [
            name
            for name in self.REAL_SDK_EXCEPTION_NAMES
            if safe_class_name(type(name, (Exception,), {})()) != name
        ]
        assert eaten == [], f"the guard rejected real exception names: {eaten}"

    @pytest.mark.parametrize(
        "name",
        [
            "A" * 60,
            "has space",
            "AKIA-EXAMPLE",
            "sk.ant.key",
            "with/slash",
            "1leading",
            # BUG-9: identifiers that are not exception class names, including
            # the exact shape of an AWS access key id.
            "_Private",
            "A1_b2",
            "AKIAIOSFODNN7EXAMPLE",
            # A class name is CamelCase, so it starts uppercase. Without this
            # the first character class can be widened to [A-Za-z] and every
            # other test still passes, which admits lowercase-initial secret
            # material that happens to end in the suffix.
            "wJalrXUtnFEMIError",
            "sk_ant_api03Error",
            "eyJhbGciOiJIUzIException",
            # Appending the suffix to credential material defeats the suffix
            # test on its own; the run bound is what stops these. The first
            # reached a rendered 502 in an end-to-end probe.
            "AKIAIOSFODNN7EXAMPLEError",
            "ASIAY34FZKBOKMUTVA7QError",
            "IOSFODNN7EXAMPLEException",
            "A1B2C3D4E5Error",
            "AAAAAAAAError",
        ],
    )
    def test_safe_class_name_rejects_anything_else(self, name: str) -> None:
        assert safe_class_name(type(name, (Exception,), {})()) == FALLBACK_LABEL

    def test_sdk_installed_is_true_for_an_importable_module(self) -> None:
        assert sdk_installed("json") is True
        assert sdk_installed("definitely_not_a_real_package_xyz") is False

    def test_sdk_installed_does_not_import_the_module(self) -> None:
        code = (
            "import sys; from draftsmith.adapters import sdk_installed;"
            "sdk_installed('json'); print('json' in sys.modules)"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=True,
        )
        # `json` is imported by the stdlib path anyway; the real assertion is
        # that find_spec is used rather than importlib.import_module.
        source = Path(
            sys.modules["draftsmith.adapters"].__file__ or ""
        ).read_text(encoding="utf-8")
        assert "find_spec" in source
        assert "import_module" not in source
        assert completed.returncode == 0
