"""What only a real client can show (R60, R63; the PM's "not testable offline" list).

The contract module holds DynamoDB Local to the double. This module covers
the rest of what needs ``boto3`` installed and something to talk to:

* the entry module's **default** client — ``build_dynamo_client()`` — carries
  the timeouts and the attempt count R63 pins, as botocore understands them;
* that default client, pointed at the loopback endpoint the supported way,
  serves a complete hosted session through ``create_handler`` and canned
  Function URL events, and leaves exactly R57's item behind;
* a real conditional-write failure from botocore becomes the 409, and a real
  AWS-shaped error — whose text names the table — becomes the fixed 503 with
  none of that text in the body or in a log record.

Nothing here is skipped for any reason. If the SDK is missing the tests error.
"""

from __future__ import annotations

import base64
import importlib
import json
import logging
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient

from draftsmith.core.models import Session
from draftsmith.web import dynamo
from draftsmith.web.dynamo import DynamoSessionStore
from draftsmith.web.hosted import create_hosted_app
from draftsmith.web.provider import create_app_from_env
from draftsmith.web.store import InMemorySessionStore
from tests.hosted_helpers import (
    CANDIDATES,
    WALK_READY,
    WALK_STAGES,
    everything_in,
    from_the_app,
    function_url_event,
    recorded_logs,
    walk,
)

from .conftest import DUMMY_ACCESS_KEY_ID, DUMMY_SECRET_ACCESS_KEY, REGION, LocalTable
from .endpoint import is_loopback_host

HOSTING_DIR = Path(__file__).resolve().parent.parent / "hosting"


@pytest.fixture()
def entry(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    """``hosting/lambda_handler.py`` under its archive name, with the logger
    levels it sets put back afterwards."""
    monkeypatch.syspath_prepend(str(HOSTING_DIR))
    module = importlib.import_module("lambda_handler")
    monkeypatch.setattr(module, "_handler", None)
    names = ("draftsmith", "mangum")
    saved = {name: logging.getLogger(name).level for name in names}
    try:
        yield module
    finally:
        for name, level in saved.items():
            logging.getLogger(name).setLevel(level)


@pytest.fixture()
def default_client_environment(monkeypatch: pytest.MonkeyPatch, endpoint: str) -> None:
    """The process environment the default client is built from, made safe:
    dummy credentials, a fixed region, and the service endpoint overridden to
    the loopback one — botocore's own ``AWS_ENDPOINT_URL_DYNAMODB``."""
    for name in ("AWS_PROFILE", "AWS_SESSION_TOKEN", "AWS_ENDPOINT_URL", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", DUMMY_ACCESS_KEY_ID)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", DUMMY_SECRET_ACCESS_KEY)
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    monkeypatch.setenv("AWS_ENDPOINT_URL_DYNAMODB", endpoint)
    monkeypatch.setenv("AWS_IGNORE_CONFIGURED_ENDPOINT_URLS", "false")


def assert_points_at_loopback(client: Any, endpoint: str) -> None:
    """Before any call is made through a client built from the environment."""
    from urllib.parse import urlsplit

    assert client.meta.endpoint_url.rstrip("/") == endpoint
    assert is_loopback_host(urlsplit(client.meta.endpoint_url).hostname or "")


class TestTheDefaultClientR63:
    def test_r63_the_sdk_is_installed_here(self) -> None:
        """The premise of this tree. Not a skip: without it, an error."""
        import boto3
        import botocore

        assert boto3.__version__ and botocore.__version__

    def test_r63_the_default_client_carries_the_pinned_timeouts_and_attempts(
        self, entry: ModuleType, default_client_environment: None
    ) -> None:
        """Connect timeout 2 s, read timeout 3 s, at most 2 attempts in all,
        the first included, in ``standard`` retry mode — read back from the
        client botocore built, not from the module's constants."""
        client = entry.build_dynamo_client()
        config = client.meta.config
        assert config.connect_timeout == 2
        assert config.read_timeout == 3
        assert config.retries == {"total_max_attempts": 2, "mode": "standard"}
        assert client.meta.service_model.service_name == "dynamodb"

    def test_r63_at_most_two_attempts_means_two_including_the_first(
        self, entry: ModuleType, default_client_environment: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``total_max_attempts`` and not ``max_attempts``, shown on the wire:
        pointed at a loopback port where nothing listens, the default client
        tries to connect exactly twice before giving up."""
        import socket

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            dead_port = probe.getsockname()[1]
        monkeypatch.setenv("AWS_ENDPOINT_URL_DYNAMODB", f"http://127.0.0.1:{dead_port}")
        client = entry.build_dynamo_client()
        assert_points_at_loopback(client, f"http://127.0.0.1:{dead_port}")
        attempts: list[str] = []
        client.meta.events.register(
            "before-send.dynamodb.GetItem", lambda **kwargs: attempts.append("sent")
        )
        with pytest.raises(Exception) as caught:
            client.get_item(TableName="t", Key={"session_id": {"S": "s"}}, ConsistentRead=True)
        assert type(caught.value).__name__ == "EndpointConnectionError"
        assert attempts == ["sent", "sent"]

    def test_r63_the_default_client_serves_a_whole_session_through_the_handler(
        self,
        entry: ModuleType,
        default_client_environment: None,
        table: LocalTable,
        endpoint: str,
    ) -> None:
        """``create_handler`` with nothing injected but the environment: its
        own ``boto3`` client, its own store, the adapter, canned events."""
        assert_points_at_loopback(entry.build_dynamo_client(), endpoint)
        handler = entry.create_handler({"DRAFTSMITH_SESSIONS_TABLE": table.name})
        store = handler.app.state.context.store
        assert type(store) is DynamoSessionStore
        assert_points_at_loopback(store._client, endpoint)
        assert type(store._client).__module__.startswith("botocore")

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
        session_id = view["session_id"]
        base = f"/api/sessions/{session_id}"
        answers = ("na\u00efve \U0001f600 search", "a few hundred users", "us-east-1")
        for text in answers:
            view = json.loads(send("POST", f"{base}/messages", {"message": text})["body"])
        assert view["stage"] == "SELECTION"
        view = json.loads(send("POST", f"{base}/select", {"candidate_id": CANDIDATES[0]})["body"])
        assert view["stage"] == "COMPLETE" and view["deliverables_ready"] is False
        assert json.loads(send("POST", f"{base}/deliverables")["body"])["deliverables_ready"]
        archive = send("GET", f"{base}/deliverables/terraform.zip")
        assert archive["isBase64Encoded"] is True
        assert base64.b64decode(archive["body"])[:2] == b"PK"

        item = table.raw(session_id)
        assert item is not None
        assert {name: next(iter(value)) for name, value in item.items()} == {
            "session_id": "S",
            "payload": "S",
            "version": "N",
            "expires_at": "N",
            "deliverables_generated": "BOOL",
        }
        assert item["version"] == {"N": "6"}
        assert item["deliverables_generated"] == {"BOOL": True}
        stored = Session.model_validate_json(item["payload"]["S"])
        assert [turn.content for turn in stored.transcript if turn.role == "user"] == list(answers)
        assert table.count() == 1


class RealClock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def app_over(table: LocalTable, clock: Any = None) -> Any:
    store = (
        DynamoSessionStore(table.client, table.name)
        if clock is None
        else DynamoSessionStore(table.client, table.name, clock=clock)
    )
    return create_hosted_app(store)


class TestTheApiOnARealBackend:
    def test_ac18_a_fresh_app_per_request_and_downloads_equal_localhost_modes(
        self, table: LocalTable
    ) -> None:
        completed = walk(lambda: TestClient(app_over(table)))
        assert completed.stages == WALK_STAGES
        assert completed.ready == WALK_READY
        localhost = TestClient(create_app_from_env({}, InMemorySessionStore()))
        assert completed.downloads == walk(lambda: localhost).downloads

    def test_ac19_a_real_conditional_failure_is_the_409(self, table: LocalTable) -> None:
        """botocore's own ``ClientError`` for a failed condition, classified
        by the store from its shape."""
        from tests.dynamo_double import InterleavingClient

        first = TestClient(app_over(table))
        session_id = first.post("/api/sessions").json()["session_id"]
        messages = f"/api/sessions/{session_id}/messages"
        racing_store = DynamoSessionStore(
            InterleavingClient(
                table.client,
                before_update=lambda: first.post(messages, json={"message": "first answer"}),
            ),
            table.name,
        )
        second = TestClient(create_hosted_app(racing_store))
        lost = second.post(messages, json={"message": "second answer"})
        assert lost.status_code == 409
        assert lost.json()["error"]["code"] == "session_conflict"
        item = table.raw(session_id)
        assert item is not None
        stored = Session.model_validate_json(item["payload"]["S"])
        assert [turn.content for turn in stored.transcript if turn.role == "user"] == [
            "first answer"
        ]
        assert second.post(messages, json={"message": "second answer"}).status_code == 200

    def test_ac20_an_expired_item_is_a_404_though_dynamodb_local_still_holds_it(
        self, table: LocalTable
    ) -> None:
        import time

        clock = RealClock(time.time())
        http = TestClient(app_over(table, clock))
        session_id = http.post("/api/sessions").json()["session_id"]
        assert http.get(f"/api/sessions/{session_id}").status_code == 200
        item = table.raw(session_id)
        assert item is not None
        clock.now = float(item["expires_at"]["N"])
        expired = http.get(f"/api/sessions/{session_id}")
        assert expired.status_code == 404
        assert expired.json()["error"]["code"] == "unknown_session"
        assert table.raw(session_id) == item

    def test_ac21_a_real_aws_error_is_the_fixed_503_and_its_text_reaches_nothing(
        self, dynamodb: Any
    ) -> None:
        """A table that does not exist. botocore raises a ``ClientError``
        whose message is the service's own sentence; the premise check reads
        that sentence, and then the response and the log are searched for it."""
        missing = "draftsmith-contract-table-that-was-never-created"
        with pytest.raises(Exception) as caught:
            dynamodb.get_item(
                TableName=missing, Key={"session_id": {"S": "s"}}, ConsistentRead=True
            )
        service_text = caught.value.response["Error"]["Message"]  # type: ignore[attr-defined]
        assert caught.value.response["Error"]["Code"] == "ResourceNotFoundException"  # type: ignore[attr-defined]
        assert service_text and service_text in str(caught.value)

        http = TestClient(create_hosted_app(DynamoSessionStore(dynamodb, missing)))
        with recorded_logs(logging.INFO) as records:
            read = http.get("/api/sessions/00000000-0000-4000-8000-000000000000")
            write = http.post("/api/sessions")
        for response in (read, write):
            assert response.status_code == 503
            assert response.json() == {
                "error": {
                    "code": "store_unavailable",
                    "message": "the session store is unavailable; try again shortly",
                    "retryable": True,
                }
            }
            assert service_text not in response.text and missing not in response.text
        ours = [record for record in from_the_app(records) if record.name.startswith("draftsmith")]
        assert [record.getMessage() for record in ours] == [dynamo.STORE_FAILURE_LOG] * 2
        for record in ours:
            printed = everything_in(record)
            assert service_text not in printed and missing not in printed

    def test_r61_this_tree_is_not_running_against_the_double(self, table: LocalTable) -> None:
        assert type(table.client).__module__.startswith("botocore")
        assert "tests.dynamo_double" not in type(table.client).__module__
        assert "boto3" in sys.modules
