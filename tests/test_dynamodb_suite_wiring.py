"""Keeps the DynamoDB Local tree honest from inside the offline suite (R61, AC22).

`tests_dynamodb/` needs `boto3` and a running DynamoDB Local, so it cannot run
here: this suite must pass with only the `dev` extra installed. That
separation is also the risk — a tree that runs in its own CI job can be
emptied, narrowed, pointed somewhere else or dropped from the workflow
without anything in `tests/` going red. These tests are the seam, the
equivalent of `tests/test_browser_suite_wiring.py` for the second non-offline
tree.

They go further than reading text where they can. The tree's three rules — a
floor, no skips, loopback only — are *exercised*: its own `conftest.py` is
run in a subprocess against a missing, a non-loopback and a dead endpoint, and
against sample tests that try to skip. None of that needs an SDK: the refusals
happen before one is imported, and the sample tests do not touch DynamoDB.

One residual gap is stated rather than hidden, as in the browser guard:
deleting the CI job *and* this file in the same change removes the guard
along with what it guards.
"""

from __future__ import annotations

import ast
import http.server
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests_dynamodb import endpoint as guard

REPO_ROOT = Path(__file__).resolve().parent.parent
TREE = REPO_ROOT / "tests_dynamodb"
CONTRACT = REPO_ROOT / "tests" / "dynamo_contract.py"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"

#: Ways a test can be switched off. None may appear in the tree.
ESCAPE_HATCHES = {"skip", "skipif", "xfail", "importorskip"}

ENDPOINT_ENV = "DRAFTSMITH_DYNAMODB_ENDPOINT"
WAIT_ENV = "DRAFTSMITH_DYNAMODB_WAIT_SECONDS"


def tree_modules() -> list[Path]:
    return sorted(TREE.glob("test_*.py"))


def defined_tests(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    ]


def escape_hatches(source: str) -> list[str]:
    """Every use of a skip or expected-failure name, read off the syntax tree
    (the modules discuss skipping in prose)."""
    used = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in ESCAPE_HATCHES:
            used.append(f".{node.attr}")
        if isinstance(node, ast.Name) and node.id in ESCAPE_HATCHES:
            used.append(node.id)
        if isinstance(node, ast.alias) and node.name in ESCAPE_HATCHES:
            used.append(f"import {node.name}")
    return used


def imported_at_import(source: str) -> set[str]:
    """Top-level names of every module imported when the file itself is
    imported: any import outside a function body, however it is wrapped."""
    found: set[str] = set()

    def visit(node: ast.AST) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            return
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add((node.module or "").split(".")[0])
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(ast.parse(source))
    return found


def declared_floor() -> int:
    conftest = (TREE / "conftest.py").read_text(encoding="utf-8")
    floor = re.search(r"^COLLECTION_FLOOR = (\d+)$", conftest, flags=re.MULTILINE)
    assert floor, "tests_dynamodb/conftest.py declares a COLLECTION_FLOOR"
    return int(floor[1])


def run_pytest(
    arguments: list[str], *, cwd: Path = REPO_ROOT, environ: dict[str, str | None]
) -> subprocess.CompletedProcess[str]:
    """``python -m pytest`` in a subprocess. ``environ`` overrides the
    current environment; a ``None`` value removes the variable."""
    env = dict(os.environ)
    for name, value in environ.items():
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    return subprocess.run(
        [sys.executable, "-m", "pytest", *arguments, "-p", "no:cacheprovider"],
        capture_output=True,
        text=True,
        cwd=cwd,
        env=env,
        timeout=300,
    )


def node_ids(arguments: list[str], environ: dict[str, str | None]) -> list[str]:
    completed = run_pytest(
        [*arguments, "--collect-only", "-q", "-o", "addopts="], environ=environ
    )
    assert completed.returncode == 0, completed.stdout[-2000:] + completed.stderr[-2000:]
    return [line for line in completed.stdout.splitlines() if "::" in line]


@pytest.fixture()
def dead_endpoint() -> str:
    """A loopback URL where nothing listens: the port was bound, then freed."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"


class _Quiet(http.server.BaseHTTPRequestHandler):
    server_version = "wiring-test-stand-in"

    def do_GET(self) -> None:
        self.send_response(400)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_GET

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture()
def answering_endpoint() -> Iterator[str]:
    """A loopback HTTP server that answers every request with 400 — enough to
    be "answering", and nothing like DynamoDB."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# --- The tree --------------------------------------------------------------------------


class TestTheTreeExists:
    def test_it_has_its_modules(self) -> None:
        names = {path.name for path in TREE.glob("*.py")}
        assert {"__init__.py", "conftest.py", "endpoint.py", "test_store_contract.py"} <= names
        assert len(tree_modules()) >= 2

    def test_its_floor_is_a_real_floor_and_is_reachable(self) -> None:
        """At least as many as are defined — the contract's cases count, they
        are defined once in ``tests/`` and run here — and no more than the
        tree actually collects."""
        floor = declared_floor()
        defined = sum(len(defined_tests(path)) for path in tree_modules())
        defined += len(defined_tests(CONTRACT))
        assert floor >= 10, "the floor is not a real floor"
        assert floor >= defined, (floor, defined)
        collected = node_ids(["tests_dynamodb"], {ENDPOINT_ENV: "http://127.0.0.1:9"})
        assert len(collected) >= floor, "the floor is above what the tree collects"
        assert len(collected) == floor, "raise COLLECTION_FLOOR when tests are added"

    def test_it_uses_no_escape_hatch(self) -> None:
        used: list[str] = []
        for path in [*sorted(TREE.glob("*.py")), CONTRACT]:
            used += [
                f"{path.name}: {name}"
                for name in escape_hatches(path.read_text(encoding="utf-8"))
            ]
        assert used == []

    @pytest.mark.parametrize(
        ("sample", "found"),
        [
            ("import pytest\n@pytest.mark.skipif(True, reason='x')\ndef test_a(): ...\n", True),
            ("import pytest\ndef test_a():\n    pytest.skip('no server')\n", True),
            ("import pytest\nboto3 = pytest.importorskip('boto3')\n", True),
            ("import pytest\n@pytest.mark.xfail(strict=True)\ndef test_a(): ...\n", True),
            ("from pytest import skip\n", True),
            ("from pytest import importorskip as need\n", True),
            ('"""No skips, no xfail, no importorskip."""\nRULES = ["skip"]\n', False),
        ],
    )
    def test_this_scan_can_see_an_escape_hatch(self, sample: str, found: bool) -> None:
        assert bool(escape_hatches(sample)) is found

    def test_the_sdk_is_never_imported_at_module_scope(self) -> None:
        """So the tree can be *collected* offline — which is how the test
        below compares its contract cases with this suite's — and so that a
        missing SDK surfaces as test errors, never as a collection that
        quietly found nothing."""
        for path in sorted(TREE.glob("*.py")):
            at_import = imported_at_import(path.read_text(encoding="utf-8"))
            assert not at_import & {"boto3", "botocore"}, path.name

    @pytest.mark.parametrize(
        ("sample", "found"),
        [
            ("import boto3\n", True),
            ("from botocore.config import Config\n", True),
            ("try:\n    import boto3\nexcept ImportError:\n    boto3 = None\n", True),
            ("if True:\n    import botocore.exceptions\n", True),
            ("class Holder:\n    import boto3\n", True),
            ("def fixture():\n    import boto3\n    return boto3\n", False),
            ("X = lambda: __import__('json')\nimport json\n", False),
        ],
    )
    def test_the_module_scope_scan_sees_a_guarded_import(self, sample: str, found: bool) -> None:
        assert bool(imported_at_import(sample) & {"boto3", "botocore"}) is found

    def test_the_tree_does_not_run_the_contract_against_the_double(self) -> None:
        for path in sorted(TREE.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | {
                alias.name
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
                for alias in node.names
            }
            assert not names & {"InMemoryDynamoClient", "ConditionIgnoringDynamoClient"}, path.name


# --- The contract is the same contract -----------------------------------------------------


def contract_cases(ids: list[str], class_name: str) -> set[str]:
    marker = f"::{class_name}::"
    return {node.split(marker, 1)[1] for node in ids if marker in node}


class TestBothTreesCollectTheSameContract:
    def test_ac22_the_two_trees_collect_the_same_contract_cases(self) -> None:
        here = contract_cases(
            node_ids(["tests/test_r61_dynamo_double.py"], {}), "TestStoreContractOverTheDouble"
        )
        there = contract_cases(
            node_ids(["tests_dynamodb"], {ENDPOINT_ENV: "http://127.0.0.1:9"}),
            "TestStoreContractOverDynamoDBLocal",
        )
        assert len(here) >= 40, "the contract shrank"
        assert here == there
        assert all(case.startswith("test_contract_") for case in here)

    def test_ac22_the_comparison_can_see_a_missing_case(self) -> None:
        ids = [
            "tests_dynamodb/test_store_contract.py::TestStoreContractOverDynamoDBLocal::test_a",
            "tests_dynamodb/test_store_contract.py::TestStoreContractOverDynamoDBLocal::test_b[x]",
            "tests_dynamodb/test_other.py::TestOther::test_c",
        ]
        assert contract_cases(ids, "TestStoreContractOverDynamoDBLocal") == {"test_a", "test_b[x]"}
        assert contract_cases(ids[:1], "TestStoreContractOverDynamoDBLocal") != contract_cases(
            ids, "TestStoreContractOverDynamoDBLocal"
        )

    def test_ac22_the_local_subclass_adds_overrides_and_drops_nothing(self) -> None:
        """The class that runs the contract against DynamoDB Local must be an
        empty subclass. A method defined on it could replace a contract case
        with a weaker one under the same name, and the id comparison above
        would not notice."""
        tree = ast.parse((TREE / "test_store_contract.py").read_text(encoding="utf-8"))
        classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
        assert [node.name for node in classes] == ["TestStoreContractOverDynamoDBLocal"]
        (subclass,) = classes
        assert [ast.unparse(base) for base in subclass.bases] == ["DynamoStoreContract"]
        body = [
            node
            for node in subclass.body
            if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))
        ]
        assert all(isinstance(node, ast.Pass) for node in body), ast.dump(subclass)
        assert defined_tests(TREE / "test_store_contract.py") == []
        imported = [
            (node.module, [alias.name for alias in node.names])
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.module != "__future__"
        ]
        assert imported == [("tests.dynamo_contract", ["DynamoStoreContract"])]

    def test_ac22_the_contract_names_no_backend(self) -> None:
        """It is one contract because it cannot tell which backend it runs on."""
        tree = ast.parse(CONTRACT.read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module or "")
        assert not any(
            name.split(".")[0] in {"boto3", "botocore", "tests_dynamodb"}
            or name.endswith("dynamo_double")
            for name in imported
        ), imported


# --- Loopback only: the guard as a function -------------------------------------------------

LOOPBACK = [
    "http://127.0.0.1:8000",
    "http://127.0.0.1:8000/",
    "http://127.0.0.1",
    "http://127.255.255.254:1",
    "http://localhost:8000",
    "http://[::1]:8000",
    "  http://127.0.0.1:8000  ",
]

NOT_LOOPBACK = [
    "",
    "   ",
    "http://dynamodb.us-east-1.amazonaws.com",
    "https://dynamodb.us-east-1.amazonaws.com",
    "http://0.0.0.0:8000",
    "http://10.0.0.5:8000",
    "http://192.168.1.10:8000",
    "http://169.254.169.254",
    "http://[::]:8000",
    "http://[fe80::1]:8000",
    "http://127.0.0.1.example.com:8000",
    "http://localhost.example.com:8000",
    "http://localhost.:8000",
    "http://LOCALHOST.example.com",
    "http://127.0.0.1@example.com:8000",
    "http://user:pass@127.0.0.1:8000",
    "http://example.com#@127.0.0.1",
    "http://example.com/?x=127.0.0.1",
    "http://127.0.0.1:8000/path",
    "http://127.0.0.1:8000?x=1",
    "http://127.0.0.1:8000#f",
    "https://127.0.0.1:8000",
    "127.0.0.1:8000",
    "//127.0.0.1:8000",
    "ftp://127.0.0.1",
    "http://",
    "http://:8000",
    "http://2130706433:8000",
    "http://0x7f.0.0.1:8000",
    "http://127.1:8000",
    "http://127.0.0.1:99999",
    "http://127.0.0.1:port",
    "http://dynamodb-local:8000",
    "http://host.docker.internal:8000",
]


class TestTheLoopbackGuard:
    @pytest.mark.parametrize("url", LOOPBACK)
    def test_ac22_a_loopback_endpoint_is_accepted(self, url: str) -> None:
        accepted = guard.loopback_endpoint({ENDPOINT_ENV: url})
        assert accepted == url.strip().rstrip("/")

    @pytest.mark.parametrize("url", NOT_LOOPBACK)
    def test_ac22_anything_else_is_refused(self, url: str) -> None:
        with pytest.raises(guard.EndpointRefused) as caught:
            guard.loopback_endpoint({ENDPOINT_ENV: url})
        assert ENDPOINT_ENV in str(caught.value)

    def test_ac22_an_absent_variable_is_refused(self) -> None:
        with pytest.raises(guard.EndpointRefused, match="is not set"):
            guard.loopback_endpoint({})
        with pytest.raises(guard.EndpointRefused):
            guard.loopback_endpoint({"AWS_ENDPOINT_URL": "http://127.0.0.1:8000"})

    def test_ac22_the_variable_has_no_default_and_the_pinned_name(self) -> None:
        assert guard.ENDPOINT_ENV == ENDPOINT_ENV
        assert guard.WAIT_ENV == WAIT_ENV
        assert guard.DEFAULT_WAIT_SECONDS == 60.0

    def test_ac22_the_guard_resolves_no_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Decided by spelling alone: a resolver that would answer "loopback"
        for anything is never consulted."""

        def resolver(*args: object, **kwargs: object) -> object:
            raise AssertionError("the guard looked a name up")

        monkeypatch.setattr(socket, "getaddrinfo", resolver)
        monkeypatch.setattr(socket, "gethostbyname", resolver)
        assert guard.is_loopback_host("localhost") is True
        assert guard.is_loopback_host("127.0.0.1.example.com") is False
        with pytest.raises(guard.EndpointRefused):
            guard.loopback_endpoint({ENDPOINT_ENV: "http://internal-name:8000"})

    @pytest.mark.parametrize("raw", ["0", "-1", "601", "soon", "nan", "inf", "1e9"])
    def test_ac22_a_malformed_wait_is_refused_not_ignored(self, raw: str) -> None:
        with pytest.raises(guard.EndpointRefused):
            guard.wait_seconds({WAIT_ENV: raw})

    def test_ac22_the_wait_is_bounded_by_default_and_when_overridden(self) -> None:
        assert guard.wait_seconds({}) == 60.0
        assert guard.wait_seconds({WAIT_ENV: ""}) == 60.0
        assert guard.wait_seconds({WAIT_ENV: "1.5"}) == 1.5
        assert guard.wait_seconds({WAIT_ENV: "600"}) == 600.0

    def test_ac22_waiting_on_a_dead_port_ends_in_an_error_after_the_bound(
        self, dead_endpoint: str
    ) -> None:
        started = time.monotonic()
        with pytest.raises(guard.EndpointNotAnswering) as caught:
            guard.wait_for_endpoint(dead_endpoint, 1.0)
        elapsed = time.monotonic() - started
        assert 0.9 <= elapsed < 10, elapsed
        assert dead_endpoint in str(caught.value)

    def test_ac22_a_port_that_accepts_but_never_speaks_is_not_an_answer(self) -> None:
        """The service container's published port accepts TCP connections
        before the process behind it is up. Connecting is not enough."""
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(8)
            url = f"http://127.0.0.1:{listener.getsockname()[1]}"
            with pytest.raises(guard.EndpointNotAnswering):
                guard.wait_for_endpoint(url, 0.5)

    def test_ac22_control_waiting_on_a_live_server_returns_at_once(
        self, answering_endpoint: str
    ) -> None:
        started = time.monotonic()
        banner = guard.wait_for_endpoint(answering_endpoint, 30.0)
        assert time.monotonic() - started < 5
        assert "wiring-test-stand-in" in banner

    def test_ac22_a_server_that_comes_up_late_is_waited_for(self) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        servers: list[http.server.ThreadingHTTPServer] = []

        def start_late() -> None:
            time.sleep(1.0)
            server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
            servers.append(server)
            server.serve_forever()

        thread = threading.Thread(target=start_late, daemon=True)
        thread.start()
        try:
            banner = guard.wait_for_endpoint(f"http://127.0.0.1:{port}", 20.0)
            assert "wiring-test-stand-in" in banner
        finally:
            thread.join(timeout=3) if not servers else None
            for server in servers:
                server.shutdown()
                server.server_close()


# --- Loopback only, floor, no skips: the tree's own conftest, run ------------------------------


def assert_refused_to_start(completed: subprocess.CompletedProcess[str]) -> str:
    """Exit code 4 (usage error) with the tree's own message, and not one
    test run, passed or skipped."""
    output = completed.stdout + completed.stderr
    assert completed.returncode == 4, (completed.returncode, output[-1500:])
    assert "tests_dynamodb refuses to start" in output or "the floor is" in output, output[-1500:]
    for word in (" passed", " failed", " skipped", " xfailed", " error"):
        assert word not in output, (word, output[-1500:])
    return output


class TestTheTreeRefusesToStart:
    def test_ac22_without_the_endpoint_variable_it_errors(self) -> None:
        output = assert_refused_to_start(
            run_pytest(["tests_dynamodb"], environ={ENDPOINT_ENV: None})
        )
        assert f"{ENDPOINT_ENV} is not set" in output

    @pytest.mark.parametrize(
        "url",
        [
            "http://dynamodb.us-east-1.amazonaws.com",
            "https://dynamodb.us-east-1.amazonaws.com",
            "http://10.0.0.5:8000",
            "http://127.0.0.1@example.com:8000",
            "http://localhost.example.com:8000",
            # S40, ratified: a name other than `localhost` is refused by its
            # spelling — including the CI service's own name, which would
            # resolve to a container on the job's network.
            "http://dynamodb-local:8000",
            "https://127.0.0.1:8000",
            "https://localhost:8000",
        ],
    )
    def test_ac22_with_an_endpoint_that_is_not_loopback_it_errors(self, url: str) -> None:
        output = assert_refused_to_start(
            run_pytest(["tests_dynamodb"], environ={ENDPOINT_ENV: url, WAIT_ENV: "1"})
        )
        assert ENDPOINT_ENV in output

    def test_ac22_with_a_loopback_endpoint_that_does_not_answer_it_errors(
        self, dead_endpoint: str
    ) -> None:
        started = time.monotonic()
        output = assert_refused_to_start(
            run_pytest(["tests_dynamodb"], environ={ENDPOINT_ENV: dead_endpoint, WAIT_ENV: "1"})
        )
        assert "nothing answered HTTP" in output
        assert time.monotonic() - started < 60, "the wait was not bounded"

    def test_ac22_control_with_an_answering_loopback_endpoint_it_does_start(
        self, answering_endpoint: str
    ) -> None:
        """The other arm: given something that answers on loopback the tree
        gets as far as running tests — so the three refusals above are about
        the endpoint and not a tree that never starts. (Here the tests then
        fail or error: the stand-in is not DynamoDB, and offline there is no
        SDK. Neither outcome is a refusal, and neither is a skip.)"""
        completed = run_pytest(
            ["tests_dynamodb", "-k", "this_tree_is_not_running_against_the_double"],
            environ={ENDPOINT_ENV: answering_endpoint, WAIT_ENV: "5"},
        )
        output = completed.stdout + completed.stderr
        assert completed.returncode in (0, 1), output[-1500:]
        assert "refuses to start" not in output
        assert " skipped" not in output
        assert re.search(r"\b1 (passed|failed|error)", output), output[-1500:]

    @pytest.mark.parametrize(
        "narrowing",
        [
            ["tests_dynamodb/test_store_contract.py"],
            ["tests_dynamodb", "--deselect", "tests_dynamodb/test_store_contract.py"],
            ["tests_dynamodb", "-m", "no_such_marker"],
        ],
        ids=["one-module", "deselect", "marker"],
    )
    def test_ac22_a_run_narrowed_below_the_floor_is_refused(
        self, answering_endpoint: str, narrowing: list[str]
    ) -> None:
        output = assert_refused_to_start(
            run_pytest(narrowing, environ={ENDPOINT_ENV: answering_endpoint, WAIT_ENV: "5"})
        )
        assert f"the floor is {declared_floor()}" in output

    def test_ac22_a_run_narrowed_by_k_alone_is_accepted(self, answering_endpoint: str) -> None:
        """S40, ratified: ``-k`` is exempt, so one case can be run by hand.
        The same narrowing done with ``--deselect`` is refused (above); with
        ``-k`` the run starts and its tests run — here against a stand-in
        that is not DynamoDB, so they fail or error. Neither is a refusal and
        neither is a skip."""
        completed = run_pytest(
            ["tests_dynamodb", "-k", "test_contract_delete"],
            environ={ENDPOINT_ENV: answering_endpoint, WAIT_ENV: "5"},
        )
        output = completed.stdout + completed.stderr
        assert completed.returncode in (0, 1), output[-1500:]
        assert "refuses to start" not in output and "the floor is" not in output
        assert " skipped" not in output
        assert re.search(r"\b\d+ deselected", output), output[-1500:]
        ran = re.findall(r"\b(\d+) (?:passed|failed|errors?)\b", output)
        assert ran and 0 < sum(int(n) for n in ran) < declared_floor(), output[-1500:]


SAMPLE_TESTS = '''
import pytest


def test_sample_passes():
    assert True


def test_sample_skips():
    pytest.skip("no server here")


@pytest.mark.skipif(True, reason="not today")
def test_sample_skipif():
    assert True


def test_sample_importorskip():
    pytest.importorskip("a_module_that_does_not_exist_zq")


@pytest.mark.xfail(reason="expected")
def test_sample_xfail():
    assert False
'''


class TestTheTreeAllowsNoSkips:
    @pytest.fixture()
    def copy(self, tmp_path: Path) -> Path:
        """The tree's real ``conftest.py`` and guard, copied beside sample
        tests that try each way of not running."""
        target = tmp_path / "tests_dynamodb"
        target.mkdir()
        for name in ("__init__.py", "conftest.py", "endpoint.py"):
            shutil.copy(TREE / name, target / name)
        (target / "test_sample.py").write_text(SAMPLE_TESTS, encoding="utf-8")
        return tmp_path

    def test_ac22_a_skip_of_any_kind_is_reported_as_a_failure(
        self, copy: Path, answering_endpoint: str
    ) -> None:
        completed = run_pytest(
            ["tests_dynamodb", "-k", "sample", "-o", "addopts="],
            cwd=copy,
            environ={ENDPOINT_ENV: answering_endpoint, WAIT_ENV: "5"},
        )
        output = completed.stdout + completed.stderr
        assert completed.returncode == 1, output[-2000:]
        # A skip decided before the test body runs (skipif) surfaces as an
        # error at setup; the other three as failures. None is a skip.
        assert "3 failed, 1 passed, 1 error" in output, output[-2000:]
        assert " skipped" not in output and " xfailed" not in output
        assert output.count("tests_dynamodb allows no skips") >= 4

    def test_ac22_control_without_the_trees_conftest_those_same_tests_skip(
        self, copy: Path, answering_endpoint: str
    ) -> None:
        """The premise: the sample tests really are skips and an expected
        failure when nothing intervenes."""
        (copy / "tests_dynamodb" / "conftest.py").unlink()
        completed = run_pytest(
            ["tests_dynamodb", "-o", "addopts="],
            cwd=copy,
            environ={ENDPOINT_ENV: answering_endpoint},
        )
        output = completed.stdout + completed.stderr
        assert completed.returncode == 0, output[-2000:]
        assert "1 passed, 3 skipped, 1 xfailed" in output, output[-2000:]

    def test_ac22_the_copy_also_enforces_the_floor(
        self, copy: Path, answering_endpoint: str
    ) -> None:
        output = assert_refused_to_start(
            run_pytest(["tests_dynamodb"], cwd=copy, environ={ENDPOINT_ENV: answering_endpoint})
        )
        assert f"selected 5 tests; the floor is {declared_floor()}" in output


# --- The workflow ------------------------------------------------------------------------------


def job_block(name: str, text: str | None = None) -> str:
    """The text of one job in the workflow, by its two-space-indented key."""
    source = WORKFLOW.read_text(encoding="utf-8") if text is None else text
    match = re.search(
        rf"^  {name}:\n(?P<body>(?:^(?:    .*|\s*)\n?)+)", source, flags=re.MULTILINE
    )
    assert match, f"the workflow has no `{name}` job"
    return match["body"]


def pytest_lines(block: str) -> list[str]:
    """The job's lines that run pytest. A YAML comment runs nothing, so it is
    not one of them (review: a commented-out line used to satisfy the check
    below on its own)."""
    return [
        line.strip()
        for line in block.splitlines()
        if "pytest" in line and "run" in line and not line.strip().startswith("#")
    ]


#: The one shape a pytest line of the job may have: the whole tree, and
#: nothing after it that could change the step's exit status.
WHOLE_TREE_LINE = re.compile(r"(?:- )?run: python -m pytest tests_dynamodb")


#: A job environment that narrows nothing, for the samples below.
CLEAN_ENV = "    env:\n      AWS_DEFAULT_REGION: us-east-1\n"


def project_addopts() -> str:
    """The ``addopts`` every pytest run in this repository picks up."""
    with (REPO_ROOT / "pyproject.toml").open("rb") as handle:
        options = tomllib.load(handle)["tool"]["pytest"]["ini_options"]
    return str(options.get("addopts", ""))


def hidden_options(workflow: str, addopts: str) -> list[str]:
    """Ways a run could be narrowed without a flag on its command line: the
    environment variable pytest reads options from, set anywhere in the
    workflow, or a narrowing flag in the project's ``addopts``."""
    found = ["PYTEST_ADDOPTS"] if "PYTEST_ADDOPTS" in workflow else []
    return found + narrowing_in(f"pytest {addopts}")


def runs_the_whole_tree(block: str) -> bool:
    """Every pytest line of the job runs the whole tree and ends there — so
    no ``|| true``, ``; exit 0`` or narrowing can ride along on any of them."""
    lines = pytest_lines(block)
    return bool(lines) and all(WHOLE_TREE_LINE.fullmatch(line) for line in lines)


NARROWING_FLAGS = (" -m ", " -k ", "--deselect", "--ignore", "--co", "--collect-only", " -x ")


def narrowing_in(line: str) -> list[str]:
    """Flags after ``pytest`` that would make the job run less than the tree.
    Only what follows ``pytest``: ``python -m pytest`` has an ``-m`` of its own."""
    arguments = " " + line.split("pytest", 1)[1] + " "
    return [flag.strip() for flag in NARROWING_FLAGS if flag in arguments]


def image_pin_problem(block: str) -> str | None:
    """Why the job's DynamoDB Local image is not pinned, or ``None`` if it is."""
    images = re.findall(r"^\s*image:\s*(\S+)\s*$", block, flags=re.MULTILINE)
    if len(images) != 1:
        return f"expected one service image, found {images}"
    image = images[0].strip("\"'")
    if not image.startswith("amazon/dynamodb-local"):
        return f"not the DynamoDB Local image: {image}"
    if "@sha256:" in image:
        digest = image.split("@sha256:", 1)[1]
        return None if re.fullmatch(r"[0-9a-f]{64}", digest) else "malformed digest"
    if ":" not in image:
        return "no tag: that means latest"
    tag = image.split(":", 1)[1]
    if tag == "latest" or not re.fullmatch(r"\d+\.\d+\.\d+", tag):
        return f"tag `{tag}` is not an explicit version"
    return None


def job_environment(block: str) -> dict[str, str]:
    """The ``NAME: value`` pairs of the job's ``env:`` mapping."""
    match = re.search(r"^    env:\n((?:      \S.*\n)+)", block, flags=re.MULTILINE)
    assert match, "the job has no env mapping"
    pairs = (line.strip().split(":", 1) for line in match[1].splitlines())
    return {name.strip(): value.strip().strip("\"'") for name, value in pairs}


class TestTheWorkflowRunsIt:
    def test_ac22_a_dynamodb_job_runs_the_whole_tree(self) -> None:
        lines = pytest_lines(job_block("dynamodb"))
        assert lines, "the dynamodb job never invokes pytest"
        assert any(re.search(r"pytest tests_dynamodb\s*$", line) for line in lines), lines
        assert runs_the_whole_tree(job_block("dynamodb")), lines

    @pytest.mark.parametrize(
        ("steps", "whole"),
        [
            ("      - run: python -m pytest tests_dynamodb\n", True),
            ("      - name: Contract\n        run: python -m pytest tests_dynamodb\n", True),
            (
                "      # run: python -m pytest tests_dynamodb\n"
                "      - run: python -m pytest tests_dynamodb || true\n",
                False,
            ),
            ("      - run: python -m pytest tests_dynamodb; exit 0\n", False),
            ("      - run: python -m pytest tests_dynamodb -k contract\n", False),
            ("      # run: python -m pytest tests_dynamodb\n      - run: echo skipped\n", False),
        ],
        ids=["bare", "named", "comment-and-swallowed", "exit-0", "narrowed", "comment-only"],
    )
    def test_ac22_the_whole_tree_check_can_see_a_job_that_cannot_fail(
        self, steps: str, whole: bool
    ) -> None:
        """Added in review. A commented-out line used to satisfy the check
        above while the real step swallowed pytest's exit status."""
        sample = "jobs:\n  dynamodb:\n    runs-on: ubuntu-latest\n    steps:\n" + steps
        assert runs_the_whole_tree(job_block("dynamodb", sample)) is whole

    def test_ac22_the_dynamodb_job_narrows_nothing(self) -> None:
        for line in pytest_lines(job_block("dynamodb")):
            assert narrowing_in(line) == [], line

    def test_ac22_nothing_outside_the_command_line_narrows_the_run_either(self) -> None:
        """Added in review. pytest also reads options from ``PYTEST_ADDOPTS``
        and from the project's ``addopts``, and the tree exempts ``-k`` from
        its floor: ``PYTEST_ADDOPTS: -k contract`` in the job's env ran 42 of
        the 51 tests, green, with every check above still passing."""
        assert hidden_options(WORKFLOW.read_text(encoding="utf-8"), project_addopts()) == []

    @pytest.mark.parametrize(
        ("workflow", "addopts", "found"),
        [
            ("    env:\n      PYTEST_ADDOPTS: -k contract\n", "-q", ["PYTEST_ADDOPTS"]),
            ("env:\n  PYTEST_ADDOPTS: '-p no:x'\njobs:\n", "-q", ["PYTEST_ADDOPTS"]),
            (CLEAN_ENV, "-q -k contract", ["-k"]),
            (CLEAN_ENV, "-q --deselect a::b", ["--deselect"]),
            (CLEAN_ENV, "-q", []),
        ],
        ids=["job-env", "workflow-env", "addopts-k", "addopts-deselect", "clean"],
    )
    def test_ac22_the_hidden_option_check_can_see_one(
        self, workflow: str, addopts: str, found: list[str]
    ) -> None:
        assert hidden_options(workflow, addopts) == found

    @pytest.mark.parametrize(
        ("line", "flags"),
        [
            ("run: python -m pytest tests_dynamodb -m 'not slow'", ["-m"]),
            ("run: python -m pytest tests_dynamodb -k contract", ["-k"]),
            ("run: python -m pytest tests_dynamodb --deselect a::b", ["--deselect"]),
            ("run: python -m pytest tests_dynamodb --collect-only", ["--co", "--collect-only"]),
            ("run: python -m pytest tests_dynamodb", []),
        ],
    )
    def test_ac22_the_narrowing_check_can_see_a_narrowed_run(
        self, line: str, flags: list[str]
    ) -> None:
        assert narrowing_in(line) == flags

    def test_ac22_the_dynamodb_job_is_blocking(self) -> None:
        assert "continue-on-error" not in job_block("dynamodb")
        assert "if:" not in job_block("dynamodb"), "a conditional job is a job that can not run"

    def test_ac22_the_workflow_runs_on_every_pull_request(self) -> None:
        text = WORKFLOW.read_text(encoding="utf-8")
        triggers = text.split("jobs:", 1)[0]
        assert re.search(r"^  pull_request:\s*$", triggers, flags=re.MULTILINE), triggers

    def test_ac22_the_image_is_pinned_to_an_explicit_version_or_digest(self) -> None:
        assert image_pin_problem(job_block("dynamodb")) is None

    @pytest.mark.parametrize(
        ("image", "pinned"),
        [
            ("amazon/dynamodb-local:3.3.0", True),
            ("amazon/dynamodb-local@sha256:" + "a" * 64, True),
            ("amazon/dynamodb-local:latest", False),
            ("amazon/dynamodb-local", False),
            ("amazon/dynamodb-local:3", False),
            ("amazon/dynamodb-local:3.3", False),
            ("amazon/dynamodb-local:stable", False),
            ("amazon/dynamodb-local@sha256:abc", False),
            ("localstack/localstack:3.3.0", False),
        ],
    )
    def test_ac22_the_pin_check_can_tell_a_pin_from_a_float(self, image: str, pinned: bool) -> None:
        block = f"    services:\n      dynamodb-local:\n        image: {image}\n"
        assert (image_pin_problem(block) is None) is pinned

    def test_ac22_the_job_gives_the_tree_a_loopback_endpoint_on_the_published_port(self) -> None:
        block = job_block("dynamodb")
        environment = job_environment(block)
        url = guard.loopback_endpoint(environment)
        port = url.rsplit(":", 1)[1]
        assert re.search(rf"^\s*- {port}:8000\s*$", block, flags=re.MULTILINE), (
            "the endpoint's port is not the one the service publishes"
        )
        assert WAIT_ENV not in environment, "the job should use the tree's own bound"

    def test_ac22_the_jobs_credentials_are_dummies_that_are_valid_nowhere(self) -> None:
        environment = job_environment(job_block("dynamodb"))
        key_id = environment["AWS_ACCESS_KEY_ID"]
        secret = environment["AWS_SECRET_ACCESS_KEY"]
        assert not re.fullmatch(r"(AKIA|ASIA)[A-Z0-9]{16}", key_id), "shaped like a real key id"
        assert len(secret) != 40, "shaped like a real secret key"
        assert "secrets." not in job_block("dynamodb"), "no repository secret reaches this job"
        assert "${{" not in "".join(environment.values())
        assert environment["AWS_DEFAULT_REGION"]
        assert "AWS_SESSION_TOKEN" not in environment and "AWS_PROFILE" not in environment

    def test_ac22_the_job_installs_the_sdk_from_the_hosted_extra(self) -> None:
        block = job_block("dynamodb")
        assert re.search(r'pip install -e "\.\[dev,hosted\]"', block), block

    def test_ac22_the_offline_job_does_not_claim_this_tree_or_install_an_sdk(self) -> None:
        """If the matrix job started naming tests_dynamodb it would need
        boto3 and a server, and the pressure to make that pass is a skip."""
        block = job_block("test")
        assert "tests_dynamodb" not in block
        assert "hosted" not in block and "boto3" not in block
        assert re.search(r'pip install -e "\.\[dev\]"', block)

    def test_ac22_the_default_pytest_run_stays_on_the_offline_tree(self) -> None:
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert 'testpaths = ["tests"]' in pyproject

    def test_ac22_there_are_three_blocking_jobs_beside_the_terraform_one(self) -> None:
        text = WORKFLOW.read_text(encoding="utf-8")
        jobs = re.findall(r"^  (\w[\w-]*):\n", text.split("jobs:", 1)[1], flags=re.MULTILINE)
        blocking = [name for name in jobs if "continue-on-error" not in job_block(name)]
        assert {"test", "browser", "dynamodb"} <= set(blocking), blocking
        assert "terraform" in jobs and "terraform" not in blocking

    def test_ac22_the_job_reader_can_see_a_non_blocking_job(self) -> None:
        sample = (
            "jobs:\n"
            "  dynamodb:\n"
            "    runs-on: ubuntu-latest\n"
            "    continue-on-error: true\n"
            "    steps:\n"
            "      - run: python -m pytest tests_dynamodb -k contract\n"
        )
        block = job_block("dynamodb", sample)
        assert "continue-on-error" in block
        assert [narrowing_in(line) for line in pytest_lines(block)] == [["-k"]]
        with pytest.raises(AssertionError):
            job_block("dynamodb", "jobs:\n  test:\n    runs-on: ubuntu-latest\n")
