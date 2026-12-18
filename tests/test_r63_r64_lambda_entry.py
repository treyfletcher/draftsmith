"""R63, R64 (AC23): the Lambda entry module and the fidelity of event translation.

``hosting/lambda_handler.py`` is the impure shell: the one place that reads
the real environment, builds a real AWS client and adapts Lambda events. Here
it is imported under its archive name with a client double injected, so no
SDK and no network are involved, and every canned Function URL event of R64 is
passed through the handler and compared with what the same request produces
from the same hosted app through ``TestClient`` — status, every header, and
the body bytes after undoing the base64 flag.

"The same request against the same state" is literal for the requests that
write: the table is copied first, one copy answers the event and the other
answers ``TestClient``, and the two tables are compared afterwards as well.

Not asserted here, because it cannot be offline (the PM's list): that real
Function URL events look like the canned ones (AC32), and the default client's
effective timeouts (``tests_dynamodb/``). ``mangum`` itself emits a
``DeprecationWarning`` when constructed on Python 3.12 and 3.13 with no event
loop yet; that is the library's and nothing here turns warnings into errors.
"""

from __future__ import annotations

import ast
import copy
import inspect
import logging
import subprocess
import sys
import textwrap
from collections.abc import Iterator, Mapping
from types import ModuleType
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mangum import Mangum

from draftsmith.core.models import Session
from draftsmith.web import api
from draftsmith.web.dynamo import DynamoSessionStore
from draftsmith.web.hosted import HostedConfigError
from draftsmith.web.provider import DemoLLMClient

from .dynamo_double import TABLE_NAME, InMemoryDynamoClient
from .hosted_helpers import (
    ANSWERS,
    CANDIDATES,
    HOSTED_ELEMENT,
    HOSTED_ENVIRON,
    HOSTED_FIXED_HEADERS,
    HOSTING_DIR,
    NO_STORE,
    REPO_ROOT,
    STATIC_CACHE,
    STATIC_DIR,
    create_session,
    decoded_body,
    double,  # noqa: F401 - a fixture
    entry_module,
    function_url_event,
    to_generated,
    to_selection,
)

ENTRY_SOURCE = HOSTING_DIR / "lambda_handler.py"
FIXED_ID = "3f2b8c1e-9a4d-4e6f-8b7a-1c2d3e4f5a6b"
FONTS = sorted((STATIC_DIR / "fonts").glob("*.woff2"))


@pytest.fixture()
def entry(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    yield from entry_module(monkeypatch)


def lowered(headers: Mapping[str, str]) -> dict[str, str]:
    return {name.lower(): value for name, value in headers.items()}


def on_one_clock(handler: Any) -> Any:
    """Put a built handler's store on a fixed clock.

    ``create_handler`` builds its store on the wall clock and offers no way to
    inject another. Two worlds that are compared write ``expires_at`` a moment
    apart, so across a second boundary their tables would differ by one.
    """
    handler.app.state.context.store._clock = lambda: 1_800_000_000.0
    return handler


class Pair:
    """Two identical worlds: one answers events, the other ``TestClient``."""

    def __init__(self, entry: ModuleType, client: InMemoryDynamoClient) -> None:
        self.event_table = client
        self.http_table = copy.deepcopy(client)
        self.handler = on_one_clock(entry.create_handler(HOSTED_ENVIRON, self.event_table))
        self.http = TestClient(
            on_one_clock(entry.create_handler(HOSTED_ENVIRON, self.http_table)).app
        )

    def compare(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        base64_body: bool = False,
        headers: Mapping[str, str] | None = None,
    ) -> tuple[dict[str, Any], Any]:
        """Send the request both ways and hold the two answers to each other."""
        result = self.handler(
            function_url_event(method, path, body=body, base64_body=base64_body, headers=headers),
            None,
        )
        response = self.http.request(method, path, content=body, headers=dict(headers or {}))
        assert result["statusCode"] == response.status_code, (result, response.text[:200])
        assert decoded_body(result) == response.content
        assert lowered(result["headers"]) == lowered(response.headers)
        assert not result.get("cookies"), "the app sets no cookie"
        assert set(result) <= {"statusCode", "headers", "body", "isBase64Encoded", "cookies"}
        assert self.event_table.items == self.http_table.items, "the two tables diverged"
        return result, response


@pytest.fixture()
def pair(
    entry: ModuleType, double: InMemoryDynamoClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> Pair:
    """Both worlds start from one table holding three sessions, and both mint
    the same id for the next session created."""
    seeding = TestClient(on_one_clock(entry.create_handler(HOSTED_ENVIRON, double)).app)
    pair_ids = {
        "generated": to_generated(seeding)["session_id"],
        "selecting": to_selection(seeding)["session_id"],
        "new": create_session(seeding)["session_id"],
    }
    monkeypatch.setattr(api, "new_session_id", lambda: FIXED_ID)
    built = Pair(entry, double)
    built.ids = pair_ids  # type: ignore[attr-defined]
    return built


def assert_r51(result: Mapping[str, Any], *, cacheable: bool) -> None:
    headers = lowered(result["headers"])
    for name, value in HOSTED_FIXED_HEADERS.items():
        assert headers[name] == value, name
    assert headers["cache-control"] == (STATIC_CACHE if cacheable else NO_STORE)


# --- R64: every canned event the requirement lists -------------------------------------------


class TestEventFidelityAC23:
    def test_ac23_the_page(self, pair: Pair) -> None:
        result, _ = pair.compare("GET", "/")
        assert result["statusCode"] == 200
        assert result["isBase64Encoded"] is False
        assert HOSTED_ELEMENT in result["body"]
        assert "Do not expose this port" not in result["body"]
        assert_r51(result, cacheable=False)

    def test_ac23_there_are_fonts_to_check(self) -> None:
        """The premise of the next test: a glob that found nothing would
        parametrize it into zero cases."""
        assert [font.name for font in FONTS] == [
            "inter-latin-wght-normal.woff2",
            "jetbrains-mono-latin-wght-normal.woff2",
        ]

    @pytest.mark.parametrize("font", [font.name for font in FONTS])
    def test_ac23_each_font_is_binary_and_decodes_to_the_file(self, pair: Pair, font: str) -> None:
        result, _ = pair.compare("GET", f"/static/fonts/{font}")
        assert result["statusCode"] == 200
        assert result["isBase64Encoded"] is True
        on_disk = (STATIC_DIR / "fonts" / font).read_bytes()
        assert decoded_body(result) == on_disk
        assert result["body"].encode("ascii") != on_disk, "the body really is encoded"
        assert on_disk[:4] == b"wOF2"
        assert lowered(result["headers"])["content-type"] == "font/woff2"
        assert_r51(result, cacheable=True)

    @pytest.mark.parametrize("name", ["styles.css", "app.js"])
    def test_ac23_the_text_assets(self, pair: Pair, name: str) -> None:
        result, _ = pair.compare("GET", f"/static/{name}")
        assert decoded_body(result) == (STATIC_DIR / name).read_bytes()
        assert_r51(result, cacheable=True)

    def test_ac23_create_with_an_empty_body(self, pair: Pair) -> None:
        result, response = pair.compare("POST", "/api/sessions")
        assert result["statusCode"] == 201
        assert response.json()["session_id"] == FIXED_ID
        assert response.json()["stage"] == "INTERVIEW"
        assert pair.event_table.items[FIXED_ID]["version"] == {"N": "2"}
        assert_r51(result, cacheable=False)

    def test_ac23_create_with_a_declared_empty_body(self, pair: Pair) -> None:
        result, _ = pair.compare(
            "POST",
            "/api/sessions",
            body=b"",
            headers={
                "content-length": "0",
                "x-amz-content-sha256": (
                    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
                ),
            },
        )
        assert result["statusCode"] == 201

    @pytest.mark.parametrize("base64_body", [False, True], ids=["plain", "base64"])
    @pytest.mark.parametrize(
        "text",
        [
            "a document search API",
            "na\u00efve caf\u00e9 \U0001f600 \u65e5\u672c\u8a9e",
            'q"uo\\te\nline',
        ],
        ids=["ascii", "unicode", "escapes"],
    )
    def test_ac23_a_message_delivered_plain_and_base64_encoded(
        self, pair: Pair, base64_body: bool, text: str
    ) -> None:
        import json

        session_id = pair.ids["new"]  # type: ignore[attr-defined]
        body = json.dumps({"message": text}, ensure_ascii=False).encode("utf-8")
        result, response = pair.compare(
            "POST",
            f"/api/sessions/{session_id}/messages",
            body=body,
            base64_body=base64_body,
            headers={"content-type": "application/json", "content-length": str(len(body))},
        )
        assert result["statusCode"] == 200
        stored = Session.model_validate_json(
            pair.event_table.items[session_id]["payload"]["S"]
        )
        assert [turn.content for turn in stored.transcript if turn.role == "user"] == [text]
        assert response.json()["transcript"][1] == {"role": "user", "text": text}
        assert_r51(result, cacheable=False)

    def test_ac23_control_a_base64_body_that_is_not_decoded_would_be_refused(
        self, pair: Pair
    ) -> None:
        """What "mishandles a base64 request body" looks like: the same bytes
        with the flag left off are not JSON, and the app says so. So the 200
        above depends on the adapter decoding."""
        import base64
        import json

        session_id = pair.ids["new"]  # type: ignore[attr-defined]
        encoded = base64.b64encode(json.dumps({"message": "x"}).encode())
        result = pair.handler(
            function_url_event(
                "POST",
                f"/api/sessions/{session_id}/messages",
                body=encoded,
                headers={"content-type": "application/json"},
            ),
            None,
        )
        assert result["statusCode"] == 422

    def test_ac23_select_and_generate(self, pair: Pair) -> None:
        import json

        session_id = pair.ids["selecting"]  # type: ignore[attr-defined]
        body = json.dumps({"candidate_id": CANDIDATES[1]}).encode()
        selected, _ = pair.compare(
            "POST",
            f"/api/sessions/{session_id}/select",
            body=body,
            headers={"content-type": "application/json"},
        )
        assert selected["statusCode"] == 200
        generated, response = pair.compare("POST", f"/api/sessions/{session_id}/deliverables")
        assert generated["statusCode"] == 200
        assert response.json()["deliverables_ready"] is True

    def test_ac23_the_archive_is_binary_and_decodes_to_the_archive(self, pair: Pair) -> None:
        import io
        import zipfile

        session_id = pair.ids["generated"]  # type: ignore[attr-defined]
        result, response = pair.compare(
            "GET", f"/api/sessions/{session_id}/deliverables/terraform.zip"
        )
        assert result["statusCode"] == 200
        assert result["isBase64Encoded"] is True
        archive = decoded_body(result)
        assert archive == response.content and archive[:2] == b"PK"
        with zipfile.ZipFile(io.BytesIO(archive)) as unpacked:
            assert unpacked.testzip() is None
            assert len(unpacked.namelist()) == 3
        headers = lowered(result["headers"])
        assert headers["content-type"] == "application/zip"
        assert headers["content-disposition"] == 'attachment; filename="terraform.zip"'
        assert_r51(result, cacheable=False)

    @pytest.mark.parametrize("name", ["architecture.md", "cost-estimate.md"])
    def test_ac23_the_markdown_downloads(self, pair: Pair, name: str) -> None:
        session_id = pair.ids["generated"]  # type: ignore[attr-defined]
        result, response = pair.compare("GET", f"/api/sessions/{session_id}/deliverables/{name}")
        assert result["statusCode"] == 200
        assert decoded_body(result).decode("utf-8") == response.text
        assert lowered(result["headers"])["content-type"] == "text/markdown; charset=utf-8"

    def test_ac23_the_session_view(self, pair: Pair) -> None:
        session_id = pair.ids["generated"]  # type: ignore[attr-defined]
        _, response = pair.compare("GET", f"/api/sessions/{session_id}")
        assert response.json()["deliverables_ready"] is True
        assert response.json()["session_id"] == session_id

    @pytest.mark.parametrize("path", ["/nope", "/api/nope", "/static/missing.woff2", "/index.html"])
    def test_ac23_an_unknown_path_is_404_in_the_r36_shape(self, pair: Pair, path: str) -> None:
        result, response = pair.compare("GET", path)
        assert result["statusCode"] == 404
        assert response.json() == {
            "error": {"code": "not_found", "message": "Not Found", "retryable": False}
        }
        assert_r51(result, cacheable=False)

    def test_ac23_a_wrong_method_is_405(self, pair: Pair) -> None:
        result, _ = pair.compare("DELETE", "/api/sessions")
        assert result["statusCode"] == 405
        assert_r51(result, cacheable=False)

    def test_ac23_a_declared_body_over_32_kb_is_413_before_any_route(self, pair: Pair) -> None:
        """"From an event that carries a ``Content-Length`` header, as real
        ones do": ``POST /api/sessions`` does not read its body, so only the
        declaration can refuse it."""
        body = b"a" * 40_000
        result, response = pair.compare(
            "POST", "/api/sessions", body=body, headers={"content-length": str(len(body))}
        )
        assert result["statusCode"] == 413
        assert response.json()["error"]["code"] == "body_too_large"
        assert FIXED_ID not in pair.event_table.items, "refused before a session was created"
        assert_r51(result, cacheable=False)

    @pytest.mark.parametrize("base64_body", [False, True], ids=["plain", "base64"])
    def test_ac23_an_undeclared_body_over_32_kb_is_413_where_the_body_is_read(
        self, pair: Pair, base64_body: bool
    ) -> None:
        """"Or on ``POST …/messages``, which reads its body": the event has no
        ``Content-Length`` at all, and the cap counts what arrives."""
        session_id = pair.ids["new"]  # type: ignore[attr-defined]
        body = b'{"message": "' + b"a" * 40_000 + b'"}'
        before = copy.deepcopy(pair.event_table.items)
        result = pair.handler(
            function_url_event(
                "POST",
                f"/api/sessions/{session_id}/messages",
                body=body,
                base64_body=base64_body,
                headers={"content-type": "application/json"},
            ),
            None,
        )
        assert result["statusCode"] == 413
        assert b"body_too_large" in decoded_body(result)
        assert pair.event_table.items == before
        assert_r51(result, cacheable=False)

    def test_ac23_control_a_body_just_under_the_cap_is_accepted(self, pair: Pair) -> None:
        session_id = pair.ids["new"]  # type: ignore[attr-defined]
        body = b'{"message": "' + b"a" * 4000 + b'"}'
        result, _ = pair.compare(
            "POST",
            f"/api/sessions/{session_id}/messages",
            body=body,
            headers={"content-type": "application/json", "content-length": str(len(body))},
        )
        assert result["statusCode"] == 200

    def test_ac23_a_schema_invalid_body_is_422_and_not_echoed(self, pair: Pair) -> None:
        session_id = pair.ids["new"]  # type: ignore[attr-defined]
        result, _ = pair.compare(
            "POST",
            f"/api/sessions/{session_id}/messages",
            body=b'{"zq-77aa-key": "zq-77aa-value"}',
            headers={"content-type": "application/json"},
        )
        assert result["statusCode"] == 422
        assert "zq-77aa" not in result["body"]

    def test_ac23_a_query_string_changes_nothing(self, pair: Pair) -> None:
        event = function_url_event("GET", "/")
        event["rawQueryString"] = "hosted=0&mode=localhost&static=/static/x"
        result = pair.handler(event, None)
        assert result["statusCode"] == 200 and HOSTED_ELEMENT in result["body"]
        assert_r51(result, cacheable=False)

    def test_ac23_a_whole_session_through_events_alone(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        import json

        handler = entry.create_handler(HOSTED_ENVIRON, double)

        def send(method: str, path: str, payload: dict[str, str] | None = None) -> Any:
            body = None if payload is None else json.dumps(payload).encode()
            result = handler(
                function_url_event(
                    method, path, body=body, headers={"content-type": "application/json"}
                ),
                None,
            )
            assert result["statusCode"] in (200, 201), result
            return result

        view = json.loads(send("POST", "/api/sessions")["body"])
        base = f"/api/sessions/{view['session_id']}"
        for text in ANSWERS:
            view = json.loads(send("POST", f"{base}/messages", {"message": text})["body"])
        assert view["stage"] == "SELECTION"
        view = json.loads(send("POST", f"{base}/select", {"candidate_id": CANDIDATES[0]})["body"])
        assert view["stage"] == "COMPLETE"
        assert json.loads(send("POST", f"{base}/deliverables")["body"])["deliverables_ready"]
        assert decoded_body(send("GET", f"{base}/deliverables/terraform.zip"))[:2] == b"PK"


# --- R63: the entry module ------------------------------------------------------------------


class TestCreateHandlerR63:
    def test_r63_the_signature_is_the_frozen_one(self, entry: ModuleType) -> None:
        parameters = inspect.signature(entry.create_handler).parameters
        assert list(parameters) == ["environ", "dynamo_client"]
        for parameter in parameters.values():
            assert parameter.default is None
            assert parameter.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        assert list(inspect.signature(entry.handler).parameters) == ["event", "context"]
        assert list(inspect.signature(entry.build_dynamo_client).parameters) == []
        assert list(inspect.signature(entry.configure_logging).parameters) == []

    def test_r63_it_returns_the_adapter_over_a_hosted_app(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        handler = entry.create_handler(HOSTED_ENVIRON, double)
        assert type(handler) is Mangum
        assert handler.lifespan == "off"
        app = handler.app
        assert isinstance(app, FastAPI)
        context = app.state.context
        assert type(context.engine._client) is DemoLLMClient
        assert type(context.store) is DynamoSessionStore
        assert context.store._client is double
        assert context.store.table_name == TABLE_NAME
        assert context.store.ttl_seconds == 3600
        assert HOSTED_ELEMENT.encode() in TestClient(app).get("/").content

    def test_r63_the_table_name_comes_from_the_mapping(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        handler = entry.create_handler({"DRAFTSMITH_SESSIONS_TABLE": "another-table"}, double)
        assert handler.app.state.context.store.table_name == "another-table"
        response = handler(function_url_event("POST", "/api/sessions"), None)
        assert response["statusCode"] == 503, "the double has no table of that name"

    def test_r63_the_default_mapping_is_the_process_environment(
        self, entry: ModuleType, double: InMemoryDynamoClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
    ) -> None:
        for name in ("DRAFTSMITH_PROVIDER", "DRAFTSMITH_MODEL", "ANTHROPIC_API_KEY"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("DRAFTSMITH_SESSIONS_TABLE", "from-the-process-environment")
        handler = entry.create_handler(dynamo_client=double)
        assert handler.app.state.context.store.table_name == "from-the-process-environment"
        monkeypatch.setenv("DRAFTSMITH_PROVIDER", "bedrock")
        with pytest.raises(HostedConfigError):
            entry.create_handler(dynamo_client=double)
        monkeypatch.delenv("DRAFTSMITH_PROVIDER")
        monkeypatch.delenv("DRAFTSMITH_SESSIONS_TABLE")
        with pytest.raises(HostedConfigError):
            entry.create_handler(dynamo_client=double)

    @pytest.mark.parametrize(
        "environ",
        [
            {},
            {"DRAFTSMITH_SESSIONS_TABLE": "bad name"},
            {**HOSTED_ENVIRON, "DRAFTSMITH_PROVIDER": "bedrock"},
            {**HOSTED_ENVIRON, "DRAFTSMITH_PROVIDER": "anthropic"},
            {**HOSTED_ENVIRON, "DRAFTSMITH_MODEL": "m"},
            {**HOSTED_ENVIRON, "ANTHROPIC_API_KEY": "sk-ant-zq"},
        ],
        ids=["no-table", "bad-table", "bedrock", "anthropic", "model", "api-key"],
    )
    def test_r63_a_refused_environment_builds_nothing(
        self, entry: ModuleType, monkeypatch: pytest.MonkeyPatch, environ: dict[str, str]
    ) -> None:
        """``hosted_settings`` runs first: no client is built, the log levels
        are not touched, and no app exists."""
        built: list[str] = []
        monkeypatch.setattr(entry, "build_dynamo_client", lambda: built.append("client"))
        monkeypatch.setattr(entry, "configure_logging", lambda: built.append("logging"))
        monkeypatch.setattr(entry, "create_hosted_app", lambda store: built.append("app"))
        with pytest.raises(HostedConfigError):
            entry.create_handler(environ)
        assert built == []

    def test_r63_control_an_accepted_environment_builds_the_default_client_once(
        self, entry: ModuleType, double: InMemoryDynamoClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
    ) -> None:
        built: list[str] = []

        def default_client() -> InMemoryDynamoClient:
            built.append("client")
            return double

        monkeypatch.setattr(entry, "build_dynamo_client", default_client)
        handler = entry.create_handler(HOSTED_ENVIRON)
        assert built == ["client"]
        assert handler.app.state.context.store._client is double
        entry.create_handler(HOSTED_ENVIRON, double)
        assert built == ["client"], "an injected client means the default is never built"

    def test_r63_it_fixes_the_log_level(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        for name in ("draftsmith", "mangum"):
            logging.getLogger(name).setLevel(logging.DEBUG)
        entry.create_handler(HOSTED_ENVIRON, double)
        for name in ("draftsmith", "mangum"):
            assert logging.getLogger(name).level == logging.WARNING, name
        for name in ("draftsmith.web.hosted", "draftsmith.web.dynamo", "mangum.http"):
            assert logging.getLogger(name).getEffectiveLevel() == logging.WARNING, name

    def test_r63_the_pinned_client_budget(self, entry: ModuleType) -> None:
        """The constants only. What botocore makes of them is asserted where
        botocore is installed: ``tests_dynamodb/``."""
        assert entry.CONNECT_TIMEOUT_SECONDS == 2
        assert entry.READ_TIMEOUT_SECONDS == 3
        assert entry.MAX_ATTEMPTS == 2
        assert entry.RETRY_MODE == "standard"
        assert set(entry.QUIET_LOGGERS) == {"draftsmith", "mangum"}
        assert entry.HOSTED_LOG_LEVEL == logging.WARNING


class TestHandlerCachingR63:
    def test_r63_the_handler_is_built_on_first_invocation_and_reused(
        self, entry: ModuleType, double: InMemoryDynamoClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
    ) -> None:
        real = entry.create_handler
        built: list[Any] = []

        def counting(*args: Any, **kwargs: Any) -> Any:
            assert args == () and kwargs == {}, "handler() passes nothing: the real environment"
            built.append(real(HOSTED_ENVIRON, double))
            return built[-1]

        monkeypatch.setattr(entry, "create_handler", counting)
        assert entry._handler is None, "importing the module builds nothing"
        first = entry.handler(function_url_event("GET", "/"), None)
        second = entry.handler(function_url_event("POST", "/api/sessions"), None)
        third = entry.handler(function_url_event("GET", "/static/app.js"), None)
        assert (first["statusCode"], second["statusCode"], third["statusCode"]) == (200, 201, 200)
        assert len(built) == 1
        assert entry._handler is built[0]

    def test_r63_a_build_that_fails_raises_on_every_invocation(
        self, entry: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in ("DRAFTSMITH_SESSIONS_TABLE", "DRAFTSMITH_PROVIDER", "DRAFTSMITH_MODEL"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setattr(
            entry, "build_dynamo_client", lambda: pytest.fail("a client was built")
        )
        for _ in range(2):
            with pytest.raises(HostedConfigError):
                entry.handler(function_url_event("GET", "/"), None)
            assert entry._handler is None


# --- R63: imports, on the syntax tree and in a clean interpreter ------------------------------


def module_scope_imports(tree: ast.Module) -> set[str]:
    """Every import that runs when the module is imported: anything not
    inside a function body — including one tucked into a ``try``, an ``if``
    or a class body, which a look at the top-level statements alone misses."""
    found: set[str] = set()

    def visit(node: ast.AST) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            return
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return found


def imports_by_function(tree: ast.Module) -> dict[str, set[str]]:
    """Imports that sit inside a function, by the function's name."""
    found: dict[str, set[str]] = {}
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for node in ast.walk(function):
            if isinstance(node, ast.Import):
                found.setdefault(function.name, set()).update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                found.setdefault(function.name, set()).add(node.module or "")
    return found


class TestEntryModuleImportsR63:
    @pytest.fixture(scope="class")
    def tree(self) -> ast.Module:
        return ast.parse(ENTRY_SOURCE.read_text(encoding="utf-8"))

    def test_r63_the_sdk_is_imported_inside_build_dynamo_client_and_nowhere_else(
        self, tree: ast.Module
    ) -> None:
        assert imports_by_function(tree) == {"build_dynamo_client": {"boto3", "botocore.config"}}
        top = {name.split(".")[0] for name in module_scope_imports(tree)}
        assert top & {"boto3", "botocore", "aiobotocore", "anthropic"} == set()

    def test_r63_mangum_is_imported_at_module_scope(self, tree: ast.Module) -> None:
        assert "mangum" in module_scope_imports(tree)

    def test_r63_the_module_scope_imports_are_exactly_these(self, tree: ast.Module) -> None:
        assert module_scope_imports(tree) == {
            "__future__",
            "logging",
            "os",
            "collections.abc",
            "typing",
            "mangum",
            "draftsmith.web.dynamo",
            "draftsmith.web.hosted",
        }

    def test_r63_it_never_serves_or_listens(self, tree: ast.Module) -> None:
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | {
            node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
        }
        assert names & {"serve", "uvicorn", "socket", "listen", "bind", "run"} == set()

    def test_r63_the_scans_can_see_an_sdk_import_in_the_wrong_place(self) -> None:
        sample = ast.parse(
            "import boto3\n"
            "from botocore.config import Config\n"
            "def create_handler():\n"
            "    import uvicorn\n"
            "    uvicorn.run(app)\n"
        )
        assert module_scope_imports(sample) == {"boto3", "botocore.config"}
        assert imports_by_function(sample) == {"create_handler": {"uvicorn"}}

    @pytest.mark.parametrize(
        "sample",
        [
            "try:\n    import boto3\nexcept ImportError:\n    boto3 = None\n",
            "if True:\n    import boto3\n",
            "class Holder:\n    import boto3\n",
            "with open('x') as f:\n    import boto3\n",
            "for _ in range(1):\n    import boto3\n",
        ],
        ids=["try", "if", "class", "with", "for"],
    )
    def test_r63_an_import_guarded_at_module_scope_is_still_at_module_scope(
        self, sample: str
    ) -> None:
        """Found by mutation: an SDK import wrapped in ``try``/``except
        ImportError`` at the top of the module runs at import all the same,
        and passes every behavioural check where the SDK is not installed."""
        assert module_scope_imports(ast.parse(sample)) >= {"boto3"}

    def test_r63_hosting_is_not_a_package_and_the_module_has_one_name(
        self, entry: ModuleType
    ) -> None:
        assert not (HOSTING_DIR / "__init__.py").exists()
        assert entry.__name__ == "lambda_handler"
        assert "hosting.lambda_handler" not in sys.modules
        offenders = []
        for tree_name in ("draftsmith", "hosting", "tests", "tests_browser", "tests_dynamodb"):
            for path in sorted((REPO_ROOT / tree_name).rglob("*.py")):
                parsed = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(parsed):
                    named = (
                        [alias.name for alias in node.names]
                        if isinstance(node, ast.Import)
                        else [node.module or ""]
                        if isinstance(node, ast.ImportFrom)
                        else []
                    )
                    if any(name == "hosting" or name.startswith("hosting.") for name in named):
                        offenders.append(str(path.relative_to(REPO_ROOT)))
        assert offenders == []

    def test_r63_it_imports_and_runs_with_no_sdk_importable(self) -> None:
        """In a fresh interpreter in which importing ``boto3``, ``botocore``
        or ``anthropic`` raises: the module imports, a handler built over an
        injected double answers a request, no SDK and no web server was ever
        imported, and asking for the default client is what fails."""
        script = textwrap.dedent(
            """
            import importlib.abc, json, sys

            class Blocker(importlib.abc.MetaPathFinder):
                def find_spec(self, name, path=None, target=None):
                    if name.split(".")[0] in {"boto3", "botocore", "anthropic"}:
                        raise ImportError("blocked by the test: " + name)
                    return None

            sys.meta_path.insert(0, Blocker())
            sys.path.insert(0, "hosting")
            import lambda_handler
            from tests.dynamo_double import InMemoryDynamoClient, TABLE_NAME
            from tests.hosted_helpers import function_url_event

            handler = lambda_handler.create_handler(
                {"DRAFTSMITH_SESSIONS_TABLE": TABLE_NAME}, InMemoryDynamoClient()
            )
            page = handler(function_url_event("GET", "/"), None)
            created = handler(function_url_event("POST", "/api/sessions"), None)
            try:
                lambda_handler.build_dynamo_client()
                default_client = "built"
            except ImportError:
                default_client = "ImportError"
            loaded = sorted(
                name for name in ("boto3", "botocore", "anthropic", "uvicorn")
                if name in sys.modules
            )
            print(json.dumps({
                "page": page["statusCode"], "created": created["statusCode"],
                "default_client": default_client, "loaded": loaded,
                "cached": lambda_handler._handler is None,
            }))
            """
        )
        completed = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            timeout=120,
        )
        assert completed.returncode == 0, completed.stderr[-2000:]
        import json

        assert json.loads(completed.stdout.strip().splitlines()[-1]) == {
            "page": 200,
            "created": 201,
            "default_client": "ImportError",
            "loaded": [],
            "cached": True,
        }

    def test_r63_control_the_blocker_in_that_script_does_block(self) -> None:
        """The premise of the test above, in the same kind of interpreter:
        with the finder installed, ``import boto3`` raises — whether or not
        the SDK happens to be installed where the suite runs."""
        script = textwrap.dedent(
            """
            import importlib.abc, sys

            class Blocker(importlib.abc.MetaPathFinder):
                def find_spec(self, name, path=None, target=None):
                    if name.split(".")[0] in {"boto3", "botocore", "anthropic"}:
                        raise ImportError("blocked by the test: " + name)
                    return None

            sys.meta_path.insert(0, Blocker())
            for name in ("boto3", "botocore.config", "anthropic"):
                try:
                    __import__(name)
                    print("imported", name)
                except ImportError:
                    print("blocked", name)
            """
        )
        completed = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, cwd=REPO_ROOT
        )
        assert completed.stdout.split() == [
            "blocked", "boto3", "blocked", "botocore.config", "blocked", "anthropic"
        ]
