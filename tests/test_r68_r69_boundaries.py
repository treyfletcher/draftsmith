"""R68, R69 (AC26): localhost mode is unchanged, and the new modules stay in their lanes.

The import rules are read off the syntax tree, every one beside a sample that
breaks it, because a scan that cannot find a violation proves nothing by
finding none. The behavioural half shows that an app from ``assemble_app``
given only ``create_app``'s arguments answers exactly as one from
``create_app``, and that nothing a caller or a visitor can supply — an
environment variable, a header, a query string — turns one kind of app into
the other.

What this file cannot show is that the pre-existing suite passes "with no
assertion edited"; that is a statement about the diff, and the test report
makes it.
"""

from __future__ import annotations

import ast
import inspect
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from draftsmith.llm.client import LLMTransportError
from draftsmith.llm.fixture import FixtureLLMClient
from draftsmith.web import app as app_module
from draftsmith.web.app import (
    LOCALHOST_DESCRIPTION,
    SecurityHeadersMiddleware,
    assemble_app,
    create_app,
    serve,
)
from draftsmith.web.hosted import create_hosted_app
from draftsmith.web.provider import DemoLLMClient, create_app_from_env
from draftsmith.web.store import InMemorySessionStore

from .hosted_helpers import (
    HOSTED_ELEMENT,
    HOSTED_ONLY_HEADERS,
    HOSTED_SENTENCE,
    HOSTING_DIR,
    LOCALHOST_SENTENCE,
    PACKAGE,
    REPO_ROOT,
    STATIC_DIR,
)
from .web_helpers import scenario, script_for, user_messages

SDKS = {"boto3", "botocore", "anthropic"}


def shipped_modules() -> list[Path]:
    """Every Python file that ships: the package and the entry directory."""
    return sorted(
        path
        for root in (PACKAGE, HOSTING_DIR)
        for path in root.rglob("*.py")
        if "__pycache__" not in path.parts
    )


def relative(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def imports(tree: ast.AST) -> set[str]:
    """Every module named by an import statement, at any depth in the file.

    ``from a.b import c`` yields ``a.b`` and ``a.b.c`` — ``c`` may be a
    submodule, and a rule about ``draftsmith.adapters`` must see
    ``from draftsmith import adapters``.
    """
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            found.add(module)
            found.update(f"{module}.{alias.name}" for alias in node.names)
    return found


def imports_of(path: Path) -> set[str]:
    return imports(ast.parse(path.read_text(encoding="utf-8")))


def top_levels(names: set[str]) -> set[str]:
    return {name.split(".")[0] for name in names if name}


def under(names: set[str], prefix: str) -> set[str]:
    return {name for name in names if name == prefix or name.startswith(prefix + ".")}


# --- R69: import rules ---------------------------------------------------------------------


class TestImportBoundariesR69:
    @pytest.mark.parametrize("module", ["web/hosted.py", "web/dynamo.py"])
    def test_r69_the_new_web_modules_import_nothing_from_the_adapters(self, module: str) -> None:
        assert under(imports_of(PACKAGE / module), "draftsmith.adapters") == set()

    @pytest.mark.parametrize("module", ["web/hosted.py", "web/dynamo.py"])
    def test_r69_the_new_web_modules_import_no_sdk_no_server_and_no_environment(
        self, module: str
    ) -> None:
        tops = top_levels(imports_of(PACKAGE / module))
        assert tops & (SDKS | {"mangum", "uvicorn", "os", "socket", "subprocess"}) == set()

    def test_r69_mangum_is_imported_nowhere_under_the_package(self) -> None:
        offenders = [
            relative(path)
            for path in sorted(PACKAGE.rglob("*.py"))
            if "mangum" in top_levels(imports_of(path))
        ]
        assert offenders == []

    def test_r69_mangum_is_imported_by_the_entry_module_and_only_by_it(self) -> None:
        importers = [
            relative(path) for path in shipped_modules() if "mangum" in top_levels(imports_of(path))
        ]
        assert importers == ["hosting/lambda_handler.py"]

    def test_r69_the_aws_sdk_is_imported_by_exactly_two_shipped_modules(self) -> None:
        importers = [
            relative(path)
            for path in shipped_modules()
            if top_levels(imports_of(path)) & {"boto3", "botocore"}
        ]
        assert importers == ["draftsmith/adapters/bedrock.py", "hosting/lambda_handler.py"]

    def test_r69_the_entry_module_imports_only_three_package_modules(self) -> None:
        allowed = {"draftsmith.web.hosted", "draftsmith.web.dynamo", "draftsmith.web.store"}
        tree = ast.parse((HOSTING_DIR / "lambda_handler.py").read_text(encoding="utf-8"))
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(a.name for a in node.names if a.name.startswith("draftsmith"))
            elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("draftsmith"):
                modules.add(node.module)
        assert modules <= allowed, modules - allowed
        assert {"draftsmith.web.hosted", "draftsmith.web.dynamo"} <= modules

    def test_r69_nothing_under_hosting_imports_an_adapter(self) -> None:
        files = sorted(HOSTING_DIR.rglob("*.py"))
        assert files, "hosting/ has no Python file to scan"
        for path in files:
            assert under(imports_of(path), "draftsmith.adapters") == set(), relative(path)

    def test_r69_the_package_never_imports_the_entry_directory(self) -> None:
        for path in sorted(PACKAGE.rglob("*.py")):
            tops = top_levels(imports_of(path))
            assert tops & {"hosting", "lambda_handler"} == set(), relative(path)

    def test_r68_nothing_new_imports_a_server_or_calls_serve(self) -> None:
        for path in [PACKAGE / "web" / "hosted.py", PACKAGE / "web" / "dynamo.py", *sorted(
            HOSTING_DIR.rglob("*.py")
        )]:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            assert "uvicorn" not in top_levels(imports(tree)), relative(path)
            names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | {
                node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
            } | {
                alias.name
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
                for alias in node.names
            }
            assert "serve" not in names, relative(path)

    @pytest.mark.parametrize(
        ("sample", "adapters", "tops"),
        [
            ("from draftsmith.adapters.bedrock import create_client\n", True, {"draftsmith"}),
            ("from draftsmith import adapters\n", True, {"draftsmith"}),
            ("import draftsmith.adapters.anthropic as a\n", True, {"draftsmith"}),
            ("def f():\n    from draftsmith.adapters import bedrock\n", True, {"draftsmith"}),
            ("try:\n    import mangum\nexcept ImportError:\n    pass\n", False, {"mangum"}),
            ("class C:\n    def m(self):\n        import botocore.config\n", False, {"botocore"}),
            ("from uvicorn import run\n", False, {"uvicorn"}),
            ('"""Never imports draftsmith.adapters or mangum."""\nimport re\n', False, {"re"}),
            ("adapters = 'draftsmith.adapters'\nimport json\n", False, {"json"}),
        ],
    )
    def test_r69_the_import_scan_sees_imports_wherever_they_are_and_only_imports(
        self, sample: str, adapters: bool, tops: set[str]
    ) -> None:
        """The control for every absence above."""
        found = imports(ast.parse(sample))
        assert bool(under(found, "draftsmith.adapters")) is adapters
        assert top_levels(found) == tops

    def test_r69_the_scans_cover_the_files_they_claim_to(self) -> None:
        names = {relative(path) for path in shipped_modules()}
        assert {
            "draftsmith/web/hosted.py",
            "draftsmith/web/dynamo.py",
            "draftsmith/web/app.py",
            "draftsmith/web/api.py",
            "draftsmith/web/store.py",
            "draftsmith/web/provider.py",
            "draftsmith/web/__main__.py",
            "draftsmith/adapters/bedrock.py",
            "hosting/lambda_handler.py",
        } <= names
        assert len(names) >= 30


# --- R69: assemble_app has exactly two callers ------------------------------------------------


def references_to(tree: ast.Module, name: str) -> list[tuple[str, str]]:
    """Every use of ``name`` in a module: ``(where, how)``.

    ``where`` is the enclosing top-level function or class, or ``<module>``.
    ``how`` is ``call``, ``reference`` (the name used without being called —
    an alias, an argument, an attribute read), ``import``, ``def`` or
    ``string`` (the bare name as a string literal, which is how ``getattr``
    would reach it).
    """
    found: list[tuple[str, str]] = []

    def scan(node: ast.AST, where: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            if node.name == name:
                found.append((where, "def"))
            inner = node.name if where == "<module>" else where
            for child in ast.iter_child_nodes(node):
                scan(child, inner)
            return
        if isinstance(node, ast.Call):
            target = node.func
            called = (
                target.id
                if isinstance(target, ast.Name)
                else target.attr
                if isinstance(target, ast.Attribute)
                else None
            )
            if called == name:
                found.append((where, "call"))
                if isinstance(target, ast.Attribute):
                    scan(target.value, where)
                for child in [*node.args, *node.keywords]:
                    scan(child, where)
                return
        if (isinstance(node, ast.Name) and node.id == name) or (
            isinstance(node, ast.Attribute) and node.attr == name
        ):
            found.append((where, "reference"))
        if isinstance(node, ast.ImportFrom | ast.Import):
            for alias in node.names:
                if alias.name.split(".")[-1] == name or alias.asname == name:
                    found.append((where, "import"))
        if isinstance(node, ast.Constant) and node.value == name:
            found.append((where, "string"))
        for child in ast.iter_child_nodes(node):
            scan(child, where)

    scan(tree, "<module>")
    return found


class TestAssembleAppHasTwoCallersR69:
    def uses(self) -> dict[str, list[tuple[str, str]]]:
        found = {}
        for path in shipped_modules():
            references = references_to(
                ast.parse(path.read_text(encoding="utf-8")), "assemble_app"
            )
            if references:
                found[relative(path)] = sorted(references)
        return found

    def test_ac26_assemble_app_is_called_by_the_two_factories_and_by_nothing_else(self) -> None:
        assert self.uses() == {
            "draftsmith/web/app.py": [("<module>", "def"), ("create_app", "call")],
            "draftsmith/web/hosted.py": [("<module>", "import"), ("create_hosted_app", "call")],
        }

    def test_ac26_there_is_no_call_site_under_hosting(self) -> None:
        assert not any(name.startswith("hosting/") for name in self.uses())
        assert (HOSTING_DIR / "lambda_handler.py").is_file()

    @pytest.mark.parametrize(
        ("sample", "expected"),
        [
            (
                "from draftsmith.web.app import assemble_app\n"
                "def third_factory(store):\n    return assemble_app(None, store)\n",
                [("<module>", "import"), ("third_factory", "call")],
            ),
            (
                "from draftsmith.web import app\n"
                "def handler(store):\n    return app.assemble_app(None, store, page=b'x')\n",
                [("handler", "call")],
            ),
            (
                "from draftsmith.web.app import assemble_app as build\n",
                [("<module>", "import")],
            ),
            (
                "import draftsmith.web.app as a\nbuild = a.assemble_app\n",
                [("<module>", "reference")],
            ),
            (
                "import draftsmith.web.app as a\nbuild = getattr(a, 'assemble_app')\n",
                [("<module>", "string")],
            ),
            (
                "class Factory:\n    def make(self, a):\n        return a.assemble_app(1, 2)\n",
                [("Factory", "call")],
            ),
            (
                "def create_app(c, s):\n    return assemble_app(c, s)\n"
                "def create_app_from_env():\n    return assemble_app(1, 2)\n",
                [("create_app", "call"), ("create_app_from_env", "call")],
            ),
            ('"""Docs mention assemble_app in prose."""\nX = 1\n', []),
        ],
    )
    def test_ac26_the_scan_finds_a_third_call_site_however_it_is_spelled(
        self, sample: str, expected: list[tuple[str, str]]
    ) -> None:
        """The control: a third caller — direct, through the module, under an
        alias, by ``getattr``, from a method — is reported; prose is not."""
        assert sorted(references_to(ast.parse(sample), "assemble_app")) == expected

    def test_ac26_the_entry_points_never_reach_for_hosted_mode(self) -> None:
        """R47: ``python -m draftsmith.web``, ``__main__.py`` and
        ``create_app_from_env`` never call ``create_hosted_app``."""
        for module in ("web/__main__.py", "web/provider.py", "web/app.py", "web/api.py"):
            tree = ast.parse((PACKAGE / module).read_text(encoding="utf-8"))
            assert references_to(tree, "create_hosted_app") == [], module
            assert under(imports(tree), "draftsmith.web.hosted") == set(), module
            assert under(imports(tree), "draftsmith.web.dynamo") == set(), module

    def test_ac26_only_the_entry_module_calls_create_hosted_app(self) -> None:
        callers = {}
        for path in shipped_modules():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            calls = [use for use in references_to(tree, "create_hosted_app") if use[1] == "call"]
            if calls:
                callers[relative(path)] = calls
        assert callers == {"hosting/lambda_handler.py": [("create_handler", "call")]}


# --- R68 (f), R69: the two signatures ------------------------------------------------------------


class TestSignaturesR68:
    def test_ac26_create_apps_signature_is_exactly_v1s(self) -> None:
        parameters = inspect.signature(create_app).parameters
        assert list(parameters) == [
            "llm_client",
            "store",
            "pricing_source",
            "stage_provider",
            "max_body_bytes",
            "static_dir",
        ]
        for name in ("llm_client", "store"):
            assert parameters[name].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
            assert parameters[name].default is inspect.Parameter.empty
        for name in ("pricing_source", "stage_provider", "max_body_bytes", "static_dir"):
            assert parameters[name].kind is inspect.Parameter.KEYWORD_ONLY
        assert parameters["max_body_bytes"].default == 32 * 1024

    def test_r69_assemble_app_adds_three_mechanisms_each_defaulting_to_v1(self) -> None:
        mine = inspect.signature(assemble_app).parameters
        theirs = inspect.signature(create_app).parameters
        assert list(mine) == [*theirs, "page", "outermost", "description"]
        for name, parameter in theirs.items():
            assert mine[name].kind is parameter.kind and mine[name].default == parameter.default
        assert mine["page"].default is None
        assert mine["outermost"].default is SecurityHeadersMiddleware
        assert mine["description"].default == LOCALHOST_DESCRIPTION
        for name in ("page", "outermost", "description"):
            assert mine[name].kind is inspect.Parameter.KEYWORD_ONLY

    def test_r69_no_parameter_of_assemble_app_names_a_mode(self) -> None:
        for name in inspect.signature(assemble_app).parameters:
            for word in ("hosted", "mode", "localhost", "public", "demo", "lambda", "aws"):
                assert word not in name.lower(), name

    def test_r69_assemble_app_reads_no_environment_and_opens_no_socket(self) -> None:
        tree = ast.parse(inspect.getsource(assemble_app))
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | {
            node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
        }
        assert names & {"os", "environ", "getenv", "socket", "uvicorn", "serve"} == set()
        assert "os" not in top_levels(imports_of(PACKAGE / "web" / "app.py"))


# --- R68 (f): assemble_app with create_app's arguments is create_app --------------------------


def scripted_requests(http: TestClient) -> list[tuple[int, dict[str, str], bytes]]:
    """A fixed conversation covering successes and each error class, with
    the session id (random per app) replaced so two runs can be compared."""
    seen: list[tuple[int, dict[str, str], bytes]] = []
    session_id = ""

    def note(response: Any) -> Any:
        body = response.content.replace(session_id.encode(), b"<id>") if session_id else (
            response.content
        )
        headers = {
            name: value
            for name, value in response.headers.items()
            if name not in {"last-modified", "content-length"}
        }
        seen.append((response.status_code, headers, body))
        return response

    created = http.post("/api/sessions")
    session_id = created.json()["session_id"]
    note(created)
    base = f"/api/sessions/{session_id}"
    note(http.get("/"))
    note(http.get("/static/app.js"))
    note(http.get("/static/missing.css"))
    note(http.get(base))
    note(http.post(f"{base}/messages", json={"message": 5}))
    note(http.post(f"{base}/messages", json={"message": "a" * 40_000}))
    for message in user_messages():
        note(http.post(f"{base}/messages", json={"message": message}))
    note(http.post(f"{base}/messages", json={"message": "late"}))
    note(http.get(f"{base}/deliverables/terraform.zip"))
    note(http.post(f"{base}/select", json={"candidate_id": "nope"}))
    note(http.post(f"{base}/select", json={"candidate_id": scenario().candidate_id}))
    note(http.post(f"{base}/deliverables"))
    for name in ("architecture.md", "cost-estimate.md", "terraform.zip", "nope"):
        note(http.get(f"{base}/deliverables/{name}"))
    note(http.get(base))
    note(http.get("/nope"))
    note(http.put("/api/sessions"))
    note(http.get("/api/sessions/unknown"))
    return seen


class TestAssembleAppEqualsCreateAppAC26:
    def test_ac26_given_only_create_apps_arguments_it_answers_exactly_as_create_app(self) -> None:
        via_factory = TestClient(
            create_app(FixtureLLMClient(script_for()), InMemorySessionStore())
        )
        via_assembly = TestClient(
            assemble_app(FixtureLLMClient(script_for()), InMemorySessionStore())
        )
        expected = scripted_requests(via_factory)
        actual = scripted_requests(via_assembly)
        assert len(expected) == 23
        assert {status for status, _, _ in expected} == {200, 201, 404, 405, 409, 413, 422}
        assert actual == expected

    def test_ac26_every_keyword_of_create_app_is_passed_through(self, tmp_path: Path) -> None:
        import shutil

        directory = tmp_path / "static"
        shutil.copytree(STATIC_DIR, directory)
        (directory / "index.html").write_bytes(b"<html>custom static dir</html>")
        script = [LLMTransportError("first call fails")]
        apps = [
            factory(
                FixtureLLMClient(list(script)),
                InMemorySessionStore(),
                max_body_bytes=10,
                static_dir=directory,
            )
            for factory in (create_app, assemble_app)
        ]
        answers = []
        for app in apps:
            http = TestClient(app)
            answers.append(
                (
                    http.get("/").content,
                    http.post("/api/sessions", content=b"x" * 11).status_code,
                    http.post("/api/sessions").status_code,
                )
            )
        assert answers[0] == answers[1] == (b"<html>custom static dir</html>", 413, 502)

    def test_ac26_the_two_apps_are_built_alike(self) -> None:
        via_factory = create_app(DemoLLMClient(), InMemorySessionStore())
        via_assembly = assemble_app(DemoLLMClient(), InMemorySessionStore())
        assert type(via_factory) is type(via_assembly)
        assert via_factory.description == via_assembly.description == LOCALHOST_DESCRIPTION
        assert via_factory.title == via_assembly.title == "draftsmith"
        for app in (via_factory, via_assembly):
            assert app.docs_url is None and app.redoc_url is None and app.openapi_url is None
            assert type(app.build_middleware_stack()) is SecurityHeadersMiddleware

    def test_r68_the_context_names_the_v1_suite_uses_keep_their_meaning(self) -> None:
        for app in (
            create_app(DemoLLMClient(), InMemorySessionStore()),
            create_hosted_app(InMemorySessionStore()),
        ):
            context = app.state.context
            assert isinstance(context.store, InMemorySessionStore)
            assert type(context.engine._client) is DemoLLMClient
            assert len(context.deliverables) == 0
            assert context._locks == {}
            with context.session_lock("s"):
                assert set(context._locks) == {"s"}
            http = TestClient(app)
            session_id = http.post("/api/sessions").json()["session_id"]
            assert context.require_session(session_id).session_id == session_id

    def test_r68_the_description_is_never_served(self) -> None:
        for app in (
            create_app(DemoLLMClient(), InMemorySessionStore()),
            create_hosted_app(InMemorySessionStore()),
        ):
            http = TestClient(app)
            for path in ("/openapi.json", "/docs", "/redoc"):
                response = http.get(path)
                assert response.status_code == 404
                assert app.description not in response.text


# --- R47, R68: nothing switches the mode ---------------------------------------------------------

HOSTED_LOOKING_ENVIRON = {
    "DRAFTSMITH_SESSIONS_TABLE": "draftsmith-demo-sessions",
    "DRAFTSMITH_HOSTED": "1",
    "DRAFTSMITH_MODE": "hosted",
    "HOSTED": "true",
    "AWS_LAMBDA_FUNCTION_NAME": "draftsmith-demo",
    "AWS_EXECUTION_ENV": "AWS_Lambda_python3.12",
    "LAMBDA_TASK_ROOT": "/var/task",
}
SWITCH_HEADERS = {
    "x-draftsmith-mode": "hosted",
    "x-hosted": "1",
    "x-forwarded-proto": "https",
    "x-forwarded-host": "draftsmith.example.com",
    "host": "draftsmith.example.com",
    "via": "2.0 abcdef.cloudfront.net (CloudFront)",
    "x-amz-cf-id": "zq",
    "x-amzn-trace-id": "Root=1-zq",
}
SWITCH_QUERY = "?hosted=1&mode=hosted&localhost=0&public=true"


class TestNothingSwitchesTheModeR47:
    def test_ac26_a_localhost_page_is_the_file_byte_for_byte(self) -> None:
        response = TestClient(create_app_from_env({}, InMemorySessionStore())).get("/")
        assert response.content == (STATIC_DIR / "index.html").read_bytes()
        assert LOCALHOST_SENTENCE.encode() in response.content
        assert HOSTED_SENTENCE.encode() not in response.content

    def test_r47_no_environment_variable_makes_a_localhost_app_hosted(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name, value in HOSTED_LOOKING_ENVIRON.items():
            monkeypatch.setenv(name, value)
        for app in (
            create_app_from_env(HOSTED_LOOKING_ENVIRON, InMemorySessionStore()),
            create_app_from_env(None, InMemorySessionStore()),
            create_app(DemoLLMClient(), InMemorySessionStore()),
        ):
            http = TestClient(app)
            page = http.get("/")
            assert page.content == (STATIC_DIR / "index.html").read_bytes()
            for response in (page, http.post("/api/sessions"), http.get("/static/app.js")):
                for header in HOSTED_ONLY_HEADERS:
                    assert header not in response.headers
            assert app.state.context.versioned is None

    def test_r47_no_header_or_query_makes_a_localhost_app_hosted(self) -> None:
        http = TestClient(create_app_from_env({}, InMemorySessionStore()))
        for response in (
            http.get("/" + SWITCH_QUERY, headers=SWITCH_HEADERS),
            http.get("/static/app.js" + SWITCH_QUERY, headers=SWITCH_HEADERS),
            http.post("/api/sessions" + SWITCH_QUERY, headers=SWITCH_HEADERS),
        ):
            assert response.status_code in (200, 201)
            for header in HOSTED_ONLY_HEADERS:
                assert header not in response.headers
        page = http.get("/" + SWITCH_QUERY, headers=SWITCH_HEADERS)
        assert page.content == (STATIC_DIR / "index.html").read_bytes()

    def test_r47_no_environment_header_or_query_makes_a_hosted_app_localhost(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name, value in {
            "DRAFTSMITH_HOSTED": "0",
            "DRAFTSMITH_MODE": "localhost",
            "DRAFTSMITH_LOCALHOST": "1",
            "DRAFTSMITH_PROVIDER": "fixture",
        }.items():
            monkeypatch.setenv(name, value)
        http = TestClient(create_hosted_app(InMemorySessionStore()))
        headers = {"x-draftsmith-mode": "localhost", "host": "127.0.0.1:8000", "x-hosted": "0"}
        page = http.get("/?hosted=0&mode=localhost&localhost=1", headers=headers)
        assert HOSTED_ELEMENT.encode() in page.content
        assert LOCALHOST_SENTENCE.encode() not in page.content
        created = http.post("/api/sessions?mode=localhost", headers=headers)
        for response in (page, created):
            assert response.headers["cache-control"] == "no-store"
            assert response.headers["strict-transport-security"] == "max-age=31536000"
            assert response.headers["x-robots-tag"] == "noindex, nofollow"

    def test_ac26_serve_refuses_a_non_loopback_host_without_importing_a_server(self) -> None:
        script = textwrap.dedent(
            """
            import sys
            from draftsmith.web.app import serve
            from draftsmith.web.hosted import create_hosted_app
            from draftsmith.web.provider import create_app_from_env
            from draftsmith.web.store import InMemorySessionStore

            for app in (create_app_from_env({}, InMemorySessionStore()),
                        create_hosted_app(InMemorySessionStore())):
                for host in ("0.0.0.0", "::", "10.0.0.5"):
                    try:
                        serve(app, host=host)
                    except ValueError:
                        print("refused", host)
            print("uvicorn" in sys.modules, "mangum" in sys.modules, "boto3" in sys.modules)
            """
        )
        completed = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, cwd=REPO_ROOT
        )
        assert completed.returncode == 0, completed.stderr[-2000:]
        lines = completed.stdout.split("\n")
        assert lines[:6] == [f"refused {host}" for host in ("0.0.0.0", "::", "10.0.0.5")] * 2
        assert lines[6] == "False False False"

    def test_r68_serve_is_the_same_function_and_still_raises_here(self) -> None:
        with pytest.raises(ValueError, match="loopback"):
            serve(create_app(DemoLLMClient(), InMemorySessionStore()), host="0.0.0.0")
        assert app_module.DEFAULT_HOST == "127.0.0.1" and app_module.DEFAULT_PORT == 8000


# --- R69: packaging metadata ------------------------------------------------------------------


class TestProjectMetadataR69:
    @pytest.fixture(scope="class")
    def pyproject(self) -> dict[str, Any]:
        return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    def test_r69_the_hosted_extra_is_exactly_the_two_requirements(
        self, pyproject: dict[str, Any]
    ) -> None:
        extras = pyproject["project"]["optional-dependencies"]
        assert extras["hosted"] == ["mangum >= 0.19, < 1", "boto3 >= 1.34, < 2"]

    def test_ac26_mangum_is_declared_in_dev_with_the_same_requirement(
        self, pyproject: dict[str, Any]
    ) -> None:
        dev = pyproject["project"]["optional-dependencies"]["dev"]
        assert "mangum >= 0.19, < 1" in dev
        __import__("mangum")

    def test_r69_boto3_and_the_other_sdk_are_not_in_dev(self, pyproject: dict[str, Any]) -> None:
        dev = pyproject["project"]["optional-dependencies"]["dev"]
        names = {spec.split()[0].split(">")[0].split("=")[0].split("[")[0].lower() for spec in dev}
        assert names & {"boto3", "botocore", "anthropic", "playwright", "moto"} == set()

    def test_r69_base_dependencies_and_testpaths_are_unchanged(
        self, pyproject: dict[str, Any]
    ) -> None:
        assert pyproject["project"]["dependencies"] == [
            "pydantic >= 2.7, < 3",
            "fastapi >= 0.111, < 1",
            "uvicorn >= 0.30, < 1",
        ]
        assert pyproject["tool"]["pytest"]["ini_options"]["testpaths"] == ["tests"]
        assert pyproject["project"]["optional-dependencies"]["aws"] == ["boto3 >= 1.34, < 2"]

    def test_r69_strict_mypy_covers_the_entry_module(self, pyproject: dict[str, Any]) -> None:
        """A property rather than a pin (Dependencies → Ordering, 2026-12-21):
        ``draftsmith`` is an entry of ``[tool.mypy] files``, and every ``*.py``
        under ``hosting/`` — the entry module among them — is covered by an
        entry there (the file itself or a directory holding it) or by the
        ``package`` job's strict step (R73)."""
        from .test_infra_package_ci_wiring import PACKAGE_COMMANDS

        mypy = pyproject["tool"]["mypy"]
        assert mypy["strict"] is True
        entries = [Path(entry) for entry in mypy["files"]]
        assert Path("draftsmith") in entries
        step = PACKAGE_COMMANDS[0]
        assert step[:4] == ["python", "-m", "mypy", "--strict"]
        strict_step = {Path(argument) for argument in step[4:]}
        scripts = sorted(
            path.relative_to(REPO_ROOT)
            for path in (REPO_ROOT / "hosting").rglob("*.py")
            if "__pycache__" not in path.parts
        )
        assert Path("hosting/lambda_handler.py") in scripts
        uncovered = [
            str(script)
            for script in scripts
            if script not in strict_step
            and not any(script == entry or entry in script.parents for entry in entries)
        ]
        assert uncovered == []

    def test_r69_the_wheel_still_packages_only_draftsmith(self, pyproject: dict[str, Any]) -> None:
        assert pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == ["draftsmith"]


# --- R69: the offline guarantee -------------------------------------------------------------------


class TestOfflineGuaranteeR69:
    def test_ac26_no_offline_test_module_imports_an_sdk_or_a_browser_driver(self) -> None:
        """``tests/`` must pass with neither SDK installed. A test module
        that imported one would turn that into a collection error — or, worse,
        tempt someone to gate it."""
        offenders = []
        files = sorted((REPO_ROOT / "tests").rglob("*.py"))
        assert len(files) >= 50
        for path in files:
            tops = top_levels(imports_of(path))
            if tops & (SDKS | {"playwright", "moto"}):
                offenders.append(relative(path))
        assert offenders == []

    def test_ac26_the_new_modules_import_with_every_sdk_blocked(self) -> None:
        script = textwrap.dedent(
            """
            import importlib.abc, sys

            class Blocker(importlib.abc.MetaPathFinder):
                def find_spec(self, name, path=None, target=None):
                    if name.split(".")[0] in {"boto3", "botocore", "anthropic"}:
                        raise ImportError("blocked by the test: " + name)
                    return None

            sys.meta_path.insert(0, Blocker())
            import draftsmith.web.hosted, draftsmith.web.dynamo, draftsmith.web.store
            from draftsmith.web.hosted import create_hosted_app
            from draftsmith.web.store import InMemorySessionStore
            create_hosted_app(InMemorySessionStore())
            print(sorted(
                name for name in ("boto3", "botocore", "anthropic", "mangum", "uvicorn")
                if name in sys.modules
            ))
            """
        )
        completed = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, cwd=REPO_ROOT
        )
        assert completed.returncode == 0, completed.stderr[-2000:]
        assert completed.stdout.strip() == "[]"
