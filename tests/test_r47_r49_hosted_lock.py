"""R47-R49 (AC16): hosted mode is a factory, and it cannot select a real provider.

Two of the four layers of the provider lock are application code and are
tested here: the hosted factory constructs the demo client itself and has no
way to be handed another (R48), and ``hosted_settings`` refuses an environment
that names a provider, a model or an API key (R49).

Most assertions in this file are about absence — no value in a message, no
adapter import, no client chosen from the environment. Each has a control in
the same class showing that the check does see the thing when it is there.
The first version of AC16 lacked one and passed by accident: it asked that the
message contain no ``m``, and the fixed text simply had no lowercase ``m``.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import itertools
import os
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import MappingProxyType

import pytest

from draftsmith.web import hosted
from draftsmith.web.hosted import (
    HostedConfigError,
    HostedSettings,
    create_hosted_app,
    hosted_settings,
)
from draftsmith.web.provider import (
    DemoLLMClient,
    ProviderConfigError,
    create_app_from_env,
)
from draftsmith.web.store import InMemorySessionStore

from .dynamo_double import InMemoryDynamoClient
from .hosted_helpers import PACKAGE, hosted_app

HOSTED_SOURCE = PACKAGE / "web" / "hosted.py"

PROVIDER = "DRAFTSMITH_PROVIDER"
MODEL = "DRAFTSMITH_MODEL"
API_KEY = "ANTHROPIC_API_KEY"
TABLE = "DRAFTSMITH_SESSIONS_TABLE"
ALL_FOUR = (PROVIDER, MODEL, API_KEY, TABLE)

GOOD_TABLE = "draftsmith-demo-sessions"

#: One violating value per variable, each a sentinel that cannot occur in
#: fixed text: no eight-character piece of any of them is a word.
SENTINELS = {
    PROVIDER: "zq-7f3a-pvdr-kx",
    MODEL: "wj-91be-mdl-ty",
    API_KEY: "vq-c04d-apk-ng",
    TABLE: "hx 5e2f tbl! ou",
}


def refused(environ: Mapping[str, str]) -> str:
    with pytest.raises(HostedConfigError) as caught:
        hosted_settings(environ)
    assert str(caught.value) == caught.value.message
    return caught.value.message


def leaked(message: str, values: Mapping[str, str]) -> list[str]:
    """The supplied values that appear in ``message``, whole or as any
    eight-character piece — a truncated or partly masked value is still a
    leak."""
    found = []
    for name, value in values.items():
        pieces = {value[i : i + 8] for i in range(max(1, len(value) - 7))} if value else set()
        if any(piece and piece in message for piece in pieces):
            found.append(name)
    return found


class TestHostedSettingsNeverEchoesAValueAC16:
    def test_ac16_all_four_violations_are_named_and_no_sentinel_appears(self) -> None:
        message = refused(SENTINELS)
        for name in ALL_FOUR:
            assert name in message, (name, message)
        assert leaked(message, SENTINELS) == []
        for sentinel in SENTINELS.values():
            assert sentinel not in message
        for fragment in ("7f3a", "91be", "c04d", "5e2f", "pvdr", "mdl", "apk", "tbl"):
            assert fragment not in message, fragment

    def test_ac16_the_leak_detector_can_see_a_leak(self) -> None:
        """The control. The same detector, given messages that do interpolate
        a value — whole, truncated, and in the middle of fixed text — reports
        each one."""
        for name, sentinel in SENTINELS.items():
            assert leaked(f"hosted settings refused: {name}={sentinel}", SENTINELS) == [name]
            assert leaked(f"refused ({sentinel[:10]}...)", SENTINELS) == [name]
        assert leaked("hosted settings refused: nothing supplied is repeated", SENTINELS) == []

    def test_ac16_the_message_does_not_depend_on_the_values_at_all(self) -> None:
        """Stronger than "contains none of these four strings": two
        environments that break the same rules with different values get the
        same message, character for character."""
        other = {
            PROVIDER: "bedrock",
            MODEL: "anthropic.claude-3-5-sonnet-20241022-v2:0",
            API_KEY: "sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            TABLE: "table name with spaces",
        }
        assert refused(SENTINELS) == refused(other)

    @pytest.mark.parametrize(
        "hostile",
        [
            "line one\nline two",
            "carriage\rreturn",
            "tab\tseparated",
            "nul\x00byte",
            "escape\x1b[31mred",
            "\u202eright-to-left",
            "x" * 5000,
            "AKIAIOSFODNN7EXAMPLE/wJalrXUtnFEMI+K7MDENG",
            "$(rm -rf /)",
            "%s %d {0} {name}",
        ],
        ids=["newline", "cr", "tab", "nul", "ansi", "rtl", "long", "key-id", "shell", "format"],
    )
    def test_ac16_a_hostile_value_in_any_variable_never_surfaces(self, hostile: str) -> None:
        baseline = refused(SENTINELS)
        for name in ALL_FOUR:
            message = refused({**SENTINELS, name: hostile})
            assert message == baseline, name
        message = refused(dict.fromkeys(ALL_FOUR, hostile))
        assert message == baseline
        assert "\n" not in message and "\r" not in message
        assert message.isprintable()
        assert len(message) <= 400

    @pytest.mark.parametrize(
        "violated",
        [
            subset
            for size in range(1, 5)
            for subset in itertools.combinations(ALL_FOUR, size)
        ],
        ids=lambda subset: "+".join(name.split("_")[-1].lower() for name in subset),
    )
    def test_r49_every_violation_present_is_reported_and_no_other(
        self, violated: tuple[str, ...]
    ) -> None:
        """All fifteen combinations: the message names exactly the variables
        that are wrong (amended R49: "every violation present is reported in
        the one message, by variable name")."""
        environ = {TABLE: GOOD_TABLE}
        for name in violated:
            environ[name] = SENTINELS[name]
        message = refused(environ)
        assert {name for name in ALL_FOUR if name in message} == set(violated)
        assert leaked(message, SENTINELS) == []

    def test_r49_the_error_is_one_sanitized_line(self) -> None:
        error = HostedConfigError("first line\nsecond line\ttabbed" + "x" * 1000)
        assert "\n" not in error.message and "\t" not in error.message
        assert len(error.message) <= 400
        assert str(error) == error.message
        assert error.args == (error.message,)


class TestProviderVariableR49:
    @pytest.mark.parametrize(
        "value",
        [
            "bedrock",
            "anthropic",
            "openai",
            "Fixture",
            "FIXTURE",
            "fixtures",
            "fixture bedrock",
            " bedrock ",
            "demo",
            "0",
            "fixture\x00",
        ],
    )
    def test_ac16_a_provider_other_than_fixture_is_refused(self, value: str) -> None:
        message = refused({PROVIDER: value, TABLE: GOOD_TABLE})
        assert PROVIDER in message
        assert MODEL not in message and API_KEY not in message and TABLE not in message

    @pytest.mark.parametrize("value", ["", "fixture", "  ", " fixture ", "fixture\n", "\tfixture"])
    def test_ac16_an_empty_provider_and_fixture_are_accepted(self, value: str) -> None:
        """Stripped before comparing; case-sensitive after."""
        assert hosted_settings({PROVIDER: value, TABLE: GOOD_TABLE}) == HostedSettings(GOOD_TABLE)

    def test_r49_an_absent_provider_is_accepted(self) -> None:
        assert hosted_settings({TABLE: GOOD_TABLE}).table_name == GOOD_TABLE


class TestModelAndKeyVariablesR49:
    @pytest.mark.parametrize("name", [MODEL, API_KEY])
    @pytest.mark.parametrize(
        "value", ["m", " ", "\t", "\n", "0", "false", "anthropic.claude-3-haiku", "sk-ant-x"]
    )
    def test_ac16_a_set_model_or_key_is_refused_whitespace_included(
        self, name: str, value: str
    ) -> None:
        """"Non-empty" is literal: a whitespace-only value counts as set."""
        message = refused({name: value, TABLE: GOOD_TABLE})
        assert {candidate for candidate in ALL_FOUR if candidate in message} == {name}

    @pytest.mark.parametrize("name", [MODEL, API_KEY])
    def test_ac16_an_empty_model_or_key_is_accepted(self, name: str) -> None:
        assert hosted_settings({name: "", TABLE: GOOD_TABLE}) == HostedSettings(GOOD_TABLE)

    def test_r49_a_fixture_provider_does_not_excuse_a_model_or_a_key(self) -> None:
        message = refused({PROVIDER: "fixture", MODEL: "m", API_KEY: "k", TABLE: GOOD_TABLE})
        assert MODEL in message and API_KEY in message and PROVIDER not in message


class TestTableVariableR49:
    @pytest.mark.parametrize(
        "value",
        [
            "",
            "a",
            "ab",
            "a" * 256,
            "a" * 4000,
            "has space",
            "semi;colon",
            "tab\tname",
            "trailing-newline\n",
            "\nleading-newline",
            "mid\nnewline",
            "trailing-cr\r",
            "na\u00efve-table",
            "arn:aws:dynamodb:us-east-1:123456789012:table/sessions",
            "sessions/extra",
            "sessions$",
            "ses*ions",
            "\u0661\u0662\u0663",
            "abc\x00",
            "   ",
        ],
    )
    def test_ac16_a_malformed_table_name_is_refused(self, value: str) -> None:
        message = refused({TABLE: value})
        assert {candidate for candidate in ALL_FOUR if candidate in message} == {TABLE}
        if len(value) >= 8:
            assert value not in message

    def test_ac16_an_absent_table_name_is_refused(self) -> None:
        message = refused({})
        assert {candidate for candidate in ALL_FOUR if candidate in message} == {TABLE}

    def test_r49_a_name_ending_in_a_newline_is_what_a_dollar_anchor_would_accept(self) -> None:
        """The premise of the full-match rule, shown rather than asserted: the
        obvious pattern does let this value through."""
        import re

        value = "sessions\n"
        assert re.match(r"^[A-Za-z0-9_.-]{3,255}$", value) is not None
        refused({TABLE: value})

    @pytest.mark.parametrize(
        "value",
        ["abc", "a" * 255, "draftsmith-demo-sessions", "A.b_c-9", "...", "---", "___", "123"],
    )
    def test_ac16_a_name_that_fits_is_returned_unchanged(self, value: str) -> None:
        settings = hosted_settings({TABLE: value})
        assert settings == HostedSettings(table_name=value, session_ttl_seconds=3600)
        assert settings.table_name is value or settings.table_name == value


class TestHostedSettingsShapeR49:
    def test_r49_settings_are_frozen_with_the_pinned_fields_and_default(self) -> None:
        fields = {field.name: field.default for field in dataclasses.fields(HostedSettings)}
        assert fields == {"table_name": dataclasses.MISSING, "session_ttl_seconds": 3600}
        settings = HostedSettings("abc")
        with pytest.raises(dataclasses.FrozenInstanceError):
            settings.table_name = "other"  # type: ignore[misc]
        with pytest.raises(dataclasses.FrozenInstanceError):
            settings.session_ttl_seconds = 1  # type: ignore[misc]

    def test_r49_it_reads_exactly_the_four_keys(self) -> None:
        class Recording(Mapping[str, str]):
            def __init__(self, data: dict[str, str]) -> None:
                self.data = data
                self.read: set[str] = set()
                self.enumerated = False

            def __getitem__(self, key: str) -> str:
                self.read.add(key)
                return self.data[key]

            def __iter__(self) -> Iterator[str]:
                self.enumerated = True
                return iter(self.data)

            def __len__(self) -> int:
                self.enumerated = True
                return len(self.data)

            def __contains__(self, key: object) -> bool:
                self.read.add(str(key))
                return key in self.data

        environ = Recording(
            {
                TABLE: GOOD_TABLE,
                "AWS_REGION": "us-east-1",
                "AWS_SECRET_ACCESS_KEY": "zq-7f3a-secret",
                "DRAFTSMITH_SESSION_TTL": "5",
                "PATH": "/usr/bin",
            }
        )
        assert hosted_settings(environ) == HostedSettings(GOOD_TABLE)
        assert environ.read == set(ALL_FOUR)
        assert environ.enumerated is False

    def test_r49_no_other_variable_changes_the_result(self) -> None:
        noisy = {
            TABLE: GOOD_TABLE,
            "DRAFTSMITH_SESSION_TTL": "5",
            "DRAFTSMITH_SESSION_TTL_SECONDS": "5",
            "SESSION_TTL_SECONDS": "5",
            "DRAFTSMITH_HOSTED": "0",
            "AWS_ACCESS_KEY_ID": "AKIAIOSFODNN7EXAMPLE",
            "OPENAI_API_KEY": "sk-zq-7f3a",
        }
        assert hosted_settings(noisy) == hosted_settings({TABLE: GOOD_TABLE})

    def test_r49_it_is_a_function_of_the_mapping_not_of_the_process(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With the process environment naming a real provider, a clean
        mapping is still accepted — and with a clean process environment, a
        mapping naming one is still refused."""
        monkeypatch.setenv(PROVIDER, "bedrock")
        monkeypatch.setenv(MODEL, "zq-7f3a-model")
        monkeypatch.setenv(API_KEY, "zq-7f3a-apikey")
        monkeypatch.delenv(TABLE, raising=False)
        assert hosted_settings({TABLE: GOOD_TABLE}) == HostedSettings(GOOD_TABLE)
        for name in ALL_FOUR:
            monkeypatch.delenv(name, raising=False)
        refused({PROVIDER: "bedrock", TABLE: GOOD_TABLE})
        # Control: the process environment set above was live — given to
        # hosted_settings as the mapping, it is refused.
        monkeypatch.setenv(PROVIDER, "bedrock")
        monkeypatch.setenv(TABLE, GOOD_TABLE)
        assert PROVIDER in refused(os.environ)

    def test_r49_the_mapping_is_not_modified_and_may_be_read_only(self) -> None:
        data = {PROVIDER: "fixture", TABLE: GOOD_TABLE}
        frozen = MappingProxyType(dict(data))
        assert hosted_settings(frozen) == HostedSettings(GOOD_TABLE)
        assert dict(frozen) == data

    def test_r49_the_error_is_not_a_provider_config_error(self) -> None:
        """Two startup failures, two types: catching one must not swallow the other."""
        assert not issubclass(HostedConfigError, ProviderConfigError)
        assert not issubclass(ProviderConfigError, HostedConfigError)


class TestFactorySignatureR47:
    def test_r47_the_signature_is_exactly_the_pinned_one(self) -> None:
        parameters = inspect.signature(create_hosted_app).parameters
        assert list(parameters) == ["store", "pricing_source", "static_dir"]
        assert parameters["store"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        assert parameters["store"].default is inspect.Parameter.empty
        for name in ("pricing_source", "static_dir"):
            assert parameters[name].kind is inspect.Parameter.KEYWORD_ONLY
            assert parameters[name].default is None

    @pytest.mark.parametrize(
        "argument", ["llm_client", "stage_provider", "client", "provider", "model", "environ"]
    )
    def test_ac16_there_is_no_parameter_a_client_could_arrive_through(
        self, argument: str
    ) -> None:
        with pytest.raises(TypeError):
            create_hosted_app(InMemorySessionStore(), **{argument: object()})

    def test_ac16_a_second_positional_argument_is_refused(self) -> None:
        with pytest.raises(TypeError):
            create_hosted_app(InMemorySessionStore(), DemoLLMClient())  # type: ignore[misc]

    def test_r47_it_accepts_any_session_store(self) -> None:
        in_memory = create_hosted_app(InMemorySessionStore())
        over_dynamo = hosted_app(InMemoryDynamoClient())
        assert in_memory.state.context.versioned is None
        assert over_dynamo.state.context.versioned is not None
        for app in (in_memory, over_dynamo):
            assert type(app.state.context.engine._client) is DemoLLMClient


#: Process environments that select, or try to select, a real provider.
REAL_PROVIDER_ENVIRONMENTS = {
    "bedrock": {PROVIDER: "bedrock", MODEL: "anthropic.claude-3-5-sonnet-20241022-v2:0"},
    "anthropic": {PROVIDER: "anthropic", MODEL: "claude-sonnet-4-5", API_KEY: "sk-ant-zq-7f3a"},
    "bedrock-with-region": {PROVIDER: "bedrock", MODEL: "m", "AWS_REGION": "us-east-1"},
}


class TestProviderLockCodePathR48:
    @pytest.mark.parametrize("name", sorted(REAL_PROVIDER_ENVIRONMENTS))
    def test_ac16_the_engine_client_is_the_demo_client_whatever_the_environment(
        self, name: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for variable, value in REAL_PROVIDER_ENVIRONMENTS[name].items():
            monkeypatch.setenv(variable, value)
        for app in (create_hosted_app(InMemorySessionStore()), hosted_app(InMemoryDynamoClient())):
            assert type(app.state.context.engine._client) is DemoLLMClient

    @pytest.mark.parametrize("name", sorted(REAL_PROVIDER_ENVIRONMENTS))
    def test_ac16_control_the_same_variables_are_live_on_the_other_path(
        self, name: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The control AC16 names. Given to ``create_app_from_env`` — through
        the process environment, as a deployment would — those variables do
        *not* yield a demo-client app: it either refuses to start or builds
        the adapter. So the test above is not passing because the variables
        are inert."""
        for variable, value in REAL_PROVIDER_ENVIRONMENTS[name].items():
            monkeypatch.setenv(variable, value)
        try:
            app = create_app_from_env()
        except ProviderConfigError:
            return
        assert type(app.state.context.engine._client) is not DemoLLMClient

    def test_ac16_control_without_those_variables_the_other_path_is_the_demo_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The other arm of the control: it is the variables that made the
        difference, not ``create_app_from_env`` never building a demo app."""
        for variable in (PROVIDER, MODEL, API_KEY):
            monkeypatch.delenv(variable, raising=False)
        app = create_app_from_env()
        assert type(app.state.context.engine._client) is DemoLLMClient

    def test_r48_each_hosted_app_gets_its_own_demo_client(self) -> None:
        first = create_hosted_app(InMemorySessionStore())
        second = create_hosted_app(InMemorySessionStore())
        assert first.state.context.engine._client is not second.state.context.engine._client

    def test_r48_a_subclass_would_not_pass_as_the_demo_client(self) -> None:
        """Why the assertions above use ``type(...) is``: "exactly
        ``DemoLLMClient``" excludes a subclass, and ``isinstance`` would not."""

        class Impostor(DemoLLMClient):
            pass

        assert isinstance(Impostor(), DemoLLMClient)
        assert type(Impostor()) is not DemoLLMClient


# --- R48 on the syntax tree --------------------------------------------------------

FORBIDDEN_REFERENCES = {"build_llm_client", "create_app_from_env", "resolve_provider"}


def imported_modules(tree: ast.AST) -> set[str]:
    """Every module an import statement names, wherever it sits in the file."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            found.add(module)
            found.update(f"{module}.{alias.name}" for alias in node.names)
    return found


def adapter_imports(tree: ast.AST) -> set[str]:
    return {
        name
        for name in imported_modules(tree)
        if name == "draftsmith.adapters" or name.startswith("draftsmith.adapters.")
    }


def referenced_names(tree: ast.AST) -> set[str]:
    """Identifiers used anywhere: bare names, attribute names, imported names."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.alias):
            found.add(node.name.split(".")[-1])
            if node.asname:
                found.add(node.asname)
    return found


def string_constants(tree: ast.AST) -> list[str]:
    """String literals that are not docstrings."""
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    ]


class TestHostedModuleOnTheSyntaxTreeR48:
    @pytest.fixture(scope="class")
    def tree(self) -> ast.Module:
        return ast.parse(HOSTED_SOURCE.read_text(encoding="utf-8"))

    def test_ac16_it_imports_no_adapter(self, tree: ast.Module) -> None:
        assert adapter_imports(tree) == set()

    def test_ac16_it_references_no_provider_selection(self, tree: ast.Module) -> None:
        assert referenced_names(tree) & FORBIDDEN_REFERENCES == set()

    def test_ac16_the_factory_constructs_the_demo_client_itself(self, tree: ast.Module) -> None:
        """Every ``DemoLLMClient(...)`` call in the module is inside
        ``create_hosted_app``, takes no argument, and there is exactly one."""
        calls = []
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef):
                continue
            for node in ast.walk(function):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "DemoLLMClient"
                ):
                    calls.append((function.name, len(node.args), len(node.keywords)))
        assert calls == [("create_hosted_app", 0, 0)]

    def test_r49_it_never_touches_the_process_environment(self, tree: ast.Module) -> None:
        assert "os" not in {name.split(".")[0] for name in imported_modules(tree)}
        assert referenced_names(tree) & {"environ", "getenv", "putenv"} == {"environ"}, (
            "`environ` is the parameter of hosted_settings and nothing else"
        )
        attributes = {
            node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
        }
        assert "environ" not in attributes

    def test_r49_the_provider_variables_are_named_through_the_constants(
        self, tree: ast.Module
    ) -> None:
        literals = string_constants(tree)
        assert not any(PROVIDER in literal or MODEL in literal for literal in literals)
        assert hosted.PROVIDER_ENV == PROVIDER
        assert hosted.MODEL_ENV == MODEL
        assert hosted.API_KEY_ENV == API_KEY
        assert hosted.TABLE_ENV == TABLE

    @pytest.mark.parametrize(
        ("sample", "imports_adapter", "references"),
        [
            ("from draftsmith.adapters.bedrock import create_client\n", True, False),
            ("import draftsmith.adapters\n", True, False),
            ("from draftsmith import adapters\n", True, False),
            ("def f():\n    from draftsmith.adapters import anthropic\n", True, False),
            ("from draftsmith.web.provider import build_llm_client\n", False, True),
            ("from draftsmith.web import provider\nx = provider.resolve_provider\n", False, True),
            ("import draftsmith.web.provider as p\napp = p.create_app_from_env()\n", False, True),
            ("from draftsmith.web.provider import create_app_from_env as make\n", False, True),
            ('"""Never calls build_llm_client or draftsmith.adapters."""\nX = 1\n', False, False),
            ("from draftsmith.web.provider import DemoLLMClient\n", False, False),
        ],
    )
    def test_ac16_the_two_scans_can_see_what_they_forbid(
        self, sample: str, imports_adapter: bool, references: bool
    ) -> None:
        """The control for the two absence checks above: the same functions,
        given source that does import an adapter or reach for provider
        selection — at module scope, inside a function, under an alias —
        find it; and they do not mistake a docstring for code."""
        tree = ast.parse(sample)
        assert bool(adapter_imports(tree)) is imports_adapter
        assert bool(referenced_names(tree) & FORBIDDEN_REFERENCES) is references

    def test_ac16_the_hosted_module_file_is_the_one_being_scanned(self) -> None:
        assert Path(inspect.getsourcefile(hosted) or "").resolve() == HOSTED_SOURCE.resolve()
