"""R32/R33: the app factory's dependency injection and the session store.

The factory tests are as much about what `create_app` does *not* do — read the
environment, detect a credential, import an adapter — as about what it wires.
The store tests drive TTL through an injected clock rather than sleeping.
"""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path

import pytest

from draftsmith.core.models import Session, StageId
from draftsmith.llm.fixture import FixtureLLMClient
from draftsmith.web import app as app_module
from draftsmith.web.app import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    STATIC_DIR,
    create_app,
    serve,
)
from draftsmith.web.store import (
    DEFAULT_MAX_SESSIONS,
    DEFAULT_TTL_SECONDS,
    InMemorySessionStore,
    SessionLimitError,
    SessionStore,
    new_session_id,
)

from .conftest import CREDENTIAL_ENV_VARS
from .web_helpers import build, script_for

WEB_DIR = Path(__file__).resolve().parent.parent / "draftsmith" / "web"

#: R43 puts provider selection — and therefore the only environment read and the
#: only adapter import in the project — in the web wiring layer, which makes the
#: original "no web module reads the environment" scan false by design. The
#: increment-5 coder narrowed the scan to exclude {provider.py, __main__.py}
#: (A-k9); increment 5's tester re-checked that and tightened it to `provider.py`
#: alone, because `__main__.py` needs no exemption: it reads no environment and
#: imports no adapter, and only tripped the original scan because that scan
#: grepped raw text and `__main__.py`'s *docstring* shows `DRAFTSMITH_PROVIDER=…`
#: usage examples. The env scan below now ignores docstrings and comments, so the
#: entry point is covered again. See the increment-5 test report, "A-k9".
ENV_READING_MODULES = {"provider.py"}


def factory_modules() -> list[Path]:
    """Web modules that must stay free of environment reads and adapters."""
    return [p for p in sorted(WEB_DIR.glob("*.py")) if p.name not in ENV_READING_MODULES]


def code_without_docstrings_or_comments(path: Path) -> str:
    """The module's executable text: string literals kept, docstrings dropped.

    A raw-text grep cannot tell `os.environ` in code from `DRAFTSMITH_PROVIDER=`
    in a usage example, and that difference is exactly what A-k9 turned on.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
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
    # `ast.unparse` drops comments outright and re-emits the executable text.
    return ast.unparse(ast.fix_missing_locations(tree))


class Clock:
    """A hand-cranked monotonic clock."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def a_session(session_id: str = "s1", stage: StageId = StageId.INTERVIEW) -> Session:
    return Session(session_id=session_id, stage=stage)


class TestFactorySignatureR32:
    def test_r32_create_app_takes_client_and_store_positionally(self) -> None:
        """R32 pins `create_app(llm_client, store) -> FastAPI` exactly."""
        app = create_app(FixtureLLMClient([]), InMemorySessionStore())
        assert app.__class__.__name__ in {"FastAPI", "_DraftsmithApp"}
        from fastapi import FastAPI

        assert isinstance(app, FastAPI)

    def test_r32_every_other_parameter_is_keyword_only_with_a_default(self) -> None:
        """A-j1: the extras must not change the pinned positional contract."""
        import inspect

        parameters = list(inspect.signature(create_app).parameters.values())
        positional = [
            p for p in parameters if p.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        ]
        assert [p.name for p in positional] == ["llm_client", "store"]
        assert all(p.default is inspect.Parameter.empty for p in positional)
        extras = [p for p in parameters if p.kind is inspect.Parameter.KEYWORD_ONLY]
        assert {p.name for p in extras} == {
            "pricing_source",
            "stage_provider",
            "max_body_bytes",
            "static_dir",
        }
        assert all(p.default is not inspect.Parameter.empty for p in extras)

    def test_r32_two_apps_from_equal_arguments_are_independent(self) -> None:
        one, _, store_one = build()
        two, _, store_two = build()
        assert one is not two
        assert store_one is not store_two
        assert one.state.context.store is store_one
        assert two.state.context.store is store_two

    def test_r32_the_injected_store_is_the_one_used(self) -> None:
        store = InMemorySessionStore()
        app, _, _ = build(store=store)
        assert app.state.context.store is store

    def test_r32_the_injected_client_is_the_one_used(self) -> None:
        app, client, _ = build()
        assert app.state.context.engine._client is client

    def test_r32_an_empty_store_is_not_discarded_by_the_or_idiom(self) -> None:
        """A-j6: `__len__` without `__bool__` would make an empty store falsy."""
        store = InMemorySessionStore()
        assert len(store) == 0
        assert bool(store) is True
        assert (store or InMemorySessionStore()) is store


class TestNoAmbientWiringR32:
    """R32/R43/R45: the factory reads nothing from the environment and reaches
    no adapter. Provider selection lives in the R43 entry point instead."""

    def test_r32_web_modules_import_no_adapter_and_no_sdk(self) -> None:
        imported: set[str] = set()
        for path in factory_modules():
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    imported.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module)
        assert not any(name.startswith("draftsmith.adapters") for name in imported)
        assert not any(name.split(".")[0] in {"boto3", "anthropic"} for name in imported)

    def test_r32_web_modules_never_read_the_environment(self) -> None:
        """Docstrings and comments are excluded, so a module may *document*
        `DRAFTSMITH_PROVIDER=…` without being exempted from the scan."""
        for path in factory_modules():
            source = code_without_docstrings_or_comments(path)
            for token in ("os.environ", "getenv", "dotenv", "DRAFTSMITH_PROVIDER"):
                assert token not in source, f"{path.name} references {token}"

    def test_r32_the_entry_point_module_needs_no_exemption(self) -> None:
        """A-k9 excluded `__main__.py` alongside `provider.py`. It does not need
        the exemption: it reads no environment and imports no adapter, and only
        tripped the original scan through its docstring's usage examples."""
        main = WEB_DIR / "__main__.py"
        assert main in factory_modules(), "the entry point must stay inside the scan"
        code = code_without_docstrings_or_comments(main)
        for token in ("os.environ", "getenv", "DRAFTSMITH_PROVIDER", "DRAFTSMITH_MODEL"):
            assert token not in code, token
        assert "DRAFTSMITH_PROVIDER" in main.read_text(encoding="utf-8"), (
            "the raw text does contain it — in the docstring, which is why the "
            "text-grep version of this scan needed narrowing"
        )

    def test_r43_provider_is_the_only_module_in_the_package_reading_the_environment(
        self,
    ) -> None:
        """The positive test the A-k9 narrowing gave up: instead of asserting
        that no web module reads the environment, assert that exactly one module
        in the *whole package* does, and that it is the R43 wiring."""
        package = WEB_DIR.parent
        readers: set[str] = set()
        for path in sorted(package.rglob("*.py")):
            code = code_without_docstrings_or_comments(path)
            if any(token in code for token in ("os.environ", "os.getenv", "getenv(")):
                readers.add(str(path.relative_to(package)))
        assert readers == {
            "web/provider.py",
            "adapters/anthropic.py",
        }, readers

    def test_r43_the_adapter_reads_only_its_own_credential_variable(self) -> None:
        """`adapters/anthropic.py` is the second reader above; R40 limits it to
        checking that its key variable is *present*."""
        from draftsmith.adapters import anthropic as adapter

        code = code_without_docstrings_or_comments(Path(adapter.__file__))
        assert "os.environ" in code
        assert adapter.API_KEY_ENV == "ANTHROPIC_API_KEY"
        # No other variable is consulted, and the value is never returned.
        assert "DRAFTSMITH_" not in code
        assert "AWS_" not in code

    def test_r43_provider_reads_only_the_three_documented_variables(self) -> None:
        from draftsmith.web import provider

        code = code_without_docstrings_or_comments(Path(provider.__file__))
        found = set(re.findall(r"['\"]([A-Z][A-Z0-9_]{3,})['\"]", code))
        assert found == {"DRAFTSMITH_PROVIDER", "DRAFTSMITH_MODEL", "AWS_REGION"}, found
        assert {provider.PROVIDER_ENV, provider.MODEL_ENV, provider.REGION_ENV} == found

    def test_r32_importing_the_app_module_loads_no_sdk(self) -> None:
        import subprocess
        import sys

        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; import draftsmith.web.app as a; "
                "print(sorted(m for m in sys.modules "
                "if m.split('.')[0] in {'boto3','botocore','anthropic'}))",
            ],
            capture_output=True,
            text=True,
            check=True,
            cwd=Path(__file__).resolve().parent.parent,
        )
        assert completed.stdout.strip() == "[]"

    @pytest.mark.parametrize("variable", CREDENTIAL_ENV_VARS)
    def test_r45_a_hostile_credential_value_changes_nothing(
        self, variable: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A credential in the environment must not be picked up — the app is
        built from its arguments alone."""
        monkeypatch.setenv(variable, "SENTINEL-VALUE-SHOULD-NEVER-APPEAR")
        app, client, _ = build()
        assert app.state.context.engine._client is client
        assert variable in os.environ  # the fixture really did set it

    def test_r32_no_module_level_provider_wiring(self) -> None:
        """Nothing is constructed at import time except constants."""
        for name in ("engine", "client", "app", "store"):
            assert not hasattr(app_module, name), name


class TestServeBindingR32:
    @pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "127.9.9.9"])
    def test_r32_loopback_hosts_are_accepted(self, host: str) -> None:
        assert app_module._is_loopback(host) is True

    @pytest.mark.parametrize(
        "host", ["0.0.0.0", "10.0.0.5", "192.168.1.7", "::", "example.com", ""]
    )
    def test_r32_non_loopback_hosts_are_refused(self, host: str) -> None:
        """A-j16: the refusal is in code, not only in the docs."""
        app, _, _ = build()
        with pytest.raises(ValueError) as excinfo:
            serve(app, host=host)
        assert "loopback" in str(excinfo.value)

    def test_r32_defaults_are_loopback(self) -> None:
        assert DEFAULT_HOST == "127.0.0.1"
        assert isinstance(DEFAULT_PORT, int)
        assert app_module._is_loopback(DEFAULT_HOST)

    def test_r32_refusing_a_host_never_imports_uvicorn(self) -> None:
        """The guard must fire before the server is even loaded."""
        import sys

        app, _, _ = build()
        had_uvicorn = "uvicorn" in sys.modules
        with pytest.raises(ValueError):
            serve(app, host="0.0.0.0")
        if not had_uvicorn:
            assert "uvicorn" not in sys.modules


class TestStoreIdsR33:
    def test_r33_ids_are_uuid4_strings(self) -> None:
        import uuid

        ids = [new_session_id() for _ in range(50)]
        assert len(set(ids)) == 50
        for value in ids:
            parsed = uuid.UUID(value)
            assert parsed.version == 4
            assert str(parsed) == value

    def test_r33_ids_are_server_generated_not_client_supplied(self) -> None:
        """The create route never reads an id from the request."""
        source = (WEB_DIR / "api.py").read_text(encoding="utf-8")
        assert "new_session_id()" in source
        assert "session_id=body" not in source


class TestStoreProtocolR33:
    def test_r33_protocol_has_exactly_the_four_pinned_methods(self) -> None:
        members = {
            name
            for name in SessionStore.__dict__
            if not name.startswith("_") or name in {"get", "put", "delete", "purge_expired"}
        }
        assert members == {"get", "put", "delete", "purge_expired"}

    def test_r33_in_memory_store_satisfies_the_protocol(self) -> None:
        store: SessionStore = InMemorySessionStore()
        assert store.get("nope") is None
        store.put(a_session())
        assert store.get("s1") is not None
        store.delete("s1")
        assert store.get("s1") is None
        assert store.purge_expired() == 0

    def test_r33_defaults_match_the_spec(self) -> None:
        store = InMemorySessionStore()
        assert DEFAULT_TTL_SECONDS == 3600.0
        assert DEFAULT_MAX_SESSIONS == 100
        assert store.ttl_seconds == 3600.0
        assert store.max_sessions == 100

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [({"ttl_seconds": -1}, "ttl_seconds"), ({"max_sessions": 0}, "max_sessions")],
    )
    def test_r33_nonsense_configuration_is_refused(
        self, kwargs: dict[str, float], message: str
    ) -> None:
        with pytest.raises(ValueError) as excinfo:
            InMemorySessionStore(**kwargs)  # type: ignore[arg-type]
        assert message in str(excinfo.value)


class TestStoreTtlR33:
    def test_r33_a_session_lives_until_its_deadline(self) -> None:
        clock = Clock()
        store = InMemorySessionStore(ttl_seconds=100, clock=clock)
        store.put(a_session())
        clock.advance(99)
        assert store.get("s1") is not None
        clock.advance(1)  # deadline is inclusive: expires_at <= now
        assert store.get("s1") is None

    def test_r33_expired_entries_are_purged_not_merely_hidden(self) -> None:
        clock = Clock()
        store = InMemorySessionStore(ttl_seconds=10, clock=clock)
        store.put(a_session())
        assert len(store) == 1
        clock.advance(11)
        assert store.get("s1") is None
        assert len(store) == 0

    def test_r33_an_expired_session_never_resurrects(self) -> None:
        clock = Clock()
        store = InMemorySessionStore(ttl_seconds=10, clock=clock)
        store.put(a_session())
        clock.advance(11)
        assert store.get("s1") is None
        clock.advance(-100)  # even a clock that goes backwards
        assert store.get("s1") is None

    def test_r33_zero_ttl_expires_immediately(self) -> None:
        store = InMemorySessionStore(ttl_seconds=0)
        store.put(a_session())
        assert store.get("s1") is None

    def test_a_j5_put_refreshes_the_deadline_but_get_does_not(self) -> None:
        clock = Clock()
        store = InMemorySessionStore(ttl_seconds=10, clock=clock)
        store.put(a_session())
        clock.advance(9)
        assert store.get("s1") is not None  # a read does not slide the deadline
        store.put(a_session())  # a write does
        clock.advance(9)
        assert store.get("s1") is not None
        clock.advance(2)
        assert store.get("s1") is None

    def test_r33_purge_expired_reports_how_many_went(self) -> None:
        clock = Clock()
        store = InMemorySessionStore(ttl_seconds=10, clock=clock)
        for index in range(3):
            store.put(a_session(f"s{index}"))
        clock.advance(11)
        store.put(a_session("fresh"))  # purges the three on the way in
        assert len(store) == 1
        assert store.purge_expired() == 0

    def test_r33_the_clock_is_monotonic_by_default(self) -> None:
        import time

        assert InMemorySessionStore()._clock is time.monotonic


class TestStoreCapR33:
    """AC11's second clause; its first (ttl_seconds=0 purges to a 404) is in
    the TTL class above."""

    def test_r33_cap_refuses_a_new_session_with_session_limit_error(self) -> None:
        store = InMemorySessionStore(max_sessions=2)
        store.put(a_session("a"))
        store.put(a_session("b"))
        with pytest.raises(SessionLimitError) as excinfo:
            store.put(a_session("c"))
        assert excinfo.value.max_sessions == 2
        assert len(store) == 2

    def test_r33_updating_a_live_session_never_trips_the_cap(self) -> None:
        store = InMemorySessionStore(max_sessions=1)
        store.put(a_session("a"))
        store.put(a_session("a", stage=StageId.SELECTION))
        assert len(store) == 1
        stored = store.get("a")
        assert stored is not None and stored.stage is StageId.SELECTION

    def test_r33_a_full_store_of_dead_sessions_admits_a_new_one(self) -> None:
        clock = Clock()
        store = InMemorySessionStore(ttl_seconds=10, max_sessions=2, clock=clock)
        store.put(a_session("a"))
        store.put(a_session("b"))
        clock.advance(11)
        store.put(a_session("c"))  # purge first, then admit
        assert len(store) == 1

    def test_r33_the_error_message_names_the_cap_and_leaks_nothing(self) -> None:
        store = InMemorySessionStore(max_sessions=1)
        store.put(a_session("a"))
        with pytest.raises(SessionLimitError) as excinfo:
            store.put(a_session("b"))
        message = str(excinfo.value)
        assert "\n" not in message
        assert "b" not in message.replace("sessions", "").replace("limit", "")


class TestStoreCopiesR33:
    def test_a_j6_put_stores_a_deep_copy(self) -> None:
        store = InMemorySessionStore()
        handed_in = a_session()
        store.put(handed_in)
        handed_in.stage = StageId.COMPLETE
        stored = store.get("s1")
        assert stored is not None and stored.stage is StageId.INTERVIEW

    def test_a_j6_a_stored_session_is_not_the_object_handed_in(self) -> None:
        store = InMemorySessionStore()
        handed_in = a_session()
        store.put(handed_in)
        assert store.get("s1") is not handed_in

    def test_r33_delete_of_an_unknown_id_is_a_no_op(self) -> None:
        store = InMemorySessionStore()
        store.delete("never-existed")
        assert len(store) == 0

    def test_r33_get_of_an_unknown_id_returns_none(self) -> None:
        assert InMemorySessionStore().get("never-existed") is None


class TestStaticDirR32:
    def test_r32_static_dir_holds_exactly_the_three_page_files(self) -> None:
        """Top level only; static/fonts/ is pinned in test_static_page_assets.py."""
        assert {path.name for path in STATIC_DIR.iterdir() if path.is_file()} == {
            "index.html",
            "styles.css",
            "app.js",
        }

    def test_r32_static_dir_is_injectable(self, tmp_path: Path) -> None:
        (tmp_path / "index.html").write_text("<p>substitute</p>", encoding="utf-8")
        app, _, _ = build(static_dir=tmp_path)
        from fastapi.testclient import TestClient

        with TestClient(app) as http:
            assert "substitute" in http.get("/").text

    def test_r32_the_script_fixture_is_never_consumed_at_build_time(self) -> None:
        """Building an app must make no LLM call."""
        _, client, _ = build(script_for())
        assert client.calls == []
