"""R55 (f), R59 (AC38; third amendment, S36): only ids new_session_id() can make reach a store.

Over a versioned store every route with a ``{session_id}`` parameter first
checks the id with ``is_session_id`` — a full match of the lowercase,
hyphenated version-4 RFC 4122 form — and answers anything else 404
``unknown_session`` with no store call and no log record. It replaced, at the
API, a list of two kinds of impossible id that had missed a third (a string
with an unpaired surrogate, which reached the client and came back as a 503
and a log line any visitor could cause).

"No store call" is checked twice, because one check alone could pass for the
wrong reason: on the client double (no ``get_item``) — but for an id over
2048 bytes or one with a surrogate the store's own R59 shortcut also makes no
call — and on a recording versioned store (no ``load`` at all), which only
R55 (f) can give.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Iterator
from types import ModuleType
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from draftsmith.web.hosted import create_hosted_app
from draftsmith.web.provider import create_app_from_env
from draftsmith.web.store import InMemorySessionStore, is_session_id, new_session_id

from .dynamo_double import InMemoryDynamoClient
from .hosted_helpers import (
    CANDIDATES,
    HOSTED_ENVIRON,
    asgi_request,
    decoded_body,
    double,  # noqa: F401 - a fixture
    entry_module,
    function_url_event,
    hosted_app,
    hosted_http,
    recorded_logs,
    to_generated,
)
from .test_r53_r55_versioned_api import RecordingVersionedStore

#: A well-formed id, and the forms of it R55 (f) must refuse.
GOOD = "0b0e7a52-5d0c-4a8e-9f43-2f7a5c1d9e11"
UNKNOWN = "00000000-0000-4000-8000-000000000000"

REJECTED = {
    "upper-case": GOOD.upper(),
    "one-upper-letter": GOOD.replace("b", "B", 1),
    "no-hyphens": GOOD.replace("-", ""),
    "braces": "{" + GOOD + "}",
    "urn": "urn:uuid:" + GOOD,
    "trailing-newline": GOOD + "\n",
    "trailing-cr": GOOD + "\r",
    "leading-space": " " + GOOD,
    "trailing-space": GOOD + " ",
    "trailing-nul": GOOD + "\x00",
    "version-1": "0b0e7a52-5d0c-1a8e-9f43-2f7a5c1d9e11",
    "version-5": str(uuid.uuid5(uuid.NAMESPACE_DNS, "draftsmith.example")),
    "variant-c": "0b0e7a52-5d0c-4a8e-cf43-2f7a5c1d9e11",
    "variant-7": "0b0e7a52-5d0c-4a8e-7f43-2f7a5c1d9e11",
    "short-group": "0b0e7a52-5d0c-4a8e-9f43-2f7a5c1d9e1",
    "long-group": GOOD + "1",
    "full-width-digit": "\uff10" + GOOD[1:],
    "empty": "",
    "2049-bytes": "k" * 2049,
    "dot-dot": "..",
    "unpaired-surrogate": "abc\ud800def",
    "surrogate-in-a-uuid": GOOD[:-1] + "\ud800",
}

#: The empty id cannot be a path parameter at all: the router answers it
#: (``not_found``) before any route runs. See S42 in the test report.
NOT_A_PATH_PARAMETER = {"empty"}


def route_requests(session_id: str) -> dict[str, tuple[str, str, bytes]]:
    """The five routes with a ``{session_id}`` parameter, each with a body
    the schema accepts, so only the id can be wrong."""
    base = f"/api/sessions/{session_id}"
    return {
        "get": ("GET", base, b""),
        "messages": ("POST", f"{base}/messages", b'{"message": "an answer"}'),
        "select": ("POST", f"{base}/select", b'{"candidate_id": "three-tier"}'),
        "generate": ("POST", f"{base}/deliverables", b""),
        "download": ("GET", f"{base}/deliverables/architecture.md", b""),
    }


ROUTES = sorted(route_requests("x"))


def send_raw(app: Any, session_id: str, route: str) -> Any:
    """One request with the id exactly as given, as a server would deliver
    it: ``scope["path"]`` holds the id, ``raw_path`` its percent-encoding."""
    method, path, body = route_requests(session_id)[route]
    raw = quote(path.encode("utf-8", errors="surrogatepass"), safe="/")
    headers = {"content-type": "application/json"} if body else {}
    return asgi_request(app, method, raw, path=path, body=body, headers=headers)


def error_code(body: bytes) -> str:
    import json

    return str(json.loads(body)["error"]["code"])


@pytest.fixture()
def entry(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    yield from entry_module(monkeypatch)


# --- is_session_id itself ---------------------------------------------------------------------


class TestIsSessionId:
    def test_ac38_ten_thousand_new_ids_are_all_accepted(self) -> None:
        produced = [new_session_id() for _ in range(10_000)]
        assert len(set(produced)) == 10_000
        assert all(is_session_id(value) for value in produced)

    @pytest.mark.parametrize("name", sorted(REJECTED))
    def test_ac38_a_malformed_id_is_rejected(self, name: str) -> None:
        assert is_session_id(REJECTED[name]) is False

    def test_ac38_control_the_well_formed_ids_the_cases_are_made_from_are_accepted(
        self,
    ) -> None:
        """Each rejected case is a well-formed id with one thing wrong; the
        ids they were made from pass, so every rejection is about that one
        thing."""
        assert is_session_id(GOOD) and is_session_id(UNKNOWN)
        for variant in "89ab":
            assert is_session_id(GOOD[:19] + variant + GOOD[20:]), variant
        assert uuid.UUID(GOOD).version == 4
        assert uuid.UUID(REJECTED["version-1"]).version == 1
        assert uuid.UUID(REJECTED["version-5"]).version == 5
        assert uuid.UUID(REJECTED["upper-case"]) == uuid.UUID(GOOD), "same UUID, other spelling"

    def test_ac38_the_rule_is_a_full_match_not_a_search(self) -> None:
        """What a ``match``/``search`` or a ``$`` anchor would have let
        through: shown with the patterns, then refused by the function."""
        pattern = r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
        for name in ("trailing-newline", "trailing-space", "long-group", "trailing-nul"):
            value = REJECTED[name]
            assert re.match(pattern, value) is not None, name
            assert is_session_id(value) is False, name
        assert re.match(pattern + "$", REJECTED["trailing-newline"]) is not None

    def test_ac38_it_never_raises(self) -> None:
        for value in REJECTED.values():
            is_session_id(value)


# --- Through the API ----------------------------------------------------------------------------


class TestRejectedIdsNeverReachTheStoreAC38:
    @pytest.mark.parametrize("route", ROUTES)
    @pytest.mark.parametrize("name", sorted(REJECTED))
    def test_ac38_each_rejected_id_on_each_route_is_404_with_no_call_and_no_log(
        self, double: InMemoryDynamoClient, name: str, route: str  # noqa: F811
    ) -> None:
        app = hosted_app(double)
        with recorded_logs(logging.INFO) as records:
            response = send_raw(app, REJECTED[name], route)
        assert response.status == 404, response.body
        expected = "not_found" if name in NOT_A_PATH_PARAMETER else "unknown_session"
        assert error_code(response.body) == expected
        assert response.header("cache-control") == "no-store"
        assert double.calls == [], "a rejected id reached the client"
        assert records == [], [record.getMessage() for record in records]

    @pytest.mark.parametrize("route", ROUTES)
    @pytest.mark.parametrize("name", sorted(set(REJECTED) - NOT_A_PATH_PARAMETER))
    def test_ac38_the_store_is_not_even_asked(self, name: str, route: str) -> None:
        """On a recording versioned store: no ``load``, no anything. This is
        what separates R55 (f) from the store's own shortcut for long and
        surrogate ids, which would also make no client call."""
        store = RecordingVersionedStore()
        response = send_raw(create_hosted_app(store), REJECTED[name], route)
        assert response.status == 404
        assert error_code(response.body) == "unknown_session"
        assert store.calls == []

    @pytest.mark.parametrize("route", ROUTES)
    def test_ac38_control_a_well_formed_unknown_id_is_one_get_item_and_a_404(
        self, double: InMemoryDynamoClient, route: str  # noqa: F811
    ) -> None:
        """The control AC38 names: the same five requests, with an id in the
        right form that names no session, do reach the store — exactly once —
        so the zero above is the check, not a route that never looks."""
        with recorded_logs(logging.INFO) as records:
            response = send_raw(hosted_app(double), UNKNOWN, route)
        assert response.status == 404
        assert error_code(response.body) == "unknown_session"
        assert double.operations() == ["get_item"]
        assert records == []

    @pytest.mark.parametrize("route", ROUTES)
    def test_ac38_control_the_recording_store_is_asked_once_for_a_well_formed_id(
        self, route: str
    ) -> None:
        store = RecordingVersionedStore()
        send_raw(create_hosted_app(store), UNKNOWN, route)
        assert store.names() == ["load"]

    def test_ac38_the_surrogate_as_a_function_url_event(
        self, entry: ModuleType, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        handler = entry.create_handler(HOSTED_ENVIRON, double)
        for session_id in (REJECTED["unpaired-surrogate"], REJECTED["surrogate-in-a-uuid"]):
            for route in ROUTES:
                method, path, body = route_requests(session_id)[route]
                headers = {"content-type": "application/json"} if body else {}
                event = function_url_event(
                    method,
                    quote(path.encode("utf-8", errors="surrogatepass"), safe="/"),
                    path=path,
                    body=body or None,
                    headers=headers,
                )
                with recorded_logs(logging.INFO) as records:
                    result = handler(event, None)
                assert result["statusCode"] == 404, (route, result)
                assert error_code(decoded_body(result)) == "unknown_session"
                assert records == []
        assert double.calls == []

    def test_ac38_control_before_the_fix_the_surrogate_reached_the_client(
        self, double: InMemoryDynamoClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
    ) -> None:
        """What S36 found, reproduced by removing both barriers the third
        amendment added: the surrogate id reaches the client and comes back
        as a 503 and a log line. So the clean result above is the two rules
        at work, not an id that could never have got through."""
        from draftsmith.web import api, dynamo

        monkeypatch.setattr(api, "is_session_id", lambda value: True)
        monkeypatch.setattr(
            dynamo,
            "is_possible_key",
            lambda value: 0 < len(value.encode("utf-8", errors="replace")) <= 2048,
        )
        with recorded_logs(logging.INFO) as records:
            response = send_raw(hosted_app(double), REJECTED["unpaired-surrogate"], "get")
        assert response.status == 503
        assert [record.getMessage() for record in records] == [dynamo.STORE_FAILURE_LOG]

    def test_r55f_a_schema_invalid_body_is_still_422_first(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        response = asgi_request(
            hosted_app(double),
            "POST",
            f"/api/sessions/{quote(REJECTED['upper-case'])}/messages",
            body=b'{"message": 5}',
            headers={"content-type": "application/json"},
        )
        assert response.status == 422
        assert double.calls == []

    def test_r55f_a_bad_id_is_answered_before_an_unknown_deliverable(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        response = asgi_request(
            hosted_app(double), "GET", f"/api/sessions/{REJECTED['upper-case']}/deliverables/passwd"
        )
        assert response.status == 404 and error_code(response.body) == "unknown_session"
        control = asgi_request(
            hosted_app(double), "GET", f"/api/sessions/{UNKNOWN}/deliverables/passwd"
        )
        assert error_code(control.body) == "unknown_session"
        assert double.operations() == ["get_item"]

    def test_r55f_real_sessions_are_unaffected(self, double: InMemoryDynamoClient) -> None:  # noqa: F811
        view = to_generated(hosted_http(double))
        assert is_session_id(view["session_id"])
        assert view["deliverables_ready"] is True
        assert view["selection"]["candidate_id"] == CANDIDATES[0]


class TestLocalhostAnswersAsV1AC38:
    @pytest.mark.parametrize("route", ROUTES)
    @pytest.mark.parametrize("name", sorted(set(REJECTED) - NOT_A_PATH_PARAMETER))
    def test_ac38_localhost_answers_each_rejected_id_404_unknown_session(
        self, name: str, route: str
    ) -> None:
        """Localhost mode is not versioned and keeps v1's path: the id is
        looked up in memory and is unknown. Same answer, no new rule."""
        app = create_app_from_env({}, InMemorySessionStore())
        response = send_raw(app, REJECTED[name], route)
        assert response.status == 404
        assert error_code(response.body) == "unknown_session"

    def test_ac38_localhost_has_no_id_check(self) -> None:
        """v1 unchanged: an in-memory store holding a session under an id
        ``new_session_id()`` would never produce still serves it."""
        store = InMemorySessionStore()
        from draftsmith.core.models import Session

        store.put(Session(session_id=REJECTED["upper-case"]))
        http = TestClient(create_app_from_env({}, store))
        response = http.get(f"/api/sessions/{REJECTED['upper-case']}")
        assert response.status_code == 200
