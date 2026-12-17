"""Shared builders for the increment-4 web tests (R32-R39, AC5, AC6).

Everything here is offline: the app is always built with a
:class:`~draftsmith.llm.fixture.FixtureLLMClient` driven by one of the four
committed eval scenarios, so a full session runs with no network, no
credentials and no provider of any kind (R45).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from draftsmith.llm.client import LLMError, LLMResponse
from draftsmith.llm.fixture import FixtureLLMClient
from draftsmith.web.app import CONTENT_SECURITY_POLICY, create_app
from draftsmith.web.store import InMemorySessionStore

from .evals.harness import Scenario, build_script, load_scenario

#: The scenario the end-to-end tests drive; a full three-tier design.
DEFAULT_SCENARIO = "three_tier_web_app"

#: R39's two headers, as every response must carry them.
EXPECTED_HEADERS = {
    "content-security-policy": CONTENT_SECURITY_POLICY,
    "x-content-type-options": "nosniff",
}


def scenario(name: str = DEFAULT_SCENARIO) -> Scenario:
    return load_scenario(name)


def script_for(name: str = DEFAULT_SCENARIO) -> list[LLMResponse | LLMError]:
    """The fixture script that drives ``name`` to COMPLETE."""
    return build_script(scenario(name))


def user_messages(name: str = DEFAULT_SCENARIO) -> list[str]:
    """The answers a client posts, in order (all but the completing turn)."""
    steps = scenario(name).interview[:-1]
    messages = [step.user_message for step in steps]
    assert all(message is not None for message in messages), "scenario step lacks user_message"
    return [message for message in messages if message is not None]


def build(
    script: list[LLMResponse | LLMError] | None = None,
    *,
    store: InMemorySessionStore | None = None,
    scenario_name: str = DEFAULT_SCENARIO,
    **kwargs: Any,
) -> tuple[FastAPI, FixtureLLMClient, InMemorySessionStore]:
    """An app wired to a fixture client and an in-memory store."""
    client = FixtureLLMClient(script if script is not None else script_for(scenario_name))
    sessions = store if store is not None else InMemorySessionStore()
    return create_app(client, sessions, **kwargs), client, sessions


@contextmanager
def app_client(
    script: list[LLMResponse | LLMError] | None = None,
    *,
    store: InMemorySessionStore | None = None,
    scenario_name: str = DEFAULT_SCENARIO,
    raise_server_exceptions: bool = True,
    **kwargs: Any,
) -> Iterator[tuple[TestClient, FixtureLLMClient, InMemorySessionStore]]:
    """A ``TestClient`` over a freshly built app, plus its client and store."""
    app, llm, sessions = build(script, store=store, scenario_name=scenario_name, **kwargs)
    with TestClient(app, raise_server_exceptions=raise_server_exceptions) as http:
        yield http, llm, sessions


def assert_security_headers(response: Any) -> None:
    """R39 on any response, success or failure."""
    for name, value in EXPECTED_HEADERS.items():
        assert response.headers.get(name) == value, (name, response.status_code)


def error_of(response: Any) -> dict[str, Any]:
    """The R36 error object, asserting the body shape while it is at it."""
    body = response.json()
    assert set(body) == {"error"}, body
    detail = body["error"]
    assert set(detail) == {"code", "message", "retryable"}, detail
    assert isinstance(detail["code"], str)
    assert isinstance(detail["message"], str)
    assert isinstance(detail["retryable"], bool)
    return detail


def drive_to_selection(http: TestClient, scenario_name: str = DEFAULT_SCENARIO) -> dict[str, Any]:
    """create + every interview answer; returns the SELECTION view."""
    created = http.post("/api/sessions")
    assert created.status_code == 201, created.text
    view = created.json()
    session_id = view["session_id"]
    for message in user_messages(scenario_name):
        response = http.post(f"/api/sessions/{session_id}/messages", json={"message": message})
        assert response.status_code == 200, response.text
        view = response.json()
    assert view["stage"] == "SELECTION", view["stage"]
    return view


def drive_to_complete(http: TestClient, scenario_name: str = DEFAULT_SCENARIO) -> dict[str, Any]:
    """The whole interview plus the selection; returns the COMPLETE view."""
    view = drive_to_selection(http, scenario_name)
    chosen = scenario(scenario_name).candidate_id
    response = http.post(
        f"/api/sessions/{view['session_id']}/select", json={"candidate_id": chosen}
    )
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["stage"] == "COMPLETE", view["stage"]
    return view


def drive_to_deliverables(
    http: TestClient, scenario_name: str = DEFAULT_SCENARIO
) -> dict[str, Any]:
    """Everything, plus the generate call; returns the COMPLETE view."""
    view = drive_to_complete(http, scenario_name)
    response = http.post(f"/api/sessions/{view['session_id']}/deliverables")
    assert response.status_code == 200, response.text
    return response.json()
