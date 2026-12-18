"""R65 (AC24): nothing a visitor types reaches a log.

The hosted demo has no access log on purpose, and the only records it writes
are three fixed lines. This file drives a handler built by ``create_handler``
— which is what fixes the log level — with Function URL events, so no HTTP
test client is involved and **every** record that reaches the root logger is
examined, whoever emitted it.

The capture is made able to see what it is looking for. The root logger is
lowered to INFO for the duration: at its default (WARNING) it would hide the
adapter's per-request INFO line all by itself, and "nothing was logged" would
be true without ``configure_logging()`` having done anything. The premise
checks then show each absence is earned: the marker *is* in ``str()`` of the
injected exception; the adapter *does* log the path and the session id when
its logger is put back to INFO; and an app without the containment layer
*does* hand the exception, message and all, to the adapter's logger.

The two residuals R65 states — an exception after a response has started, and
one raised by the adapter outside the app — are not asserted either way.
"""

from __future__ import annotations

import ast
import json
import logging
import re
from collections.abc import Iterator
from types import ModuleType
from typing import Any

import pytest
from mangum import Mangum

from draftsmith import adapters
from draftsmith.web import dynamo, hosted
from draftsmith.web.provider import create_app_from_env
from draftsmith.web.store import InMemorySessionStore

from .dynamo_double import (
    TABLE_NAME,
    DoubleClientError,
    InMemoryDynamoClient,
    ScriptedFailureClient,
    always,
    only,
)
from .hosted_helpers import (
    ANSWERS,
    CANDIDATES,
    DELIVERABLES,
    HOSTED_ENVIRON,
    HOSTING_DIR,
    PACKAGE,
    decoded_body,
    double,  # noqa: F401 - a fixture
    entry_module,
    everything_in,
    function_url_event,
    recorded_logs,
)

MARKER = "zq-6c2f-visitor-typed-this"


@pytest.fixture()
def entry(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    yield from entry_module(monkeypatch)


def send(handler: Any, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"content-type": "application/json", "x-zq-header": "zq-header-value-91"}
    return handler(function_url_event(method, path, body=body, headers=headers), None)


def full_session(handler: Any) -> str:
    """Create, three answers (the first is the marker), select, generate,
    three downloads, a final read, the page and a static file."""
    created = send(handler, "POST", "/api/sessions")
    assert created["statusCode"] == 201
    session_id = str(json.loads(created["body"])["session_id"])
    base = f"/api/sessions/{session_id}"
    for text in (MARKER, *ANSWERS[1:]):
        assert send(handler, "POST", f"{base}/messages", {"message": text})["statusCode"] == 200
    selected = send(handler, "POST", f"{base}/select", {"candidate_id": CANDIDATES[0]})
    assert selected["statusCode"] == 200
    assert send(handler, "POST", f"{base}/deliverables")["statusCode"] == 200
    for name in DELIVERABLES:
        assert send(handler, "GET", f"{base}/deliverables/{name}")["statusCode"] == 200
    final = send(handler, "GET", base)
    assert MARKER in final["body"], "premise: the marker really was the visitor's answer"
    assert send(handler, "GET", "/")["statusCode"] == 200
    assert send(handler, "GET", "/static/app.js")["statusCode"] == 200
    return session_id


def assert_nothing_of_the_visitor(records: list[logging.LogRecord], session_id: str) -> None:
    for record in records:
        printed = everything_in(record)
        assert MARKER not in printed, record.name
        assert session_id not in printed, record.name
        assert "/api/sessions" not in printed, record.name
        assert "zq-header-value-91" not in printed, record.name
        assert "203.0.113.7" not in printed, record.name


class TestSuccessPathLogsNothingAC24:
    def test_ac24_a_full_session_produces_zero_records(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        handler = entry.create_handler(HOSTED_ENVIRON, double)
        with recorded_logs(logging.INFO) as records:
            session_id = full_session(handler)
        assert records == [], [everything_in(record) for record in records]
        assert session_id in double.items

    def test_ac24_premise_with_the_adapters_logger_at_info_it_logs_path_and_session_id(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """The premise check AC24 names. Same handler, same capture, one
        change: the ``mangum`` logger put back to INFO. Now there is a record
        per request and it carries the request path, session id included — so
        the silence above is ``configure_logging()`` at work, and the capture
        would have seen a leak."""
        handler = entry.create_handler(HOSTED_ENVIRON, double)
        logging.getLogger("mangum").setLevel(logging.INFO)
        with recorded_logs(logging.INFO) as records:
            session_id = full_session(handler)
        assert len(records) == 12, "one line per request"
        assert {record.name for record in records} == {"mangum.http"}
        printed = "\n".join(everything_in(record) for record in records)
        assert session_id in printed
        assert f"/api/sessions/{session_id}/messages" in printed
        with pytest.raises(AssertionError):
            assert_nothing_of_the_visitor(records, session_id)

    def test_ac24_premise_the_root_logger_alone_would_have_hidden_that_line(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """Why the capture lowers the root level. With ``mangum`` left unset
        and the root at its default, the INFO line is dropped by inheritance:
        a capture at the default level cannot tell a configured logger from a
        lucky one."""
        handler = entry.create_handler(HOSTED_ENVIRON, double)
        logging.getLogger("mangum").setLevel(logging.NOTSET)
        with recorded_logs(logging.WARNING) as quiet:
            send(handler, "GET", "/")
        with recorded_logs(logging.INFO) as loud:
            send(handler, "GET", "/")
        assert quiet == []
        assert [record.name for record in loud] == ["mangum.http"]

    @pytest.mark.parametrize(
        ("method", "path", "payload", "status"),
        [
            ("GET", "/api/sessions/00000000-0000-4000-8000-000000000000", None, 404),
            ("GET", "/api/sessions/" + "k" * 2049, None, 404),
            ("GET", "/nope/" + MARKER, None, 404),
            ("GET", "/static/../api/sessions/" + MARKER, None, 404),
            ("DELETE", "/api/sessions", None, 405),
            ("POST", "/api/sessions/" + MARKER + "/messages", {"message": MARKER}, 404),
            ("POST", "/api/sessions/x/messages", {"message": 5, MARKER: MARKER}, 422),
            ("POST", "/api/sessions/x/messages", {"message": MARKER * 2000}, 413),
            ("POST", "/api/sessions/x/select", {"candidate_id": MARKER}, 404),
        ],
        ids=["unknown", "impossible-id", "no-route", "traversal", "method", "unknown-post",
             "invalid", "too-large", "select"],
    )
    def test_ac24_a_refused_request_produces_zero_records(
        self,
        entry: ModuleType,
        double: InMemoryDynamoClient,  # noqa: F811
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        status: int,
    ) -> None:
        """Every 4xx a visitor can provoke at will. None of them is logged, so
        none of them is a way to write to the log."""
        handler = entry.create_handler(HOSTED_ENVIRON, double)
        with recorded_logs(logging.INFO) as records:
            result = send(handler, method, path, payload)
        assert result["statusCode"] == status
        assert records == []

    def test_ac24_a_stage_conflict_produces_zero_records(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        handler = entry.create_handler(HOSTED_ENVIRON, double)
        session_id = full_session(handler)
        with recorded_logs(logging.INFO) as records:
            late = send(
                handler, "POST", f"/api/sessions/{session_id}/messages", {"message": MARKER}
            )
        assert late["statusCode"] == 409
        assert records == []


class TestStoreFailureLogsOneFixedLineAC24:
    def test_ac24_a_forced_store_failure_logs_the_fixed_line_once_per_failed_call(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        session_id = full_session(entry.create_handler(HOSTED_ENVIRON, double))
        failure = DoubleClientError(
            "AccessDeniedException", f"not authorized on table/{TABLE_NAME} {MARKER}"
        )
        assert MARKER in str(failure)
        failing = ScriptedFailureClient(double, always(failure))
        handler = entry.create_handler(HOSTED_ENVIRON, failing)
        with recorded_logs(logging.INFO) as records:
            read = send(handler, "GET", f"/api/sessions/{session_id}")
            write = send(handler, "POST", "/api/sessions")
        assert (read["statusCode"], write["statusCode"]) == (503, 503)
        assert len(failing.failures) == 2
        assert [(record.name, record.levelname, record.getMessage()) for record in records] == [
            ("draftsmith.web.dynamo", "WARNING", dynamo.STORE_FAILURE_LOG)
        ] * 2
        assert all(not record.args and record.exc_info is None for record in records)
        assert_nothing_of_the_visitor(records, session_id)
        assert all(TABLE_NAME not in everything_in(record) for record in records)

    def test_ac24_two_failed_calls_in_one_request_are_two_lines(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """Create: the reservation succeeds, the commit fails, and so does the
        cleanup — two failed client calls, two records, one request."""
        failing = ScriptedFailureClient(
            double,
            lambda operation, index: DoubleClientError("ThrottlingException", MARKER)
            if index >= 1
            else None,
        )
        handler = entry.create_handler(HOSTED_ENVIRON, failing)
        with recorded_logs(logging.INFO) as records:
            result = send(handler, "POST", "/api/sessions")
        assert result["statusCode"] == 503
        assert failing.failures == ["update_item", "delete_item"]
        assert [record.getMessage() for record in records] == [dynamo.STORE_FAILURE_LOG] * 2

    def test_ac24_an_invalid_stored_item_logs_its_own_fixed_line(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        handler = entry.create_handler(HOSTED_ENVIRON, double)
        session_id = full_session(handler)
        double.items[session_id]["payload"] = {"S": json.dumps({"corrupt": MARKER})}
        with recorded_logs(logging.INFO) as records:
            result = send(handler, "GET", f"/api/sessions/{session_id}")
        assert result["statusCode"] == 404
        assert [(record.levelname, record.getMessage()) for record in records] == [
            ("WARNING", dynamo.INVALID_ITEM_LOG)
        ]
        assert_nothing_of_the_visitor(records, session_id)


def explode_with(message: str, kind: type[Exception] = RuntimeError) -> Any:
    def raiser(*args: Any, **kwargs: Any) -> Any:
        raise kind(message)

    return raiser


class TestUnexpectedExceptionAC24:
    def crash(self, handler: Any, session_id: str, kind: type[Exception] = RuntimeError) -> Any:
        path = f"/api/sessions/{session_id}/messages"
        message = f"boom: answer={MARKER} session={session_id} path={path}"
        failure = kind(message)
        assert MARKER in str(failure) and session_id in str(failure), "premise"
        handler.app.state.context.engine.submit_message = explode_with(message, kind)
        return send(handler, "POST", path, {"message": MARKER})

    def test_ac24_an_escaped_exception_is_one_sanitized_record_and_a_bare_500(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        handler = entry.create_handler(HOSTED_ENVIRON, double)
        session_id = full_session(handler)
        fresh = json.loads(send(handler, "POST", "/api/sessions")["body"])["session_id"]
        with recorded_logs(logging.INFO) as records:
            result = self.crash(handler, fresh)
        assert result["statusCode"] == 500
        assert json.loads(result["body"]) == {
            "error": {"code": "internal_error", "message": "internal error", "retryable": False}
        }
        assert result["headers"]["cache-control"] == "no-store"
        assert len(records) == 1, [everything_in(record) for record in records]
        (record,) = records
        assert (record.name, record.levelname) == ("draftsmith.web.hosted", "ERROR")
        assert record.msg == hosted.UNHANDLED_LOG
        assert record.exc_info is None and record.exc_text is None and record.stack_info is None
        status, name, locations = record.args  # type: ignore[misc]
        assert (status, name) == (500, "RuntimeError")
        assert all(isinstance(argument, int | str) for argument in record.args)  # type: ignore[union-attr]
        assert_nothing_of_the_visitor(records, fresh)
        assert_nothing_of_the_visitor(records, session_id)
        assert "boom" not in everything_in(record)
        # What it does say: where, as file:line in function, innermost first.
        frames = str(locations).split("; ")
        assert 1 <= len(frames) <= 6
        for frame in frames:
            assert re.fullmatch(r"[\w.\-]+/[\w.\-]+\.py:\d+ in [\w<>]+", frame), frame
        assert frames[0].endswith(" in raiser")
        assert "\n" not in record.getMessage()

    def test_ac24_the_exception_is_not_handed_on_to_the_adapter(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        handler = entry.create_handler(HOSTED_ENVIRON, double)
        session_id = json.loads(send(handler, "POST", "/api/sessions")["body"])["session_id"]
        with recorded_logs(logging.DEBUG) as records:
            self.crash(handler, session_id)
        assert [record.name for record in records if record.name.startswith("mangum")] == []

    def test_ac24_premise_without_the_containment_layer_the_adapter_logs_the_message(
        self, entry: ModuleType
    ) -> None:
        """What the containment layer is for, shown on an app that lacks it.
        A localhost app re-raises after answering 500 (v1 behaviour); behind
        the same adapter, with the same log levels, the adapter's own logger
        prints the traceback — marker, session id and path included. So the
        single clean record above is not the capture being blind to
        exceptions."""
        entry.configure_logging()
        handler = Mangum(create_app_from_env({}, InMemorySessionStore()), lifespan="off")
        session_id = json.loads(send(handler, "POST", "/api/sessions")["body"])["session_id"]
        with recorded_logs(logging.INFO) as records:
            result = self.crash(handler, session_id)
        assert result["statusCode"] == 500
        assert [record.name for record in records] == ["mangum.http"]
        printed = everything_in(records[0])
        assert MARKER in printed and session_id in printed and "/api/sessions" in printed
        with pytest.raises(AssertionError):
            assert_nothing_of_the_visitor(records, session_id)

    @pytest.mark.parametrize(
        ("kind_name", "logged_as"),
        [
            ("ValueError", "ValueError"),
            ("CustomFailureError", "CustomFailureError"),
            ("ThrottlingException", "ThrottlingException"),
            ("AKIAIOSFODNN7EXAMPLE", "UnclassifiedError"),
            ("AKIAIOSFODNN7EXAMPLEError", "UnclassifiedError"),
            ("Visitor_Typed_This", "UnclassifiedError"),
            ("zq6c2fError", "UnclassifiedError"),
            ("Oops", "UnclassifiedError"),
        ],
    )
    def test_ac24_the_class_name_is_logged_only_if_it_looks_like_one(
        self,
        entry: ModuleType,
        double: InMemoryDynamoClient,  # noqa: F811
        kind_name: str,
        logged_as: str,
    ) -> None:
        kind = type(kind_name, (Exception,), {})
        handler = entry.create_handler(HOSTED_ENVIRON, double)
        session_id = json.loads(send(handler, "POST", "/api/sessions")["body"])["session_id"]
        with recorded_logs(logging.INFO) as records:
            result = self.crash(handler, session_id, kind)
        assert result["statusCode"] == 500
        (record,) = records
        assert record.args[1] == logged_as  # type: ignore[index]
        if logged_as == "UnclassifiedError":
            assert kind_name not in everything_in(record)

    def test_ac24_neither_str_nor_repr_nor_args_of_the_exception_is_read(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        touched: list[str] = []

        class WatchedError(Exception):
            def __str__(self) -> str:
                touched.append("str")
                return MARKER

            def __repr__(self) -> str:
                touched.append("repr")
                return MARKER

        handler = entry.create_handler(HOSTED_ENVIRON, double)
        session_id = json.loads(send(handler, "POST", "/api/sessions")["body"])["session_id"]

        def raiser(*args: Any, **kwargs: Any) -> Any:
            raise WatchedError(MARKER)

        handler.app.state.context.engine.submit_message = raiser
        with recorded_logs(logging.INFO) as records:
            result = send(
                handler, "POST", f"/api/sessions/{session_id}/messages", {"message": "x"}
            )
            printed = [everything_in(record) for record in records]
        assert result["statusCode"] == 500
        assert touched == []
        assert len(records) == 1 and MARKER not in printed[0]

    def test_ac24_a_crash_in_a_download_and_in_the_page_is_contained_too(
        self, entry: ModuleType, double: InMemoryDynamoClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
    ) -> None:
        from draftsmith.web import api

        handler = entry.create_handler(HOSTED_ENVIRON, double)
        session_id = full_session(handler)
        monkeypatch.setattr(api, "build_bundle", explode_with(f"render failed {MARKER}"))
        with recorded_logs(logging.INFO) as records:
            download = send(
                handler, "GET", f"/api/sessions/{session_id}/deliverables/terraform.zip"
            )
            generate = send(handler, "POST", f"/api/sessions/{session_id}/deliverables")
        assert (download["statusCode"], generate["statusCode"]) == (500, 500)
        assert [record.name for record in records] == ["draftsmith.web.hosted"] * 2
        assert_nothing_of_the_visitor(records, session_id)
        assert b"internal_error" in decoded_body(download)


# --- The class-name guard, held to the adapters' -------------------------------------------------

#: One shared list. It includes v1's BUG-9 cases: identifiers that are
#: credentials, with and without a class-name suffix appended.
NAMES = [
    "ValueError",
    "KeyError",
    "RuntimeError",
    "TimeoutError",
    "ClientError",
    "ThrottlingException",
    "ConditionalCheckFailedException",
    "ProvisionedThroughputExceededException",
    "ReadTimeoutError",
    "EndpointConnectionError",
    "HTTPError",
    "JSONDecodeError",
    "SSLError",
    "Error",
    "Exception",
    "E",
    "error",
    "valueError",
    "Value_Error",
    "ValueErrorX",
    "Oops",
    "AKIAIOSFODNN7EXAMPLE",
    "ASIAIOSFODNN7EXAMPLE",
    "AKIAIOSFODNN7EXAMPLEError",
    "ASIAIOSFODNN7EXAMPLEException",
    "FwoGZXIvYXdzEBYaDEXAMPLESESSIONTOKEN",
    "FwoGZXIvYXdzEBYaDEXAMPLESESSIONTOKENError",
    "wJalrXUtnFEMIK7MDENGbPxRfiCYEXAMPLEKEYError",
    "SkAntApi03AAAAAAAAAAAAAAAAAAAAError",
    "A1B2C3D4Error",
    "ABCDEFGHError",
    "ABCDEFGError",
    "X" * 33 + "Error",
    "X" + "x" * 32 + "Error",
    "X" + "x" * 33 + "Error",
    "Bearer eyJhbGciOiJIUzI1NiJ9Error",
    "Value Error",
    "Value\nError",
    "ValueError\n",
    "Valu\u00e9Error",
    "\u0412alueError",
    "",
    "_Error",
    "9Error",
]


class TestClassNameGuardAC24:
    @pytest.mark.parametrize("name", NAMES)
    def test_ac24_the_hosted_guard_and_the_adapters_guard_agree(self, name: str) -> None:
        """``web`` modules may not import ``draftsmith.adapters``, so the
        hosted guard is a second copy. Two copies drift; this holds them to
        one verdict, name by name."""
        failure = type(name, (Exception,), {})()
        accepted_by_hosted = hosted.safe_exception_name(failure) == name
        accepted_by_adapters = adapters.safe_class_name(failure) == name
        assert accepted_by_hosted is accepted_by_adapters, name
        if not accepted_by_hosted:
            assert hosted.safe_exception_name(failure) == hosted.FALLBACK_EXCEPTION_NAME
            assert hosted.FALLBACK_EXCEPTION_NAME == "UnclassifiedError"

    def test_ac24_the_shared_list_exercises_both_verdicts(self) -> None:
        verdicts = {
            name: hosted.safe_exception_name(type(name, (Exception,), {})()) == name
            for name in NAMES
        }
        accepted = {name for name, verdict in verdicts.items() if verdict}
        assert {"ValueError", "ThrottlingException", "ReadTimeoutError"} <= accepted
        refused = set(NAMES) - accepted
        assert {
            "AKIAIOSFODNN7EXAMPLE",
            "AKIAIOSFODNN7EXAMPLEError",
            "ASIAIOSFODNN7EXAMPLEException",
            "FwoGZXIvYXdzEBYaDEXAMPLESESSIONTOKENError",
            "Oops",
            "Value Error",
            "ValueError\n",
        } <= refused
        assert len(accepted) >= 10 and len(refused) >= 20

    def test_ac24_the_two_patterns_are_separate_objects_in_separate_modules(self) -> None:
        """If one module imported the other's pattern the agreement above
        would be a tautology — and the import would break R69."""
        tree = ast.parse((PACKAGE / "web" / "hosted.py").read_text(encoding="utf-8"))
        imported = {
            node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
        }
        assert not any((name or "").startswith("draftsmith.adapters") for name in imported)
        assert hosted._EXCEPTION_NAME is not adapters._CLASS_NAME


class TestFrameLocations:
    def test_r65_locations_are_file_line_function_innermost_first_and_capped(self) -> None:
        def level(depth: int) -> None:
            secret_local = MARKER  # noqa: F841 - must not be read by frame_locations
            if depth == 0:
                raise ValueError(MARKER)
            level(depth - 1)

        try:
            level(10)
        except ValueError as error:
            text = hosted.frame_locations(error.__traceback__)
        frames = text.split("; ")
        assert len(frames) == hosted.MAX_LOGGED_FRAMES == 6
        assert all(frame.endswith(" in level") for frame in frames)
        assert all(frame.startswith("tests/test_r65_hosted_logging.py:") for frame in frames)
        assert MARKER not in text and "secret_local" not in text
        assert hosted.frame_locations(None) == "an unknown location"


# --- "Exactly three log statements" ------------------------------------------------------------------

LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log", "fatal"}


def log_calls(source: str) -> list[tuple[str, str]]:
    """Every ``<something>.<level>(first, ...)`` call whose receiver is a
    logger or the logging module: ``(level, source of the first argument)``."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        receiver = node.func.value
        receiver_name = (
            receiver.id
            if isinstance(receiver, ast.Name)
            else receiver.attr
            if isinstance(receiver, ast.Attribute)
            else ""
        )
        is_logger = receiver_name in {"logger", "logging", "log", "_logger", "LOGGER"} or (
            isinstance(receiver, ast.Call)
            and isinstance(receiver.func, ast.Attribute)
            and receiver.func.attr == "getLogger"
        )
        if is_logger and node.func.attr in LOG_METHODS:
            first = ast.unparse(node.args[0]) if node.args else ""
            found.append((node.func.attr, first))
    return found


class TestTheThreeLogStatementsR65:
    def test_r65_the_application_has_exactly_three_log_statements(self) -> None:
        statements: dict[str, list[tuple[str, str]]] = {}
        for path in sorted([*(PACKAGE / "web").rglob("*.py"), *HOSTING_DIR.rglob("*.py")]):
            calls = log_calls(path.read_text(encoding="utf-8"))
            if calls:
                statements[path.name] = sorted(calls)
        assert statements == {
            "dynamo.py": [("warning", "INVALID_ITEM_LOG"), ("warning", "STORE_FAILURE_LOG")],
            "hosted.py": [("error", "UNHANDLED_LOG")],
        }

    def test_r65_the_scan_can_see_other_log_statements(self) -> None:
        sample = (
            "import logging\n"
            "logger = logging.getLogger(__name__)\n"
            "def f(request, exc):\n"
            "    logger.info('served %s', request.url.path)\n"
            "    logging.getLogger('x').exception(f'failed: {exc}')\n"
            "    logging.warning(str(exc))\n"
            "    print('not a log call')\n"
        )
        assert log_calls(sample) == [
            ("info", "'served %s'"),
            ("exception", "f'failed: {exc}'"),
            ("warning", "str(exc)"),
        ]

    def test_r65_the_two_store_lines_have_no_variable_part(self) -> None:
        for line in (dynamo.STORE_FAILURE_LOG, dynamo.INVALID_ITEM_LOG):
            assert "%" not in line and "{" not in line
        assert hosted.UNHANDLED_LOG.count("%") == 3

    def test_r65_no_factory_sets_a_logger_level(self) -> None:
        """Levels are process-wide, so only the entry module's
        ``configure_logging()`` may set one."""
        for path in sorted(PACKAGE.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            calls = {
                node.func.attr
                for node in ast.walk(tree)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            }
            forbidden = {"setLevel", "basicConfig", "disable", "addHandler"}
            assert calls & forbidden == set(), path.name

    def test_r65_building_hosted_apps_leaves_logger_levels_alone(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        from .hosted_helpers import hosted_app

        names = ("", "draftsmith", "draftsmith.web", "draftsmith.web.hosted", "mangum")
        before = {name: logging.getLogger(name).level for name in names}
        hosted_app(double)
        hosted_app(ScriptedFailureClient(double, only({"get_item"}, RuntimeError())))
        assert {name: logging.getLogger(name).level for name in names} == before
