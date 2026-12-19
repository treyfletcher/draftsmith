"""R56-R60 (AC20, AC21): the DynamoDB session store, over the client double.

What is stored (R57), which calls are made (R58), what is refused on the way
back (R59) and what a failure may say (R60). The backend semantics these lean
on are the shared contract's business (``tests/dynamo_contract.py``, run here
over the double and in ``tests_dynamodb/`` over DynamoDB Local); this file is
about the store and about the API on top of it.

The absence checks have their controls beside them: an expired item is shown
still to be in the table, the id one byte inside the key bound is shown to
reach the client, and the marker a failing client carries is shown to be in
the exception before it is shown to be nowhere else.
"""

from __future__ import annotations

import ast
import inspect
import json
import logging
import re
import time
import traceback
from collections.abc import Callable, Mapping
from typing import Any, get_type_hints

import pytest
from fastapi.testclient import TestClient

from draftsmith.core.models import Session, StageId
from draftsmith.llm.client import Message
from draftsmith.web import dynamo
from draftsmith.web.dynamo import DynamoClient, DynamoSessionStore
from draftsmith.web.hosted import create_hosted_app
from draftsmith.web.store import (
    InMemorySessionStore,
    SessionConflictError,
    SessionLimitError,
    SessionRecord,
    SessionStore,
    StoreUnavailableError,
    VersionedSessionStore,
)

from .dynamo_double import (
    TABLE_NAME,
    ConnectTimeoutError,
    DoubleClientError,
    InMemoryDynamoClient,
    ReadTimeoutError,
    ScriptedFailureClient,
    always,
    only,
)
from .hosted_helpers import (
    ANSWERS,
    CANDIDATES,
    NOW,
    PACKAGE,
    Clock,
    answer,
    create_session,
    double,  # noqa: F401 - a fixture
    everything_in,
    from_the_app,
    hosted_http,
    recorded_logs,
    store_over,
    to_complete,
    to_generated,
    to_selection,
    walk,
)
from .web_helpers import error_of

DYNAMO_SOURCE = PACKAGE / "web" / "dynamo.py"

SID = "0b0e7a52-5d0c-4a8e-9f43-2f7a5c1d9e11"
UNKNOWN = "00000000-0000-4000-8000-000000000000"

UNAVAILABLE_BODY = {
    "error": {
        "code": "store_unavailable",
        "message": "the session store is unavailable; try again shortly",
        "retryable": True,
    }
}


def a_session(session_id: str = SID, *answers: str, stage: StageId = StageId.INTERVIEW) -> Session:
    return Session(
        session_id=session_id,
        stage=stage,
        transcript=[Message(role="user", content=text) for text in answers],
    )


def valid_item(**overrides: Any) -> dict[str, Any]:
    """An item exactly as the store writes one for ``SID``, live at ``NOW``,
    with attributes replaced (or, given ``None``, removed)."""
    item: dict[str, Any] = {
        "session_id": {"S": SID},
        "payload": {"S": a_session(SID, "stored").model_dump_json()},
        "version": {"N": "3"},
        "expires_at": {"N": str(int(NOW) + 3600)},
    }
    item.update(overrides)
    return {name: value for name, value in item.items() if value is not None}


# --- R56: the protocol and the store's shape ---------------------------------------------


class TestClientProtocolR56:
    def test_r56_the_protocol_has_exactly_three_methods(self) -> None:
        methods = {
            name
            for name, member in vars(DynamoClient).items()
            if inspect.isfunction(member) and not name.startswith("_")
        }
        assert methods == {"get_item", "update_item", "delete_item"}

    @pytest.mark.parametrize(
        ("method", "required", "optional"),
        [
            ("get_item", ["TableName", "Key", "ConsistentRead"], []),
            (
                "update_item",
                [
                    "TableName",
                    "Key",
                    "UpdateExpression",
                    "ExpressionAttributeNames",
                    "ExpressionAttributeValues",
                ],
                ["ConditionExpression"],
            ),
            ("delete_item", ["TableName", "Key"], []),
        ],
    )
    def test_r56_each_method_lists_its_keyword_only_parameters(
        self, method: str, required: list[str], optional: list[str]
    ) -> None:
        """Amended R56: the methods list their parameters rather than taking
        arbitrary keywords."""
        parameters = dict(inspect.signature(getattr(DynamoClient, method)).parameters)
        parameters.pop("self")
        assert list(parameters) == required + optional
        for name, parameter in parameters.items():
            assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, name
            assert (parameter.default is inspect.Parameter.empty) is (name in required), name

    def test_r56_the_store_constructor_is_the_pinned_one(self) -> None:
        parameters = inspect.signature(DynamoSessionStore.__init__).parameters
        assert list(parameters) == ["self", "client", "table_name", "ttl_seconds", "clock"]
        assert parameters["ttl_seconds"].kind is inspect.Parameter.KEYWORD_ONLY
        assert parameters["ttl_seconds"].default == 3600
        assert parameters["clock"].kind is inspect.Parameter.KEYWORD_ONLY
        assert parameters["clock"].default is time.time
        assert get_type_hints(DynamoSessionStore.__init__)["client"] is DynamoClient

    def test_r56_the_store_satisfies_both_store_protocols(self) -> None:
        store = DynamoSessionStore(InMemoryDynamoClient(), TABLE_NAME)
        assert isinstance(store, VersionedSessionStore)
        for name in ("get", "put", "delete", "purge_expired"):
            assert callable(getattr(store, name)), name
        accepted: SessionStore = store
        assert accepted.purge_expired() == 0
        assert store.table_name == TABLE_NAME and store.ttl_seconds == 3600

    def test_r56_a_negative_ttl_is_refused(self) -> None:
        with pytest.raises(ValueError, match="ttl_seconds"):
            DynamoSessionStore(InMemoryDynamoClient(), TABLE_NAME, ttl_seconds=-1)

    def test_r56_the_module_imports_no_sdk_and_nothing_that_does_io(self) -> None:
        tree = ast.parse(DYNAMO_SOURCE.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
        assert imported == {
            "__future__",
            "logging",
            "time",
            "collections",
            "dataclasses",
            "typing",
            "pydantic",
            "draftsmith",
        }, imported
        called = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        assert called & {"open", "print", "exec", "eval", "__import__", "input"} == set()

    def test_r56_the_import_scan_can_see_an_sdk(self) -> None:
        sample = ast.parse(
            "def f():\n    import botocore.exceptions\n    from boto3 import client\n"
        )
        found = set()
        for node in ast.walk(sample):
            if isinstance(node, ast.Import):
                found.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                found.add((node.module or "").split(".")[0])
        assert found == {"botocore", "boto3"}


# --- R57/R58: the item and the calls -------------------------------------------------------

PUT_REQUEST = {
    "TableName": TABLE_NAME,
    "Key": {"session_id": {"S": SID}},
    "UpdateExpression": "SET #payload = :payload, #expires_at = :expires_at ADD #version :one",
    "ExpressionAttributeNames": {
        "#payload": "payload",
        "#expires_at": "expires_at",
        "#version": "version",
    },
    "ExpressionAttributeValues": {
        ":payload": {"S": a_session(SID, "an answer").model_dump_json()},
        ":expires_at": {"N": "1800003600"},
        ":one": {"N": "1"},
    },
}
MARK_REQUEST = {
    "TableName": TABLE_NAME,
    "Key": {"session_id": {"S": SID}},
    "UpdateExpression": "SET #deliverables_generated = :true",
    "ConditionExpression": "attribute_exists(#session_id)",
    "ExpressionAttributeNames": {
        "#deliverables_generated": "deliverables_generated",
        "#session_id": "session_id",
    },
    "ExpressionAttributeValues": {":true": {"BOOL": True}},
}


def squeezed(expression: str) -> str:
    return " ".join(expression.split())


class TestPinnedRequestsR58:
    def test_r58_the_four_expressions(self) -> None:
        assert squeezed(dynamo.WRITE_UPDATE_EXPRESSION) == (
            "SET #payload = :payload, #expires_at = :expires_at ADD #version :one"
        )
        assert squeezed(dynamo.REPLACE_CONDITION_EXPRESSION) == "#version = :expected"
        assert squeezed(dynamo.MARK_UPDATE_EXPRESSION) == "SET #deliverables_generated = :true"
        assert squeezed(dynamo.MARK_CONDITION_EXPRESSION) == "attribute_exists(#session_id)"

    def test_r57_the_two_names_the_infrastructure_must_agree_with(self) -> None:
        assert dynamo.PARTITION_KEY == "session_id"
        assert dynamo.TTL_ATTRIBUTE == "expires_at"

    def test_r58_get(self) -> None:
        assert dynamo.build_get_request(TABLE_NAME, SID) == {
            "TableName": TABLE_NAME,
            "Key": {"session_id": {"S": SID}},
            "ConsistentRead": True,
        }

    def test_r58_put_has_no_condition_key_at_all(self) -> None:
        request = dynamo.build_put_request(
            TABLE_NAME, a_session(SID, "an answer"), expires_at=1_800_003_600
        )
        assert request == PUT_REQUEST
        assert "ConditionExpression" not in request, "omitted, never sent as None (R56)"

    def test_r58_replace_is_the_same_write_under_the_version_condition(self) -> None:
        request = dynamo.build_replace_request(
            TABLE_NAME, a_session(SID, "an answer"), expires_at=1_800_003_600, expected_version=7
        )
        assert request == {
            **PUT_REQUEST,
            "ConditionExpression": "#version = :expected",
            "ExpressionAttributeValues": {
                **PUT_REQUEST["ExpressionAttributeValues"],  # type: ignore[dict-item]
                ":expected": {"N": "7"},
            },
        }

    def test_r58_mark(self) -> None:
        assert dynamo.build_mark_request(TABLE_NAME, SID) == MARK_REQUEST

    def test_r58_delete(self) -> None:
        assert dynamo.build_delete_request(TABLE_NAME, SID) == {
            "TableName": TABLE_NAME,
            "Key": {"session_id": {"S": SID}},
        }

    def test_r58_the_builders_are_pure(self) -> None:
        session = a_session(SID, "an answer")
        snapshot = session.model_dump_json()
        first = dynamo.build_replace_request(
            TABLE_NAME, session, expires_at=5, expected_version=1
        )
        first["ExpressionAttributeValues"][":payload"]["S"] = "mutated by the caller"
        first["ExpressionAttributeNames"]["#payload"] = "mutated"
        second = dynamo.build_replace_request(
            TABLE_NAME, session, expires_at=5, expected_version=1
        )
        assert second["ExpressionAttributeValues"][":payload"]["S"] == snapshot
        assert second["ExpressionAttributeNames"]["#payload"] == "payload"
        assert session.model_dump_json() == snapshot
        assert dynamo.build_put_request(TABLE_NAME, session, expires_at=5) == (
            dynamo.build_put_request(TABLE_NAME, session, expires_at=5)
        )

    @pytest.mark.parametrize(
        "request_",
        [
            dynamo.build_put_request(TABLE_NAME, a_session(), expires_at=1),
            dynamo.build_replace_request(TABLE_NAME, a_session(), expires_at=1, expected_version=1),
            dynamo.build_mark_request(TABLE_NAME, SID),
        ],
        ids=["put", "replace", "mark"],
    )
    def test_r58_every_name_and_value_goes_through_a_placeholder(
        self, request_: dict[str, Any]
    ) -> None:
        """No attribute name and no value is written into an expression: what
        is left after removing placeholders is keywords and punctuation, and
        the placeholders defined are exactly the ones used."""
        text = request_["UpdateExpression"] + " " + request_.get("ConditionExpression", "")
        assert set(re.findall(r"#\w+", text)) == set(request_["ExpressionAttributeNames"])
        assert set(re.findall(r":\w+", text)) == set(request_["ExpressionAttributeValues"])
        leftover = set(re.sub(r"[#:]\w+", " ", text).replace(",", " ").replace("=", " ").split())
        assert leftover <= {"SET", "ADD", "attribute_exists(", ")"}, leftover

    def test_r58_stored_text_never_becomes_part_of_an_expression(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        hostile = "x REMOVE #payload SET #version = :zero attribute_not_exists(#session_id)"
        store = store_over(double)
        store.put(a_session(SID, hostile))
        store.replace(a_session(SID, hostile, hostile), expected_version=1)
        expressions = {
            kwargs["UpdateExpression"] for operation, kwargs in double.calls if operation != "get"
        }
        assert expressions == {PUT_REQUEST["UpdateExpression"]}
        loaded = store.load(SID)
        assert loaded is not None and loaded.session == a_session(SID, hostile, hostile)

    def test_r58_the_store_sends_exactly_what_the_builders_build(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        store = store_over(double, clock=Clock(1_800_000_000.0))
        session = a_session(SID, "an answer")
        store.put(session)
        store.replace(session, expected_version=1)
        store.load(SID)
        store.mark_deliverables_generated(SID)
        store.delete(SID)
        assert double.calls == [
            ("update_item", PUT_REQUEST),
            (
                "update_item",
                dynamo.build_replace_request(
                    TABLE_NAME, session, expires_at=1_800_003_600, expected_version=1
                ),
            ),
            ("get_item", dynamo.build_get_request(TABLE_NAME, SID)),
            ("update_item", MARK_REQUEST),
            ("delete_item", dynamo.build_delete_request(TABLE_NAME, SID)),
        ]

    def test_r58_a_whole_session_touches_no_other_client_attribute(self) -> None:
        """R58: "never calls scan, query, batch, transaction or PartiQL
        operations". Every attribute the store or the app asks the client for
        is written down; after a complete session through the API, plus a
        deletion and a purge, only the three operations were ever looked up."""

        class Watching:
            def __init__(self) -> None:
                self.inner = InMemoryDynamoClient()
                self.looked_up: set[str] = set()

            def __getattr__(self, name: str) -> Any:
                self.looked_up.add(name)
                return getattr(self.inner, name)

        watching = Watching()
        http = hosted_http(watching)
        completed = walk(lambda: http)
        store = http.app.state.context.store  # type: ignore[attr-defined]
        store.purge_expired()
        store.delete(completed.session_id)
        assert watching.looked_up == {"get_item", "update_item", "delete_item"}
        assert watching.inner.unmodelled == []


class TestItemShapeAC20:
    def test_ac20_the_raw_item_has_exactly_r57s_attributes_and_types(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        store = store_over(double)
        session = a_session(SID, "an answer")
        store.put(session)
        assert double.items[SID] == {
            "session_id": {"S": SID},
            "payload": {"S": session.model_dump_json()},
            "version": {"N": "1"},
            "expires_at": {"N": "1800003600"},
        }
        assert store.mark_deliverables_generated(SID) is True
        assert double.items[SID] == {
            "session_id": {"S": SID},
            "payload": {"S": session.model_dump_json()},
            "version": {"N": "1"},
            "expires_at": {"N": "1800003600"},
            "deliverables_generated": {"BOOL": True},
        }

    def test_ac20_the_version_is_1_then_plus_one_per_put_or_replace(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        store = store_over(double)
        versions = []
        store.put(a_session())
        versions.append(double.items[SID]["version"]["N"])
        store.put(a_session(SID, "a"))
        versions.append(double.items[SID]["version"]["N"])
        store.replace(a_session(SID, "a", "b"), expected_version=2)
        versions.append(double.items[SID]["version"]["N"])
        store.mark_deliverables_generated(SID)
        versions.append(double.items[SID]["version"]["N"])
        with pytest.raises(SessionConflictError):
            store.replace(a_session(SID, "stale"), expected_version=2)
        versions.append(double.items[SID]["version"]["N"])
        store.replace(a_session(SID, "a", "b", "c"), expected_version=3)
        versions.append(double.items[SID]["version"]["N"])
        assert versions == ["1", "2", "3", "3", "3", "4"]

    @pytest.mark.parametrize(
        ("now", "ttl", "expected"),
        [
            (1_800_000_000.0, 3600, 1_800_003_600),
            (1_800_000_000.25, 3600, 1_800_003_600),
            (1_800_000_000.999999, 3600, 1_800_003_600),
            (1_800_000_001.0, 3600, 1_800_003_601),
            (1_800_000_000.75, 60, 1_800_000_060),
            (1_800_000_000.75, 0, 1_800_000_000),
            (0.5, 3600, 3600),
        ],
    )
    def test_ac20_expires_at_is_the_clock_floored_plus_the_ttl(
        self, double: InMemoryDynamoClient, now: float, ttl: int, expected: int  # noqa: F811
    ) -> None:
        """A fractional clock shows the flooring: whole epoch seconds, never
        rounded up and never a decimal (R57)."""
        clock = Clock(now)
        store = DynamoSessionStore(double, TABLE_NAME, ttl_seconds=ttl, clock=clock)
        store.put(a_session())
        assert double.items[SID]["expires_at"] == {"N": str(expected)}
        store.replace(a_session(SID, "again"), expected_version=1)
        assert double.items[SID]["expires_at"] == {"N": str(expected)}
        assert dynamo.expiry_for(now, ttl) == expected

    def test_r57_each_write_moves_the_expiry_and_neither_a_read_nor_the_marker_does(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        clock = Clock(NOW)
        store = store_over(double, clock=clock)
        store.put(a_session())
        clock.now = NOW + 100.5
        store.load(SID)
        store.get(SID)
        store.mark_deliverables_generated(SID)
        assert double.items[SID]["expires_at"] == {"N": str(int(NOW) + 3600)}
        store.replace(a_session(SID, "x"), expected_version=1)
        assert double.items[SID]["expires_at"] == {"N": str(int(NOW) + 100 + 3600)}

    def test_ac20_a_complete_hosted_session_is_one_item_of_five_attributes(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        completed = walk(lambda: hosted_http(double))
        assert list(double.items) == [completed.session_id]
        item = double.items[completed.session_id]
        assert {name: next(iter(value)) for name, value in item.items()} == {
            "session_id": "S",
            "payload": "S",
            "version": "N",
            "expires_at": "N",
            "deliverables_generated": "BOOL",
        }
        assert item["version"] == {"N": "6"}, "create is two writes, then 3 answers and a choice"
        stored = Session.model_validate_json(item["payload"]["S"])
        assert stored.session_id == completed.session_id and stored.stage is StageId.COMPLETE
        assert item["payload"]["S"] == stored.model_dump_json()

    def test_r57_nothing_about_the_request_is_stored(self, double: InMemoryDynamoClient) -> None:  # noqa: F811
        """No address, no header, no deliverable bytes: only the session."""
        http = hosted_http(double)
        headers = {
            "user-agent": "zq-agent-5c1e",
            "x-forwarded-for": "198.51.100.77",
            "cookie": "zq-cookie-5c1e=1",
            "x-amz-content-sha256": "zq-digest-5c1e",
        }
        session_id = http.post("/api/sessions", headers=headers).json()["session_id"]
        for text in ANSWERS:
            http.post(
                f"/api/sessions/{session_id}/messages", json={"message": text}, headers=headers
            )
        http.post(
            f"/api/sessions/{session_id}/select",
            json={"candidate_id": CANDIDATES[0]},
            headers=headers,
        )
        http.post(f"/api/sessions/{session_id}/deliverables", headers=headers)
        archive = http.get(f"/api/sessions/{session_id}/deliverables/terraform.zip").content
        stored = json.dumps(double.items)
        sent = json.dumps([kwargs for _, kwargs in double.calls])
        for forbidden in ("zq-agent-5c1e", "198.51.100.77", "zq-cookie-5c1e", "zq-digest-5c1e"):
            assert forbidden not in stored and forbidden not in sent, forbidden
        assert "testclient" not in stored
        assert archive[:2] == b"PK" and "PK\\u0003\\u0004" not in stored
        assert "resource \\\"aws_" not in stored, "no rendered Terraform in the item"


# --- R59: expiry and what is not a session item ------------------------------------------------


class TestExpiryAC20:
    def test_ac20_at_expires_at_the_item_is_gone_to_readers_but_still_in_the_table(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        clock = Clock(NOW)
        store = store_over(double, clock=clock)
        store.put(a_session(SID, "kept until it expires"))
        expires_at = int(double.items[SID]["expires_at"]["N"])

        clock.now = expires_at - 0.001
        assert store.get(SID) == a_session(SID, "kept until it expires"), "the control: still live"
        assert store.load(SID) is not None

        clock.now = float(expires_at)
        assert store.get(SID) is None
        assert store.load(SID) is None
        assert SID in double.items, "DynamoDB deletes late; the store must not rely on it"

        clock.now = expires_at + 86_400.0
        assert store.load(SID) is None

    def test_ac20_the_api_answers_404_for_an_expired_session_still_in_the_table(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        clock = Clock(NOW)
        http = hosted_http(double, clock=clock)
        session_id = to_generated(http)["session_id"]
        base = f"/api/sessions/{session_id}"
        assert http.get(base).status_code == 200
        item = dict(double.items[session_id])
        clock.now = float(item["expires_at"]["N"])
        requests: list[Callable[[], Any]] = [
            lambda: http.get(base),
            lambda: http.post(f"{base}/messages", json={"message": "too late"}),
            lambda: http.post(f"{base}/select", json={"candidate_id": CANDIDATES[0]}),
            lambda: http.post(f"{base}/deliverables"),
            lambda: http.get(f"{base}/deliverables/terraform.zip"),
        ]
        for request in requests:
            response = request()
            assert response.status_code == 404, response.text
            assert error_of(response) == {
                "code": "unknown_session",
                "message": "no such session",
                "retryable": False,
            }
        assert double.items[session_id] == item, "still there, and nothing wrote to it"
        never_existed = http.get(f"/api/sessions/{UNKNOWN}")
        assert never_existed.json() == http.get(base).json(), "expired and unknown look alike"

    def test_r59_an_expired_session_is_not_logged_as_invalid(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        clock = Clock(NOW)
        store = store_over(double, clock=clock)
        store.put(a_session())
        clock.now = NOW + 7200
        with recorded_logs(logging.DEBUG) as records:
            assert store.load(SID) is None
        assert records == []

    def test_r59_a_zero_ttl_expires_at_once(self, double: InMemoryDynamoClient) -> None:  # noqa: F811
        store = DynamoSessionStore(double, TABLE_NAME, ttl_seconds=0, clock=Clock(NOW))
        store.put(a_session())
        assert store.get(SID) is None and SID in double.items

    def test_ac20_purge_expired_returns_0_and_makes_no_call(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        clock = Clock(NOW)
        store = store_over(double, clock=clock)
        store.put(a_session())
        clock.now = NOW + 99_999
        before = len(double.calls)
        assert store.purge_expired() == 0
        assert len(double.calls) == before
        assert SID in double.items

    def test_ac20_marking_an_unknown_id_returns_false_and_creates_no_item(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        store = store_over(double)
        assert store.mark_deliverables_generated(UNKNOWN) is False
        assert double.items == {}
        assert double.operations() == ["update_item"], "the control: this id does reach the client"

    def test_r59_there_is_no_cap_on_live_sessions(self, double: InMemoryDynamoClient) -> None:  # noqa: F811
        """v1's cap of 100 bounded one process's memory. Over the shared table
        the 101st session is created like the first."""
        http = hosted_http(double)
        statuses = {http.post("/api/sessions").status_code for _ in range(101)}
        assert statuses == {201}
        assert len(double.items) == 101

    def test_r59_control_the_in_memory_store_still_has_its_cap(self) -> None:
        http = TestClient(create_hosted_app(InMemorySessionStore()))
        statuses = [http.post("/api/sessions").status_code for _ in range(101)]
        assert statuses == [201] * 100 + [429]

    def test_r59_the_store_never_raises_the_cap_error(self) -> None:
        tree = ast.parse(DYNAMO_SOURCE.read_text(encoding="utf-8"))
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        assert SessionLimitError.__name__ not in names


def digits_cases(attribute: str) -> list[tuple[str, dict[str, Any]]]:
    return [
        (f"{attribute}-{label}", valid_item(**{attribute: {"N": text}}))
        for label, text in [
            ("word", "three"),
            ("negative", "-3"),
            ("signed", "+3"),
            ("decimal", "3.0"),
            ("exponent", "3e2"),
            ("spaced", " 3"),
            ("trailing-newline", "3\n"),
            ("underscore", "3_000"),
            ("arabic-digits", "\u0663"),
            ("fullwidth-digits", "\uff13"),
            ("superscript", "\u00b3"),
            ("empty", ""),
        ]
    ]


OTHER_ID = "5f1c9d0a-7b44-4a43-8a6e-0f6f8e2b7c22"
OTHER_SESSION = a_session(OTHER_ID, "another session").model_dump_json()

#: Every way R59 says an item is "not a valid session item".
INVALID_ITEMS: dict[str, Any] = {
    "payload-missing": valid_item(payload=None),
    "version-missing": valid_item(version=None),
    "expires_at-missing": valid_item(expires_at=None),
    "session_id-missing": valid_item(session_id=None),
    "payload-is-a-number": valid_item(payload={"N": "1"}),
    "payload-is-a-bool": valid_item(payload={"BOOL": True}),
    "payload-is-binary": valid_item(payload={"B": "e30="}),
    "version-is-a-string": valid_item(version={"S": "3"}),
    "expires_at-is-a-string": valid_item(expires_at={"S": str(int(NOW) + 3600)}),
    "session_id-is-a-number": valid_item(session_id={"N": "7"}),
    "payload-has-two-types": valid_item(payload={"S": "{}", "N": "1"}),
    "version-has-two-types": valid_item(version={"N": "3", "S": "3"}),
    "attribute-is-not-typed": valid_item(version="3"),
    "attribute-is-empty": valid_item(payload={}),
    "payload-value-is-not-a-string": valid_item(payload={"S": 5}),
    "version-value-is-an-int": valid_item(version={"N": 3}),
    "version-zero": valid_item(version={"N": "0"}),
    "marker-is-a-string": valid_item(deliverables_generated={"S": "true"}),
    "marker-is-a-number": valid_item(deliverables_generated={"N": "1"}),
    "marker-is-null": valid_item(deliverables_generated={"NULL": True}),
    "marker-value-is-not-a-bool": valid_item(deliverables_generated={"BOOL": "true"}),
    "payload-is-not-json": valid_item(payload={"S": "not json at all"}),
    "payload-is-empty": valid_item(payload={"S": ""}),
    "payload-is-a-json-list": valid_item(payload={"S": "[]"}),
    "payload-is-json-null": valid_item(payload={"S": "null"}),
    "payload-is-not-a-session": valid_item(payload={"S": '{"stage": "INTERVIEW"}'}),
    "payload-has-a-wrong-type": valid_item(
        payload={"S": json.dumps({"session_id": SID, "transcript": "not a list"})}
    ),
    "payload-has-an-unknown-stage": valid_item(
        payload={"S": json.dumps({"session_id": SID, "stage": "PWNED"})}
    ),
    "payload-is-for-another-session": valid_item(payload={"S": OTHER_SESSION}),
    "key-attribute-is-for-another-session": valid_item(session_id={"S": OTHER_ID}),
    "item-is-a-string": "not an item",
    "item-is-a-list": [],
    "item-is-empty": {},
    **dict(digits_cases("version")),
    **dict(digits_cases("expires_at")),
}


class TestInvalidItemsAC20:
    @pytest.mark.parametrize("name", sorted(INVALID_ITEMS))
    def test_ac20_an_invalid_item_is_absent_logged_once_and_a_404(
        self, double: InMemoryDynamoClient, name: str  # noqa: F811
    ) -> None:
        double.items[SID] = INVALID_ITEMS[name]
        store = store_over(double)
        with recorded_logs(logging.DEBUG) as records:
            assert store.load(SID) is None
        assert [(record.name, record.levelname) for record in records] == [
            ("draftsmith.web.dynamo", "WARNING")
        ]
        assert records[0].getMessage() == dynamo.INVALID_ITEM_LOG
        assert records[0].msg == dynamo.INVALID_ITEM_LOG and not records[0].args
        assert records[0].exc_info is None and records[0].stack_info is None
        assert store.get(SID) is None

        response = hosted_http(double).get(f"/api/sessions/{SID}")
        assert response.status_code == 404
        assert error_of(response)["code"] == "unknown_session"
        assert dynamo.decode_item(INVALID_ITEMS[name], SID) is None

    def test_ac20_control_the_valid_item_these_were_made_from_is_served(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """Every invalid case above is this item with one thing wrong. If this
        one were not served, they would all be "absent" for a shared reason."""
        double.items[SID] = valid_item()
        with recorded_logs(logging.DEBUG) as records:
            record = store_over(double).load(SID)
        assert record == SessionRecord(a_session(SID, "stored"), 3, False)
        assert records == []
        assert hosted_http(double).get(f"/api/sessions/{SID}").status_code == 200

    def test_ac20_an_item_with_an_unknown_extra_attribute_is_served(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        double.items[SID] = valid_item(
            added_later={"S": "by an operator"},
            another={"M": {"nested": {"L": [{"N": "1"}]}}},
            deliverables_generated={"BOOL": True},
        )
        with recorded_logs(logging.DEBUG) as records:
            record = store_over(double).load(SID)
        assert record == SessionRecord(a_session(SID, "stored"), 3, True)
        assert records == []
        view = hosted_http(double).get(f"/api/sessions/{SID}")
        assert view.status_code == 200 and view.json()["deliverables_ready"] is True

    def test_r59_a_false_marker_is_a_bool_and_means_not_generated(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        double.items[SID] = valid_item(deliverables_generated={"BOOL": False})
        record = store_over(double).load(SID)
        assert record is not None and record.deliverables_generated is False

    def test_r60_what_an_invalid_item_contained_is_not_logged(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        double.items[SID] = valid_item(payload={"S": '{"session_id": 5, "zq-b7e2-secret": 1}'})
        with recorded_logs(logging.DEBUG) as records:
            assert hosted_http(double).get(f"/api/sessions/{SID}").status_code == 404
        (record,) = from_the_app(records)
        printed = everything_in(record)
        assert "zq-b7e2-secret" not in printed
        assert SID not in printed and TABLE_NAME not in printed

    def test_r59_decode_item_is_total(self) -> None:
        for junk in (None, 0, b"bytes", object(), {"session_id": None}, {SID: SID}):
            assert dynamo.decode_item(junk, SID) is None


# --- R59: ids that cannot be keys --------------------------------------------------------------

IMPOSSIBLE_IDS = {
    "empty": "",
    "2049-ascii": "k" * 2049,
    "2049-two-byte": "\u00e9" * 1024 + "k",
    "2049-four-byte": "\U0001f600" * 512 + "k",
    "huge": "k" * 100_000,
    # R59, third amendment (S36): no UTF-8 encoding at all.
    "unpaired-surrogate": "abc\ud800def",
    "lone-low-surrogate": "\udfff",
    "surrogate-in-a-uuid": "0b0e7a52-5d0c-4a8e-9f43-2f7a5c1d9e1\ud800",
}
POSSIBLE_IDS = {
    "2048-ascii": "k" * 2048,
    "2048-two-byte": "\u00e9" * 1024,
    "2048-four-byte": "\U0001f600" * 512,
    "one-byte": "k",
}


class TestImpossibleIdsAC20:
    @pytest.mark.parametrize("name", sorted(IMPOSSIBLE_IDS))
    def test_ac20_an_id_that_cannot_be_a_key_is_absent_with_no_call_and_no_log(
        self, double: InMemoryDynamoClient, name: str  # noqa: F811
    ) -> None:
        session_id = IMPOSSIBLE_IDS[name]
        try:
            size = len(session_id.encode("utf-8"))
        except UnicodeEncodeError:
            size = -1  # not encodable at all
        assert size in (-1, 0) or size > 2048
        store = store_over(double)
        with recorded_logs(logging.DEBUG) as records:
            assert store.load(session_id) is None
            assert store.get(session_id) is None
            assert store.delete(session_id) is None
            assert store.mark_deliverables_generated(session_id) is False
        assert double.calls == [], "no client call may be made for an id that cannot be a key"
        assert records == []
        assert dynamo.is_possible_key(session_id) is False

    @pytest.mark.parametrize("name", sorted(POSSIBLE_IDS))
    def test_ac20_control_an_id_inside_the_bound_does_reach_the_client(
        self, double: InMemoryDynamoClient, name: str  # noqa: F811
    ) -> None:
        """The control AC20 names: exactly 2048 bytes is a key DynamoDB
        accepts, so the store must ask. If it did not, "no call" above would
        be true of every id."""
        session_id = POSSIBLE_IDS[name]
        assert 1 <= len(session_id.encode("utf-8")) <= 2048
        store = store_over(double)
        assert store.load(session_id) is None
        store.delete(session_id)
        assert store.mark_deliverables_generated(session_id) is False
        assert double.operations() == ["get_item", "delete_item", "update_item"]
        assert all(kwargs["Key"] == {"session_id": {"S": session_id}} for _, kwargs in double.calls)
        assert dynamo.is_possible_key(session_id) is True
        store.put(a_session(session_id))
        loaded = store.load(session_id)
        assert loaded is not None and loaded.session.session_id == session_id

    def test_r59_the_bound_is_2048_bytes(self) -> None:
        assert dynamo.MAX_KEY_BYTES == 2048

    @pytest.mark.parametrize("name", ["2049-ascii", "2049-two-byte", "2049-four-byte"])
    def test_ac20_through_the_api_such_an_id_is_a_404_with_no_call_and_no_log(
        self, double: InMemoryDynamoClient, name: str  # noqa: F811
    ) -> None:
        """Any visitor can put such an id in a URL. It is not an outage (no
        503, nothing retryable) and it leaves no trace in a log. Since the
        third amendment two barriers stand in front of the client here — R55
        (f) at the API, then R59 in the store; the test above shows each."""
        session_id = IMPOSSIBLE_IDS[name]
        http = hosted_http(double)
        base = f"/api/sessions/{session_id}"
        with recorded_logs(logging.INFO) as records:
            responses = [
                http.get(base),
                http.post(f"{base}/messages", json={"message": "x"}),
                http.post(f"{base}/select", json={"candidate_id": "x"}),
                http.post(f"{base}/deliverables"),
                http.get(f"{base}/deliverables/terraform.zip"),
            ]
        for response in responses:
            assert response.status_code == 404, response.status_code
            assert error_of(response) == {
                "code": "unknown_session",
                "message": "no such session",
                "retryable": False,
            }
        assert double.calls == []
        assert from_the_app(records) == []

    def test_ac20_control_a_2048_byte_id_reaches_the_client_from_the_store_only(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """Rewritten for the third amendment. It used to send a 2048-byte id
        through the API and expect one ``get_item``; R55 (f) now refuses that
        id at the API, because ``new_session_id()`` cannot produce it. The
        control it carried — the key bound is a bound and not "refuse
        everything" — is made where the bound lives, on the store: there the
        same id does reach the client. Through the API the control is a
        well-formed id that names no session, which is looked up once."""
        store_over(double).load("k" * 2048)
        assert double.operations() == ["get_item"]
        double.calls.clear()
        http = hosted_http(double)
        refused = http.get(f"/api/sessions/{'k' * 2048}")
        assert refused.status_code == 404 and error_of(refused)["code"] == "unknown_session"
        assert double.calls == [], "R55 (f): refused before the store"
        well_formed = http.get(f"/api/sessions/{UNKNOWN}")
        assert well_formed.status_code == 404
        assert error_of(well_formed)["code"] == "unknown_session"
        assert double.operations() == ["get_item"]

    def test_r60_without_the_shortcut_such_an_id_would_have_been_an_outage(
        self, double: InMemoryDynamoClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
    ) -> None:
        """What the store's shortcut prevents, shown by removing it — now at
        the store, where it is the barrier (R59: the second barrier, for
        direct callers). The double refuses the key as AWS documents
        DynamoDB doing (S38: not asserted against DynamoDB Local), R60 calls
        that unavailable, and the caller gets ``StoreUnavailableError`` and a
        log line.

        Rewritten for the third amendment: it used to show this through the
        API, which R55 (f) now answers first. That is shown separately below."""
        monkeypatch.setattr(dynamo, "is_possible_key", lambda session_id: True)
        store = store_over(double)
        with recorded_logs(logging.INFO) as records, pytest.raises(StoreUnavailableError):
            store.load("k" * 2049)
        assert double.operations() == ["get_item"]
        assert [record.getMessage() for record in records] == [dynamo.STORE_FAILURE_LOG]

    def test_r55f_the_api_refuses_such_an_id_before_the_store_whatever_the_store_does(
        self, double: InMemoryDynamoClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
    ) -> None:
        """The first barrier. With the store's shortcut removed, the API
        still answers 404 with no client call and no log, because R55 (f)
        refuses the id first. And the control that it is R55 (f) doing it:
        with that check also removed, the same request is the 503 above."""
        from draftsmith.web import api

        monkeypatch.setattr(dynamo, "is_possible_key", lambda session_id: True)
        with recorded_logs(logging.INFO) as records:
            response = hosted_http(double).get(f"/api/sessions/{'k' * 2049}")
        assert response.status_code == 404
        assert error_of(response)["code"] == "unknown_session"
        assert double.calls == [] and from_the_app(records) == []

        monkeypatch.setattr(api, "is_session_id", lambda session_id: True)
        with recorded_logs(logging.INFO) as records:
            response = hosted_http(double).get(f"/api/sessions/{'k' * 2049}")
        assert response.status_code == 503
        assert [record.getMessage() for record in from_the_app(records)] == [
            dynamo.STORE_FAILURE_LOG
        ]


# --- AC20: a visitor cannot grow an item without bound --------------------------------------------


class TestWorstCaseSessionAC20:
    WORST = tuple(character * 4000 for character in ("\U0001f600", "\U00010348", "\U0001f680"))

    def test_ac20_the_worst_case_session_serializes_under_64_kb(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        http = hosted_http(double)
        view = to_complete(http, answers=self.WORST)
        session_id = view["session_id"]
        http.post(f"/api/sessions/{session_id}/deliverables")
        item = double.items[session_id]
        payload = item["payload"]["S"].encode("utf-8")
        assert len(payload) < 64 * 1024, len(payload)
        whole_item = sum(
            len(name.encode("utf-8")) + len(str(next(iter(value.values()))).encode("utf-8"))
            for name, value in item.items()
        )
        assert len(payload) < whole_item < 64 * 1024
        # Premise: this really is three answers of 16,000 bytes each, stored.
        assert len(payload) > 3 * 16_000
        for text in self.WORST:
            assert text in item["payload"]["S"]

    def test_ac20_a_completed_session_accepts_no_further_text(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        http = hosted_http(double)
        session_id = to_selection(http, answers=self.WORST)["session_id"]
        item = dict(double.items[session_id])
        for _ in range(3):
            late = http.post(
                f"/api/sessions/{session_id}/messages", json={"message": self.WORST[0]}
            )
            assert late.status_code == 409 and error_of(late)["code"] == "wrong_stage"
        assert double.items[session_id] == item, "a refused answer writes nothing"

    def test_ac20_an_answer_over_4000_characters_is_refused_and_writes_nothing(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        http = hosted_http(double)
        session_id = create_session(http)["session_id"]
        item = dict(double.items[session_id])
        too_long = http.post(f"/api/sessions/{session_id}/messages", json={"message": "a" * 4001})
        assert too_long.status_code == 422
        assert double.items[session_id] == item
        assert answer(http, session_id, "a" * 4000)["stage"] == "INTERVIEW"

    def test_ac20_a_candidate_id_is_compared_and_never_stored(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        http = hosted_http(double)
        session_id = to_selection(http)["session_id"]
        item = dict(double.items[session_id])
        response = http.post(
            f"/api/sessions/{session_id}/select", json={"candidate_id": "zq-0d3f-" + "x" * 20_000}
        )
        assert response.status_code == 409 and "zq-0d3f" not in response.text
        assert double.items[session_id] == item


# --- R60 / AC21: failures -----------------------------------------------------------------------

MARKER = "zq-3e9a-aws-supplied-text"

#: Failures shaped like the ones the AWS SDK raises, each carrying the marker
#: where AWS would put its own text.
FAILURES: dict[str, Callable[[], BaseException]] = {
    "throttling": lambda: DoubleClientError(
        "ProvisionedThroughputExceededException",
        f"The level of configured provisioned throughput for the table was exceeded {MARKER}",
    ),
    "throttling-on-demand": lambda: DoubleClientError(
        "ThrottlingException", f"Throughput exceeds the current capacity of your table {MARKER}"
    ),
    "request-limit": lambda: DoubleClientError("RequestLimitExceeded", MARKER),
    "access-denied": lambda: DoubleClientError(
        "AccessDeniedException",
        "User: arn:aws:sts::123456789012:assumed-role/draftsmith-demo-exec/draftsmith-demo is "
        f"not authorized to perform: dynamodb:GetItem on resource: arn:aws:dynamodb:us-east-1:"
        f"123456789012:table/{TABLE_NAME} {MARKER}",
    ),
    "table-missing": lambda: DoubleClientError(
        "ResourceNotFoundException", f"Requested resource not found: Table: {TABLE_NAME} {MARKER}"
    ),
    "validation": lambda: DoubleClientError("ValidationException", MARKER),
    "internal": lambda: DoubleClientError("InternalServerError", MARKER),
    "unrecognized-client": lambda: DoubleClientError("UnrecognizedClientException", MARKER),
    "read-timeout": lambda: ReadTimeoutError(
        f'Read timeout on endpoint URL: "https://dynamodb.us-east-1.amazonaws.com/" {MARKER}'
    ),
    "connect-timeout": lambda: ConnectTimeoutError(
        f'Connect timeout on endpoint URL: "https://dynamodb.us-east-1.amazonaws.com/" {MARKER}'
    ),
    "os-error": lambda: ConnectionResetError(104, f"Connection reset by peer {MARKER}"),
    "runtime-error": lambda: RuntimeError(MARKER),
    "key-error": lambda: KeyError(MARKER),
    "timeout-builtin": lambda: TimeoutError(MARKER),
}


def odd_shaped(response: Any) -> Exception:
    error = RuntimeError(MARKER)
    error.response = response  # type: ignore[attr-defined]
    return error


ODD_SHAPES: dict[str, Any] = {
    "response-is-a-string": "ConditionalCheckFailedException",
    "response-is-none": None,
    "error-is-a-string": {"Error": "ConditionalCheckFailedException"},
    "code-is-missing": {"Error": {"Message": MARKER}},
    "code-is-not-a-string": {"Error": {"Code": 400}},
    "code-is-lower-case": {"Error": {"Code": "conditionalcheckfailedexception"}},
    "code-has-a-suffix": {"Error": {"Code": "ConditionalCheckFailedException2"}},
}


def assert_failure_logged_cleanly(records: list[logging.LogRecord], calls_failed: int) -> None:
    """Exactly one fixed WARNING per failed client call, and nothing in any
    of them that came from outside the module."""
    assert [record.getMessage() for record in records] == [dynamo.STORE_FAILURE_LOG] * calls_failed
    for record in records:
        assert (record.name, record.levelname) == ("draftsmith.web.dynamo", "WARNING")
        assert record.msg == dynamo.STORE_FAILURE_LOG and not record.args
        assert record.exc_info is None and record.exc_text is None and record.stack_info is None
        printed = everything_in(record)
        assert MARKER not in printed
        assert TABLE_NAME not in printed
        assert "arn:aws" not in printed and "amazonaws" not in printed


class TestStoreFailuresR60:
    @pytest.mark.parametrize("name", sorted(FAILURES))
    def test_r60_any_client_failure_becomes_unavailable_with_the_constant_message(
        self, double: InMemoryDynamoClient, name: str  # noqa: F811
    ) -> None:
        store_over(double).put(a_session())
        failure = FAILURES[name]()
        assert MARKER in str(failure) or MARKER in repr(failure), "premise"
        store = store_over(ScriptedFailureClient(double, always(failure)))
        operations: list[Callable[[], Any]] = [
            lambda: store.load(SID),
            lambda: store.get(SID),
            lambda: store.put(a_session()),
            lambda: store.replace(a_session(), expected_version=1),
            lambda: store.mark_deliverables_generated(SID),
            lambda: store.delete(SID),
        ]
        for operation in operations:
            with recorded_logs(logging.DEBUG) as records, pytest.raises(
                StoreUnavailableError
            ) as caught:
                operation()
            error = caught.value
            assert error.message == dynamo.STORE_UNAVAILABLE_MESSAGE
            assert str(error) == dynamo.STORE_UNAVAILABLE_MESSAGE
            assert error.__cause__ is None and error.__context__ is None
            formatted = "".join(traceback.format_exception(error))
            assert MARKER not in formatted and TABLE_NAME not in formatted and SID not in formatted
            assert_failure_logged_cleanly(records, 1)

    def test_r60_the_store_message_names_neither_the_table_nor_a_session(self) -> None:
        assert TABLE_NAME not in dynamo.STORE_UNAVAILABLE_MESSAGE
        assert "%" not in dynamo.STORE_FAILURE_LOG and "{" not in dynamo.STORE_FAILURE_LOG
        assert "%" not in dynamo.INVALID_ITEM_LOG and "{" not in dynamo.INVALID_ITEM_LOG

    def test_r60_a_failed_condition_is_a_conflict_in_replace_and_false_in_mark(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        store = store_over(double)
        store.put(a_session())
        with recorded_logs(logging.DEBUG) as records:
            with pytest.raises(SessionConflictError) as caught:
                store.replace(a_session(SID, "stale"), expected_version=9)
            assert store.mark_deliverables_generated(UNKNOWN) is False
        assert caught.value.__cause__ is None and caught.value.__context__ is None
        assert records == [], "a lost race is not an outage and is not logged as one"

    def test_r60_the_conflict_error_drops_what_the_client_said(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        failure = DoubleClientError("ConditionalCheckFailedException", f"The conditional {MARKER}")
        store = store_over(ScriptedFailureClient(double, only({"update_item"}, failure)))
        with pytest.raises(SessionConflictError) as caught:
            store.replace(a_session(), expected_version=1)
        assert MARKER not in "".join(traceback.format_exception(caught.value))
        assert store.mark_deliverables_generated(SID) is False

    @pytest.mark.parametrize("operation", ["put", "load", "delete"])
    def test_r60_that_code_means_nothing_where_no_condition_was_sent(
        self, double: InMemoryDynamoClient, operation: str  # noqa: F811
    ) -> None:
        """Only ``replace`` and the marker send a condition. The same code
        from any other call is an outage like any other."""
        failure = DoubleClientError("ConditionalCheckFailedException", MARKER)
        store = store_over(ScriptedFailureClient(double, always(failure)))
        with pytest.raises(StoreUnavailableError):
            if operation == "put":
                store.put(a_session())
            elif operation == "load":
                store.load(SID)
            else:
                store.delete(SID)

    @pytest.mark.parametrize("name", sorted(ODD_SHAPES))
    def test_r60_only_the_exact_code_in_the_exact_shape_is_a_condition_failure(
        self, double: InMemoryDynamoClient, name: str  # noqa: F811
    ) -> None:
        failure = odd_shaped(ODD_SHAPES[name])
        assert dynamo.is_condition_failure(failure) is False
        store = store_over(ScriptedFailureClient(double, always(failure)))
        with pytest.raises(StoreUnavailableError):
            store.replace(a_session(), expected_version=1)
        with pytest.raises(StoreUnavailableError):
            store.mark_deliverables_generated(SID)

    def test_r60_the_code_is_read_from_the_exceptions_shape(self) -> None:
        assert dynamo.CONDITIONAL_CHECK_FAILED == "ConditionalCheckFailedException"
        throttled = DoubleClientError("ThrottlingException")
        assert dynamo.failure_code(throttled) == "ThrottlingException"
        assert dynamo.failure_code(RuntimeError("no response attribute")) is None
        assert dynamo.is_condition_failure(DoubleClientError("ConditionalCheckFailedException"))
        assert not dynamo.is_condition_failure(DoubleClientError("ThrottlingException"))

        class Shaped(Exception):
            response: Mapping[str, Any] = {"Error": {"Code": "ConditionalCheckFailedException"}}

        assert dynamo.is_condition_failure(Shaped()), "duck-typed: any exception so shaped"

    def test_r60_a_response_that_is_not_a_mapping_is_an_outage(self) -> None:
        class Mute:
            def get_item(self, **kwargs: Any) -> Any:
                return None

        with recorded_logs(logging.DEBUG) as records, pytest.raises(StoreUnavailableError):
            DynamoSessionStore(Mute(), TABLE_NAME).load(SID)  # type: ignore[arg-type]
        assert_failure_logged_cleanly(records, 1)

    @pytest.mark.parametrize("interrupt", [KeyboardInterrupt, SystemExit, GeneratorExit])
    def test_r60_an_interrupt_is_not_a_store_failure(
        self, double: InMemoryDynamoClient, interrupt: type[BaseException]  # noqa: F811
    ) -> None:
        store = store_over(ScriptedFailureClient(double, always(interrupt())))
        with pytest.raises(interrupt):
            store.load(SID)


RouteFailure = tuple[set[str], Callable[[TestClient], Any], int]


def route_failures(session: dict[str, str]) -> dict[str, RouteFailure]:
    """Each route with the client operation that fails under it, and how many
    client calls have failed by the time the response is sent."""
    done, selecting, interviewing = session["generated"], session["selecting"], session["new"]
    messages = f"/api/sessions/{interviewing}/messages"
    return {
        "create-first-put": ({"update_item"}, lambda http: http.post("/api/sessions"), 1),
        "get": ({"get_item"}, lambda http: http.get(f"/api/sessions/{done}"), 1),
        "message-read": (
            {"get_item"},
            lambda http: http.post(messages, json={"message": "x"}),
            1,
        ),
        "message-write": (
            {"update_item"},
            lambda http: http.post(messages, json={"message": "x"}),
            1,
        ),
        "select-read": (
            {"get_item"},
            lambda http: http.post(
                f"/api/sessions/{selecting}/select", json={"candidate_id": CANDIDATES[0]}
            ),
            1,
        ),
        "select-write": (
            {"update_item"},
            lambda http: http.post(
                f"/api/sessions/{selecting}/select", json={"candidate_id": CANDIDATES[0]}
            ),
            1,
        ),
        "generate-read": (
            {"get_item"},
            lambda http: http.post(f"/api/sessions/{done}/deliverables"),
            1,
        ),
        "generate-mark": (
            {"update_item"},
            lambda http: http.post(f"/api/sessions/{done}/deliverables"),
            1,
        ),
        "download": (
            {"get_item"},
            lambda http: http.get(f"/api/sessions/{done}/deliverables/terraform.zip"),
            1,
        ),
    }


ROUTES = sorted(route_failures({"generated": "", "selecting": "", "new": ""}))


class TestStoreFailuresThroughTheApiAC21:
    @pytest.fixture()
    def sessions(self, double: InMemoryDynamoClient) -> dict[str, str]:  # noqa: F811
        http = hosted_http(double)
        return {
            "generated": to_generated(http)["session_id"],
            "selecting": to_selection(http)["session_id"],
            "new": create_session(http)["session_id"],
        }

    @pytest.mark.parametrize("route", ROUTES)
    @pytest.mark.parametrize("kind", ["throttling", "access-denied", "read-timeout", "key-error"])
    def test_ac21_every_route_answers_503_and_the_marker_reaches_nothing(
        self,
        double: InMemoryDynamoClient,  # noqa: F811
        sessions: dict[str, str],
        route: str,
        kind: str,
    ) -> None:
        operations, request, calls_failed = route_failures(sessions)[route]
        failure = FAILURES[kind]()
        assert MARKER in str(failure), "premise: the marker is in str() of the injected exception"
        failing = ScriptedFailureClient(double, only(operations, failure))
        stored_before = {key: dict(value) for key, value in double.items.items()}
        with recorded_logs(logging.DEBUG) as records:
            response = request(hosted_http(failing))
        assert response.status_code == 503, response.text
        assert response.json() == UNAVAILABLE_BODY
        assert MARKER not in response.text
        assert MARKER not in repr(response.headers)
        assert TABLE_NAME not in response.text and "arn:aws" not in response.text
        assert len(failing.failures) == calls_failed, failing.failures
        assert_failure_logged_cleanly(from_the_app(records), calls_failed)
        for record in from_the_app(records):
            printed = everything_in(record)
            assert MARKER not in printed, record.name
            for session_id in sessions.values():
                assert session_id not in printed, record.name
        assert double.items == stored_before, "a failed request changed what is stored"

    @pytest.mark.parametrize("kind", sorted(FAILURES))
    def test_ac21_every_failure_kind_on_a_read_and_on_a_write(
        self, double: InMemoryDynamoClient, sessions: dict[str, str], kind: str  # noqa: F811
    ) -> None:
        failing = ScriptedFailureClient(double, always(FAILURES[kind]()))
        http = hosted_http(failing)
        with recorded_logs(logging.DEBUG) as records:
            read = http.get(f"/api/sessions/{sessions['new']}")
            write = http.post("/api/sessions")
        for response in (read, write):
            assert response.status_code == 503 and response.json() == UNAVAILABLE_BODY
            assert MARKER not in response.text
        assert_failure_logged_cleanly(from_the_app(records), 2)

    def test_ac21_control_the_same_requests_succeed_when_the_client_works(
        self, double: InMemoryDynamoClient, sessions: dict[str, str]  # noqa: F811
    ) -> None:
        """Every route in the matrix above answers 2xx through a wrapper that
        never fails — so the 503s are the injected failure and nothing else —
        and that run logs nothing at all."""
        for route, (_, request, _) in sorted(route_failures(sessions).items()):
            working = ScriptedFailureClient(double, lambda operation, index: None)
            snapshot = {key: dict(value) for key, value in double.items.items()}
            with recorded_logs(logging.INFO) as records:
                response = request(hosted_http(working))
            assert response.status_code in (200, 201), (route, response.text)
            assert from_the_app(records) == [], route
            double.items.clear()
            double.items.update(snapshot)

    def test_ac21_an_unmodelled_request_would_also_have_been_a_503(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Why the ``double`` fixture checks ``unmodelled`` at teardown: this
        is what a store bug looks like from the outside."""
        client = InMemoryDynamoClient()
        monkeypatch.setattr(dynamo, "WRITE_UPDATE_EXPRESSION", "SET #payload = :payload")
        response = hosted_http(client).post("/api/sessions")
        assert response.status_code == 503
        assert len(client.unmodelled) >= 1
