"""Shared builders for the increment-6 tests (R47-R69, AC16-AC26).

Everything here is offline. The DynamoDB client is the in-repo double, the
model is the built-in demo client (hosted mode has no other), requests go
through ``TestClient``, through a raw ASGI scope when the path must arrive
un-normalised, or through the Lambda entry module as canned Function URL
events.
"""

from __future__ import annotations

import asyncio
import base64
import importlib
import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import unquote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from draftsmith.web.app import CONTENT_SECURITY_POLICY
from draftsmith.web.dynamo import DynamoSessionStore
from draftsmith.web.hosted import create_hosted_app

from .dynamo_double import TABLE_NAME, InMemoryDynamoClient

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGE = REPO_ROOT / "draftsmith"
STATIC_DIR = PACKAGE / "web" / "static"
HOSTING_DIR = REPO_ROOT / "hosting"

#: The environment a hosted entry point starts in: one key (R76).
HOSTED_ENVIRON = {"DRAFTSMITH_SESSIONS_TABLE": TABLE_NAME}

#: The answers a visitor gives the demo model. It asks exactly three questions.
ANSWERS = ("a document search API", "a few hundred users", "us-east-1")

#: The two approaches the demo model always offers, in order.
CANDIDATES = ("three-tier", "serverless")

DELIVERABLES = ("architecture.md", "cost-estimate.md", "terraform.zip")

#: R51's fixed headers, and the two cache policies, written out again here —
#: a test that imported them from the code under test would follow a typo.
HOSTED_FIXED_HEADERS = {
    "content-security-policy": CONTENT_SECURITY_POLICY,
    "x-content-type-options": "nosniff",
    "strict-transport-security": "max-age=31536000",
    "x-robots-tag": "noindex, nofollow",
}
STATIC_CACHE = "public, max-age=300, s-maxage=86400"
NO_STORE = "no-store"
HOSTED_ONLY_HEADERS = ("cache-control", "strict-transport-security", "x-robots-tag")

HOSTED_SENTENCE = (
    "Public demo &mdash; built-in sample model, no login. "
    "Do not enter confidential information; what you type is stored temporarily."
)
LOCALHOST_SENTENCE = "Localhost demo &mdash; no authentication. Do not expose this port."
HOSTED_ELEMENT = f'<p class="posture">{HOSTED_SENTENCE}</p>'
LOCALHOST_ELEMENT = f'<p class="posture">{LOCALHOST_SENTENCE}</p>'

#: Wall-clock "now" for stores built here; whole seconds unless a test says so.
NOW = 1_800_000_000.0


class Clock:
    """A hand-set wall clock."""

    def __init__(self, now: float = NOW) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def store_over(
    client: Any, *, clock: Clock | None = None, ttl_seconds: int = 3600
) -> DynamoSessionStore:
    return DynamoSessionStore(
        client, TABLE_NAME, ttl_seconds=ttl_seconds, clock=clock if clock is not None else Clock()
    )


def hosted_app(client: Any, *, clock: Clock | None = None, **kwargs: Any) -> FastAPI:
    """A hosted app over ``DynamoSessionStore`` over ``client``."""
    return create_hosted_app(store_over(client, clock=clock), **kwargs)


def hosted_http(
    client: Any, *, clock: Clock | None = None, raise_server_exceptions: bool = True
) -> TestClient:
    """A ``TestClient`` over a freshly built hosted app."""
    return TestClient(
        hosted_app(client, clock=clock), raise_server_exceptions=raise_server_exceptions
    )


@pytest.fixture()
def double() -> Iterator[InMemoryDynamoClient]:
    """The faithful double; the test fails if it was ever asked for something
    outside R58, however the store reported that (R60 would make it a 503)."""
    client = InMemoryDynamoClient()
    yield client
    assert client.unmodelled == [], client.unmodelled


# --- Driving a session -----------------------------------------------------------


@dataclass
class Walk:
    """What a complete session produced."""

    session_id: str
    stages: list[str] = field(default_factory=list)
    ready: list[bool] = field(default_factory=list)
    downloads: dict[str, bytes] = field(default_factory=dict)
    final: dict[str, Any] = field(default_factory=dict)


def create_session(http: TestClient) -> dict[str, Any]:
    response = http.post("/api/sessions")
    assert response.status_code == 201, response.text
    view: dict[str, Any] = response.json()
    return view


def answer(http: TestClient, session_id: str, text: str) -> dict[str, Any]:
    response = http.post(f"/api/sessions/{session_id}/messages", json={"message": text})
    assert response.status_code == 200, response.text
    view: dict[str, Any] = response.json()
    return view


def to_selection(http: TestClient, answers: tuple[str, ...] = ANSWERS) -> dict[str, Any]:
    view = create_session(http)
    for text in answers:
        view = answer(http, view["session_id"], text)
    assert view["stage"] == "SELECTION", view["stage"]
    return view


def to_complete(
    http: TestClient, *, candidate: str = CANDIDATES[0], answers: tuple[str, ...] = ANSWERS
) -> dict[str, Any]:
    view = to_selection(http, answers)
    response = http.post(
        f"/api/sessions/{view['session_id']}/select", json={"candidate_id": candidate}
    )
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["stage"] == "COMPLETE", view["stage"]
    return view


def to_generated(http: TestClient, *, candidate: str = CANDIDATES[0]) -> dict[str, Any]:
    view = to_complete(http, candidate=candidate)
    response = http.post(f"/api/sessions/{view['session_id']}/deliverables")
    assert response.status_code == 200, response.text
    view = response.json()
    return view


def walk(
    http_for_request: Any,
    *,
    candidate: str = CANDIDATES[0],
    answers: tuple[str, ...] = ANSWERS,
) -> Walk:
    """A complete session: create, answers, select, generate, three downloads, GET.

    ``http_for_request`` is called before **every** request and returns the
    client to send it with — the same one each time, or a client over a
    freshly built app (AC18).
    """
    created = http_for_request().post("/api/sessions")
    assert created.status_code == 201, created.text
    view = created.json()
    result = Walk(session_id=view["session_id"])
    base = f"/api/sessions/{result.session_id}"

    def note(response: Any, expected_status: int = 200) -> None:
        assert response.status_code == expected_status, response.text
        body = response.json()
        result.stages.append(body["stage"])
        result.ready.append(body["deliverables_ready"])

    note(created, 201)
    for text in answers:
        note(http_for_request().post(f"{base}/messages", json={"message": text}))
    note(http_for_request().post(f"{base}/select", json={"candidate_id": candidate}))
    note(http_for_request().get(base))
    note(http_for_request().post(f"{base}/deliverables"))
    for name in DELIVERABLES:
        response = http_for_request().get(f"{base}/deliverables/{name}")
        assert response.status_code == 200, response.text
        result.downloads[name] = response.content
    final = http_for_request().get(base)
    note(final)
    result.final = final.json()
    return result


#: The stage after each step of :func:`walk`, and whether deliverables exist.
WALK_STAGES = [
    "INTERVIEW",  # create
    "INTERVIEW",  # first answer
    "INTERVIEW",  # second answer
    "SELECTION",  # third answer
    "COMPLETE",  # select
    "COMPLETE",  # GET
    "COMPLETE",  # generate
    "COMPLETE",  # final GET
]
WALK_READY = [False, False, False, False, False, False, True, True]


# --- Raw ASGI delivery -----------------------------------------------------------


@dataclass
class RawResponse:
    status: int
    headers: list[tuple[str, str]]
    body: bytes

    def header_values(self, name: str) -> list[str]:
        return [value for key, value in self.headers if key == name.lower()]

    def header(self, name: str) -> str | None:
        values = self.header_values(name)
        return values[-1] if values else None

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")


def asgi_request(
    app: Any,
    method: str,
    raw_path: str,
    *,
    headers: Mapping[str, str] | None = None,
    body: bytes = b"",
    path: str | None = None,
) -> RawResponse:
    """One request delivered as an ASGI scope, the path exactly as given.

    ``TestClient`` (httpx) collapses ``..`` segments before anything is sent,
    so a traversal attempt never reaches the app through it. A server does
    not do that: it percent-decodes the path and hands it over. This does the
    same — ``scope["path"]`` is ``unquote(raw_path)`` unless given, and
    ``raw_path`` is the bytes as sent.
    """
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": unquote(raw_path) if path is None else path,
        "raw_path": raw_path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (name.lower().encode("latin-1"), value.encode("latin-1"))
            for name, value in (headers or {}).items()
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }
    messages: list[dict[str, Any]] = []
    pending = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive() -> dict[str, Any]:
        if pending:
            return pending.pop(0)
        # The client stays connected: a real server's receive() blocks here
        # until the peer goes away. Answering "disconnected" at once makes a
        # file response stop before it has sent a byte.
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    # A private loop, closed again: `asyncio.run` would also clear the thread's
    # current loop, which the Lambda adapter looks up on every invocation.
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(app(scope, receive, send))
    finally:
        loop.close()
    start = next(message for message in messages if message["type"] == "http.response.start")
    return RawResponse(
        status=start["status"],
        headers=[
            (name.decode("latin-1").lower(), value.decode("latin-1"))
            for name, value in start.get("headers", [])
        ],
        body=b"".join(
            message.get("body", b"")
            for message in messages
            if message["type"] == "http.response.body"
        ),
    )


# --- The Lambda entry module -------------------------------------------------------


def entry_module(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    """``hosting/lambda_handler.py`` under its one import name (R63).

    ``hosting/`` is not a package, so the module is imported as
    ``lambda_handler`` with that directory on the path — the name it has at
    the root of the deployment archive. Two things it changes process-wide
    are put back afterwards: the cached handler, and the logger levels that
    ``configure_logging()`` sets and never restores.
    """
    monkeypatch.syspath_prepend(str(HOSTING_DIR))
    module = importlib.import_module("lambda_handler")
    assert Path(str(module.__file__)).resolve() == (HOSTING_DIR / "lambda_handler.py").resolve()
    monkeypatch.setattr(module, "_handler", None)
    names = ("draftsmith", "mangum", "mangum.http", "mangum.lifespan")
    saved = {name: logging.getLogger(name).level for name in names}
    try:
        yield module
    finally:
        for name, level in saved.items():
            logging.getLogger(name).setLevel(level)


def function_url_event(
    method: str,
    raw_path: str,
    *,
    body: bytes | None = None,
    base64_body: bool = False,
    headers: Mapping[str, str] | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    """A Lambda Function URL event, payload format 2.0, as the documentation
    shows one. That real events look like this is live-only (AC32)."""
    host = "abcdefghijklmnopqrstuvwxyz012345.lambda-url.us-east-1.on.aws"
    event_headers = {
        "host": host,
        "accept": "*/*",
        "user-agent": "canned-event",
        "x-forwarded-proto": "https",
        "x-forwarded-port": "443",
        "x-forwarded-for": "203.0.113.7",
    }
    event_headers.update({name.lower(): value for name, value in (headers or {}).items()})
    event: dict[str, Any] = {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": raw_path,
        "rawQueryString": "",
        "headers": event_headers,
        "requestContext": {
            "accountId": "anonymous",
            "apiId": host.split(".")[0],
            "domainName": host,
            "domainPrefix": host.split(".")[0],
            "http": {
                "method": method,
                "path": raw_path if path is None else path,
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.7",
                "userAgent": "canned-event",
            },
            "requestId": "00000000-0000-4000-8000-000000000000",
            "routeKey": "$default",
            "stage": "$default",
            "time": "18/Dec/2026:12:00:00 +0000",
            "timeEpoch": 1797595200000,
        },
        "isBase64Encoded": False,
    }
    if body is not None:
        event["isBase64Encoded"] = base64_body
        event["body"] = (
            base64.b64encode(body).decode("ascii") if base64_body else body.decode("utf-8")
        )
    return event


def decoded_body(result: Mapping[str, Any]) -> bytes:
    """The body bytes of a handler result, undoing its base64 flag."""
    body = result.get("body", "")
    if result.get("isBase64Encoded"):
        return base64.b64decode(body)
    return str(body).encode("utf-8")


# --- Log capture -------------------------------------------------------------------


class _Recorder(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=0)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@contextmanager
def recorded_logs(root_level: int = logging.INFO) -> Iterator[list[logging.LogRecord]]:
    """Every record that reaches the root logger while the block runs.

    The root level is lowered to ``root_level`` for the duration. Left at its
    default (WARNING) the root would itself hide an INFO record from any
    logger that has no level of its own, and "nothing was logged" would be
    true for the wrong reason: the capture has to be able to see what
    ``configure_logging()`` is supposed to be suppressing.
    """
    root = logging.getLogger()
    recorder = _Recorder()
    saved = root.level
    root.addHandler(recorder)
    root.setLevel(root_level)
    try:
        yield recorder.records
    finally:
        root.removeHandler(recorder)
        root.setLevel(saved)


#: Loggers that belong to the test's own HTTP client, not to the application:
#: httpx logs every request URL it sends at INFO, and asyncio its selector.
TEST_TRANSPORT_LOGGERS = ("httpx", "httpcore", "asyncio")


def from_the_app(records: list[logging.LogRecord]) -> list[logging.LogRecord]:
    """The records that did not come from the test client itself.

    Only for tests that send requests with ``TestClient``. The Lambda-handler
    tests send events, involve no HTTP client, and filter nothing.
    """
    return [
        record for record in records if not record.name.startswith(TEST_TRANSPORT_LOGGERS)
    ]


def everything_in(record: logging.LogRecord) -> str:
    """All the text a handler could print from a record: the formatted line
    with traceback and stack, plus the raw template, arguments and extras."""
    formatter = logging.Formatter("%(name)s %(levelname)s %(pathname)s %(funcName)s %(message)s")
    return "\n".join(
        [
            formatter.format(record),
            str(record.msg),
            repr(record.args),
            repr({key: value for key, value in vars(record).items() if key != "msg"}),
        ]
    )
