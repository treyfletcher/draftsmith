"""R43: provider selection, fail-fast startup, the entry point, and the demo model.

Every resolution test drives an **injected** mapping rather than the process
environment, so the whole matrix runs without `monkeypatch.setenv` and without
any risk of leaking a variable between tests. The default path (real
`os.environ`) gets its own tests, and the entry point is exercised as a real
subprocess — the only honest way to assert an exit code, a single stderr line
and the absence of a traceback.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from draftsmith.adapters import ProviderUnavailableError
from draftsmith.core.models import StageId
from draftsmith.llm.client import LLMRequest, LLMResponse, Message, ToolSpec
from draftsmith.web import __main__ as entry_point
from draftsmith.web.provider import (
    DEFAULT_PROVIDER,
    DEMO_CANDIDATES,
    DEMO_DISCLOSURE,
    DEMO_QUESTIONS,
    MAX_STARTUP_MESSAGE_CHARS,
    MODEL_ENV,
    PROVIDER_ENV,
    PROVIDERS,
    REGION_ENV,
    DemoLLMClient,
    ProviderConfigError,
    build_llm_client,
    create_app_from_env,
    resolve_provider,
)
from draftsmith.web.store import InMemorySessionStore

REPO_ROOT = Path(__file__).resolve().parent.parent


def a_request(tool: str = "interview_turn", **overrides: Any) -> LLMRequest:
    payload: dict[str, Any] = {
        "system": "prompt",
        "messages": [Message(role="user", content="hello")],
        "tools": [ToolSpec(name=tool, description="d", input_schema={"type": "object"})],
        "tool_choice": tool,
    }
    payload.update(overrides)
    return LLMRequest(**payload)


class TestResolveProviderR43:
    def test_r43_the_closed_set_is_exactly_the_three_pinned_values(self) -> None:
        assert PROVIDERS == ("fixture", "bedrock", "anthropic")
        assert DEFAULT_PROVIDER == "fixture"

    @pytest.mark.parametrize(
        ("environ", "expected"),
        [
            ({}, "fixture"),
            ({PROVIDER_ENV: ""}, "fixture"),
            ({PROVIDER_ENV: "   "}, "fixture"),
            ({PROVIDER_ENV: "fixture"}, "fixture"),
            ({PROVIDER_ENV: " fixture "}, "fixture"),
            ({PROVIDER_ENV: "bedrock"}, "bedrock"),
            ({PROVIDER_ENV: "\tbedrock\n"}, "bedrock"),
            ({PROVIDER_ENV: "anthropic"}, "anthropic"),
        ],
    )
    def test_r43_every_accepted_value_resolves(
        self, environ: dict[str, str], expected: str
    ) -> None:
        assert resolve_provider(environ) == expected

    @pytest.mark.parametrize(
        "value",
        [
            "FIXTURE",
            "Bedrock",
            "openai",
            "fixture,bedrock",
            "bedrock;rm -rf /",
            "fixture\nbedrock",
            "../../etc/passwd",
            "sk-ant-api03-secret",
            "0",
        ],
    )
    def test_r43_an_unknown_value_is_refused(self, value: str) -> None:
        with pytest.raises(ProviderConfigError) as excinfo:
            resolve_provider({PROVIDER_ENV: value})
        message = str(excinfo.value)
        assert PROVIDER_ENV in message
        for provider in PROVIDERS:
            assert provider in message, "the message must list the legal values"
        assert value.strip() not in message, "the supplied value must not be echoed"
        assert "\n" not in message
        assert len(message) <= MAX_STARTUP_MESSAGE_CHARS

    def test_r43_resolution_reads_only_the_provider_variable(self) -> None:
        assert resolve_provider({MODEL_ENV: "m", REGION_ENV: "r"}) == "fixture"


class TestBuildLlmClientR43:
    def test_r43_fixture_selects_the_demo_client_and_needs_nothing(self) -> None:
        client = build_llm_client({})
        assert isinstance(client, DemoLLMClient)

    def test_r43_fixture_is_the_default_with_an_empty_environment(self) -> None:
        assert isinstance(build_llm_client({PROVIDER_ENV: "fixture"}), DemoLLMClient)

    @pytest.mark.parametrize("provider", ["bedrock", "anthropic"])
    @pytest.mark.parametrize("model", [None, "", "   "])
    def test_r43_a_real_provider_without_a_model_id_fails_fast(
        self, provider: str, model: str | None
    ) -> None:
        environ = {PROVIDER_ENV: provider}
        if model is not None:
            environ[MODEL_ENV] = model
        with pytest.raises(ProviderConfigError) as excinfo:
            build_llm_client(environ)
        message = str(excinfo.value)
        assert MODEL_ENV in message
        assert provider in message
        assert "\n" not in message

    @pytest.mark.parametrize(
        ("provider", "sdk", "extra"),
        [
            ("bedrock", "boto3", "draftsmith[aws]"),
            ("anthropic", "anthropic", "draftsmith[anthropic]"),
        ],
    )
    def test_r43_a_missing_sdk_fails_fast_naming_the_package_and_extra(
        self, provider: str, sdk: str, extra: str
    ) -> None:
        """Neither SDK is installed here, so this is the real path."""
        with pytest.raises(ProviderConfigError) as excinfo:
            build_llm_client({PROVIDER_ENV: provider, MODEL_ENV: "model-x"})
        message = str(excinfo.value)
        assert sdk in message
        assert extra in message
        assert provider in message
        assert "\n" not in message
        assert len(message) <= MAX_STARTUP_MESSAGE_CHARS

    def test_r43_the_failure_carries_no_chained_provider_exception(self) -> None:
        """A-k1 again, at the startup boundary."""
        with pytest.raises(ProviderConfigError) as excinfo:
            build_llm_client({PROVIDER_ENV: "bedrock", MODEL_ENV: "m"})
        assert excinfo.value.__cause__ is None
        assert excinfo.value.__context__ is None

    def test_r43_a_missing_credential_chain_fails_fast(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With a stub `boto3` installed, the SDK check passes and the *credential*
        check becomes the failure — the case a real deployment hits."""
        import types

        class Session:
            def __init__(self, region_name: str | None = None) -> None:
                self.region_name = region_name

            def get_credentials(self) -> None:
                return None  # an empty chain

            def client(self, name: str) -> object:  # pragma: no cover - unreached
                raise AssertionError("must not be reached without credentials")

        stub = types.ModuleType("boto3")
        stub.session = types.SimpleNamespace(Session=Session)  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "boto3", stub)

        with pytest.raises(ProviderConfigError) as excinfo:
            build_llm_client({PROVIDER_ENV: "bedrock", MODEL_ENV: "m"})
        message = str(excinfo.value)
        assert "credential" in message.lower()
        assert "\n" not in message
        assert len(message) <= MAX_STARTUP_MESSAGE_CHARS

    def test_r43_a_region_misconfiguration_fails_fast_naming_aws_region(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import types

        class NoRegionError(Exception):
            pass

        class Session:
            def __init__(self, region_name: str | None = None) -> None:
                raise NoRegionError("You must specify a region.")

        stub = types.ModuleType("boto3")
        stub.session = types.SimpleNamespace(Session=Session)  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "boto3", stub)

        with pytest.raises(ProviderConfigError) as excinfo:
            build_llm_client({PROVIDER_ENV: "bedrock", MODEL_ENV: "m"})
        assert REGION_ENV in str(excinfo.value)

    def test_r43_aws_region_is_passed_through_to_the_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import types

        seen: dict[str, Any] = {}

        class Session:
            def __init__(self, region_name: str | None = None) -> None:
                seen["region"] = region_name

            def get_credentials(self) -> object:
                return object()

            def client(self, name: str) -> object:
                seen["service"] = name
                return object()

        stub = types.ModuleType("boto3")
        stub.session = types.SimpleNamespace(Session=Session)  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "boto3", stub)

        client = build_llm_client(
            {PROVIDER_ENV: "bedrock", MODEL_ENV: "model-x", REGION_ENV: "eu-west-1"}
        )
        assert seen["region"] == "eu-west-1"
        assert seen["service"] == "bedrock-runtime"
        assert client.model_id == "model-x"  # type: ignore[attr-defined]
        assert client.region == "eu-west-1"  # type: ignore[attr-defined]

    @pytest.mark.parametrize("region", [None, "", "   "])
    def test_r43_a_blank_region_becomes_none_so_the_aws_chain_decides(
        self, region: str | None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import types

        seen: dict[str, Any] = {}

        class Session:
            def __init__(self, region_name: str | None = None) -> None:
                seen["region"] = region_name

            def get_credentials(self) -> object:
                return object()

            def client(self, name: str) -> object:
                return object()

        stub = types.ModuleType("boto3")
        stub.session = types.SimpleNamespace(Session=Session)  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "boto3", stub)

        environ = {PROVIDER_ENV: "bedrock", MODEL_ENV: "m"}
        if region is not None:
            environ[REGION_ENV] = region
        build_llm_client(environ)
        assert seen["region"] is None

    def test_r43_the_anthropic_key_is_checked_for_presence_at_startup(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import types

        stub = types.ModuleType("anthropic")
        stub.Anthropic = lambda: object()  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "anthropic", stub)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        with pytest.raises(ProviderConfigError) as excinfo:
            build_llm_client({PROVIDER_ENV: "anthropic", MODEL_ENV: "m"})
        message = str(excinfo.value)
        assert "ANTHROPIC_API_KEY" in message
        assert "\n" not in message

    def test_r43_a_present_anthropic_key_builds_a_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import types

        stub = types.ModuleType("anthropic")
        stub.Anthropic = lambda: object()  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "anthropic", stub)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-not-real")

        client = build_llm_client({PROVIDER_ENV: "anthropic", MODEL_ENV: "claude-x"})
        assert client.model_id == "claude-x"  # type: ignore[attr-defined]

    def test_r43_the_default_environ_is_the_process_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Every other test injects a mapping; this pins that the default path
        really reads `os.environ`."""
        monkeypatch.setenv(PROVIDER_ENV, "bedrock")
        monkeypatch.setenv(MODEL_ENV, "m")
        with pytest.raises(ProviderConfigError) as excinfo:
            build_llm_client()
        assert "boto3" in str(excinfo.value)
        monkeypatch.delenv(PROVIDER_ENV)
        assert isinstance(build_llm_client(), DemoLLMClient)

    def test_r43_selecting_fixture_never_touches_an_adapter(self) -> None:
        """The adapter import is inside the branch, so `fixture` cannot pull in
        an optional SDK even indirectly."""
        code = (
            "import sys;"
            "from draftsmith.web.provider import build_llm_client;"
            "build_llm_client({});"
            "print(sorted(m for m in sys.modules "
            "if m.startswith('draftsmith.adapters.') "
            "or m.split('.')[0] in ('boto3','botocore','anthropic')))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=True,
        )
        assert completed.stdout.strip() == "[]", completed.stdout


class TestEntryPointR43:
    """`python -m draftsmith.web` as a real subprocess."""

    @staticmethod
    def run_entry_point(environ: dict[str, str]) -> subprocess.CompletedProcess[str]:
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("AWS_", "DRAFTSMITH_", "ANTHROPIC_"))
        }
        env.update(environ)
        return subprocess.run(
            [sys.executable, "-m", "draftsmith.web"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            env=env,
            timeout=120,
        )

    def test_r43_the_exit_code_constant_is_two(self) -> None:
        assert entry_point.CONFIG_EXIT_CODE == 2

    @pytest.mark.parametrize("provider", ["bedrock", "anthropic"])
    def test_r43_a_missing_sdk_exits_2_with_one_sanitized_stderr_line(
        self, provider: str
    ) -> None:
        result = self.run_entry_point({PROVIDER_ENV: provider, MODEL_ENV: "model-x"})
        assert result.returncode == 2, result.stderr
        assert result.stdout == ""
        lines = [line for line in result.stderr.splitlines() if line.strip()]
        assert len(lines) == 1, lines
        assert "Traceback" not in result.stderr
        assert 'File "' not in result.stderr
        assert lines[0].startswith("draftsmith: ")
        assert provider in lines[0]

    def test_r43_a_missing_model_id_exits_2(self) -> None:
        result = self.run_entry_point({PROVIDER_ENV: "bedrock"})
        assert result.returncode == 2
        assert MODEL_ENV in result.stderr
        assert "Traceback" not in result.stderr

    def test_r43_an_unknown_provider_exits_2_without_echoing_the_value(self) -> None:
        result = self.run_entry_point({PROVIDER_ENV: "openai-please"})
        assert result.returncode == 2
        assert "openai-please" not in result.stderr
        assert PROVIDER_ENV in result.stderr
        assert "Traceback" not in result.stderr

    def test_r43_a_startup_failure_never_echoes_a_credential_in_the_environment(
        self,
    ) -> None:
        secret = "AKIAIOSFODNN7EXAMPLE-should-not-appear"
        result = self.run_entry_point(
            {
                PROVIDER_ENV: "bedrock",
                MODEL_ENV: "m",
                "AWS_ACCESS_KEY_ID": secret,
                "AWS_SECRET_ACCESS_KEY": secret,
                "ANTHROPIC_API_KEY": secret,
            }
        )
        assert result.returncode == 2
        assert secret not in result.stderr
        assert secret not in result.stdout

    def test_r43_a_startup_failure_binds_no_socket(self) -> None:
        """`main` returns the exit code *before* `serve` is reached, so nothing
        is ever listening. Checked structurally: the failure path returns
        before the call."""
        import ast
        import inspect

        source = inspect.getsource(entry_point.main)
        tree = ast.parse(source.lstrip())
        handler = next(
            node for node in ast.walk(tree) if isinstance(node, ast.ExceptHandler)
        )
        assert any(isinstance(node, ast.Return) for node in ast.walk(handler))
        # `serve` is not called inside the handler.
        assert "serve" not in ast.unparse(handler)

    def test_r43_the_entry_point_takes_no_flags(self) -> None:
        """A-k12: host/port go through the documented uvicorn factory, not a
        second configuration surface."""
        source = Path(entry_point.__file__).read_text(encoding="utf-8")
        for token in ("argparse", "sys.argv", "click", "optparse"):
            assert token not in source, token


class TestDemoClientAK6:
    """A-k6: `fixture` selects a canned local model so the quickstart runs."""

    def test_a_k6_the_demo_client_needs_no_credentials_and_no_network(self) -> None:
        client = DemoLLMClient()
        response = client.complete(a_request())
        assert isinstance(response, LLMResponse)
        assert response.tool_calls[0].name == "interview_turn"

    def test_a_k6_it_is_deterministic(self) -> None:
        client = DemoLLMClient()
        request = a_request()
        first = client.complete(request)
        second = client.complete(request)
        assert first.model_dump_json() == second.model_dump_json()

    def test_a_k6_two_instances_answer_identically(self) -> None:
        request = a_request()
        assert (
            DemoLLMClient().complete(request).model_dump_json()
            == DemoLLMClient().complete(request).model_dump_json()
        )

    def test_a_k6_it_is_stateless_across_interleaved_sessions(self) -> None:
        """Two sessions advanced alternately must each get their own turn
        sequence — the turn number comes from the replayed transcript, not from
        client state."""
        client = DemoLLMClient()
        transcript_a: list[Message] = []
        transcript_b: list[Message] = []
        questions_a: list[str] = []
        questions_b: list[str] = []
        for turn in range(3):
            for transcript, questions in (
                (transcript_a, questions_a),
                (transcript_b, questions_b),
            ):
                response = client.complete(a_request(messages=list(transcript)))
                payload = response.tool_calls[0].input
                question = payload.get("question")
                if question:
                    questions.append(question)
                    transcript.append(Message(role="assistant", content=question))
                transcript.append(Message(role="user", content=f"answer {turn}"))
        assert questions_a == questions_b
        assert questions_a == list(DEMO_QUESTIONS)

    def test_a_k6_the_first_turn_discloses_that_it_is_a_demo(self) -> None:
        payload = DemoLLMClient().complete(a_request()).tool_calls[0].input
        assert DEMO_DISCLOSURE in payload["notes"]
        assert "demo" in payload["question"].lower()

    def test_a_k6_the_selection_echoes_the_chosen_candidate(self) -> None:
        """R13 requires the echo to match; the demo reads it out of the prompt
        exactly as a real model would."""
        chosen = str(DEMO_CANDIDATES["options"][1]["id"])
        request = a_request(
            tool="selection",
            system=f"Some preamble.\nThe user chose: {chosen}\nMore preamble.",
        )
        payload = DemoLLMClient().complete(request).tool_calls[0].input
        assert payload["candidate_id"] == chosen

    def test_a_k6_a_missing_choice_line_falls_back_to_the_first_candidate(self) -> None:
        """A-k7: a prompt-template change degrades to a validation failure that
        takes the R4 repair path, never a crash."""
        payload = (
            DemoLLMClient()
            .complete(a_request(tool="selection", system="no choice line here"))
            .tool_calls[0]
            .input
        )
        assert payload["candidate_id"] == str(DEMO_CANDIDATES["options"][0]["id"])

    def test_a_k6_it_offers_the_documented_number_of_candidates(self) -> None:
        payload = DemoLLMClient().complete(a_request(tool="candidate_set")).tool_calls[0].input
        assert 2 <= len(payload["options"]) <= 3, "R12 bounds the candidate set"

    def test_a_k6_it_reads_no_environment_variable(self) -> None:
        """Its docstring says so; this checks the code, which is what matters."""
        from draftsmith.web import provider

        from .test_r40_r41_adapters import executable_source

        code = executable_source(provider)
        demo = code.split("class DemoLLMClient")[1].split("\ndef resolve_provider")[0]
        assert "environ" not in demo
        assert "getenv" not in demo

    def test_a_k6_an_unknown_tool_is_a_response_error_not_a_crash(self) -> None:
        from draftsmith.llm.client import LLMResponseError

        with pytest.raises(LLMResponseError):
            DemoLLMClient().complete(a_request(tool="not_a_stage"))


class TestQuickstartEndToEndT14:
    """The README's no-key quickstart, driven through the real app."""

    def test_t14_the_demo_session_runs_from_create_to_downloads(self) -> None:
        app = create_app_from_env({}, InMemorySessionStore())
        with TestClient(app) as http:
            created = http.post("/api/sessions")
            assert created.status_code == 201, created.text
            view = created.json()
            session_id = view["session_id"]
            assert view["stage"] == StageId.INTERVIEW.value

            for answer in ("anything at all", "some traffic", "us-east-1 please"):
                response = http.post(
                    f"/api/sessions/{session_id}/messages", json={"message": answer}
                )
                assert response.status_code == 200, response.text
                view = response.json()
                if view["stage"] != StageId.INTERVIEW.value:
                    break
            assert view["stage"] == StageId.SELECTION.value
            assert len(view["candidates"]) == len(DEMO_CANDIDATES["options"])

            chosen = view["candidates"][1]["id"]
            selected = http.post(
                f"/api/sessions/{session_id}/select", json={"candidate_id": chosen}
            )
            assert selected.status_code == 200, selected.text
            view = selected.json()
            assert view["stage"] == StageId.COMPLETE.value
            assert view["selection"]["candidate_id"] == chosen

            assert http.post(f"/api/sessions/{session_id}/deliverables").status_code == 200
            for name in ("architecture.md", "cost-estimate.md", "terraform.zip"):
                download = http.get(f"/api/sessions/{session_id}/deliverables/{name}")
                assert download.status_code == 200, name
                assert download.content

    def test_t14_the_demo_disclosure_reaches_the_architecture_document(self) -> None:
        """A demo artifact must never be mistakable for a real one."""
        app = create_app_from_env({}, InMemorySessionStore())
        with TestClient(app) as http:
            session_id = http.post("/api/sessions").json()["session_id"]
            for _ in range(4):
                view = http.post(
                    f"/api/sessions/{session_id}/messages", json={"message": "x"}
                ).json()
                if view["stage"] != StageId.INTERVIEW.value:
                    break
            http.post(
                f"/api/sessions/{session_id}/select",
                json={"candidate_id": view["candidates"][0]["id"]},
            )
            http.post(f"/api/sessions/{session_id}/deliverables")
            architecture = http.get(
                f"/api/sessions/{session_id}/deliverables/architecture.md"
            ).text
        assert DEMO_DISCLOSURE in architecture

    def test_r46_two_app_instances_produce_byte_identical_artifacts(self) -> None:
        """R46 through the environment-built factory."""
        artifacts: list[dict[str, bytes]] = []
        for _ in range(2):
            app = create_app_from_env({}, InMemorySessionStore())
            with TestClient(app) as http:
                session_id = http.post("/api/sessions").json()["session_id"]
                for _turn in range(4):
                    view = http.post(
                        f"/api/sessions/{session_id}/messages", json={"message": "x"}
                    ).json()
                    if view["stage"] != StageId.INTERVIEW.value:
                        break
                http.post(
                    f"/api/sessions/{session_id}/select",
                    json={"candidate_id": view["candidates"][0]["id"]},
                )
                http.post(f"/api/sessions/{session_id}/deliverables")
                artifacts.append(
                    {
                        name: http.get(
                            f"/api/sessions/{session_id}/deliverables/{name}"
                        ).content
                        for name in ("architecture.md", "cost-estimate.md", "terraform.zip")
                    }
                )
        assert artifacts[0] == artifacts[1]

    def test_r39_the_security_headers_survive_the_environment_built_app(self) -> None:
        from draftsmith.web.app import CONTENT_SECURITY_POLICY

        app = create_app_from_env({}, InMemorySessionStore())
        with TestClient(app) as http:
            for path in ("/", "/static/app.js"):
                response = http.get(path)
                assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
                assert response.headers["x-content-type-options"] == "nosniff"

    def test_r32_create_app_from_env_accepts_an_injected_store(self) -> None:
        store = InMemorySessionStore(max_sessions=7)
        app = create_app_from_env({}, store)
        assert app.state.context.store is store

    def test_r32_create_app_from_env_defaults_to_a_fresh_store(self) -> None:
        one = create_app_from_env({})
        two = create_app_from_env({})
        assert one.state.context.store is not two.state.context.store


class TestProviderUnavailableIsNotAnLLMError:
    def test_r43_a_missing_sdk_is_a_startup_error_not_a_stage_error(self) -> None:
        """R2 keeps `complete` raising only the taxonomy; a missing SDK is a
        construction-time failure and must not masquerade as one."""
        from draftsmith.llm.client import LLMError

        assert not issubclass(ProviderUnavailableError, LLMError)
        assert not issubclass(ProviderConfigError, LLMError)
