"""R53-R55 and R62 (AC18, AC19): the API over a store shared between processes.

v1 keeps a session safe with a lock held in one process. The hosted demo has
no such process: every request may be served by a different one, and the only
thing they share is the table. So the routes ask the store what it can do and,
over a :class:`~draftsmith.web.store.VersionedSessionStore`, read once, write
conditionally, and keep nothing.

Two stores appear here. ``RecordingVersionedStore`` is a minimal in-memory
implementation of the R54 protocol with a call log — it shows that the routes'
behaviour comes from the protocol and not from anything DynamoDB-shaped, and
it runs under the localhost factory with a scripted client, which is the only
way to put a failing stage in front of a versioned store. The second is the
real ``DynamoSessionStore`` over the client double, which is what the two
acceptance criteria are stated against.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from draftsmith.core.errors import DeliverableError
from draftsmith.core.models import Session, StageId
from draftsmith.llm.client import LLMTransportError
from draftsmith.llm.fixture import FixtureLLMClient
from draftsmith.web import api, store
from draftsmith.web.app import create_app
from draftsmith.web.dynamo import DynamoSessionStore
from draftsmith.web.hosted import create_hosted_app
from draftsmith.web.provider import create_app_from_env
from draftsmith.web.store import (
    InMemorySessionStore,
    SessionConflictError,
    SessionRecord,
    SessionStore,
    StoreUnavailableError,
    VersionedSessionStore,
)

from .dynamo_double import (
    TABLE_NAME,
    ConditionIgnoringDynamoClient,
    DoubleClientError,
    InMemoryDynamoClient,
    InterleavingClient,
    ScriptedFailureClient,
)
from .hosted_helpers import (
    ANSWERS,
    CANDIDATES,
    DELIVERABLES,
    WALK_READY,
    WALK_STAGES,
    answer,
    create_session,
    double,  # noqa: F401 - a fixture
    hosted_http,
    to_complete,
    to_generated,
    to_selection,
    walk,
)
from .web_helpers import error_of, scenario, script_for, user_messages

CONFLICT_BODY = {
    "error": {
        "code": "session_conflict",
        "message": "this session changed while the request was being processed; send it again",
        "retryable": True,
    }
}
UNAVAILABLE_BODY = {
    "error": {
        "code": "store_unavailable",
        "message": "the session store is unavailable; try again shortly",
        "retryable": True,
    }
}


class RecordingVersionedStore:
    """The R54 protocol in a dict, with every call written down."""

    def __init__(self) -> None:
        self.records: dict[str, SessionRecord] = {}
        self.calls: list[tuple[Any, ...]] = []
        #: Raised by the named method the next time it is called, once.
        self.fail_next: dict[str, BaseException] = {}
        #: Run just before the named method does its work, once.
        self.before: dict[str, Callable[[], None]] = {}

    def _enter(self, method: str, *detail: Any) -> None:
        self.calls.append((method, *detail))
        hook = self.before.pop(method, None)
        if hook is not None:
            hook()
        failure = self.fail_next.pop(method, None)
        if failure is not None:
            raise failure

    def names(self) -> list[str]:
        return [call[0] for call in self.calls]

    # -- SessionStore
    def get(self, session_id: str) -> Session | None:
        self._enter("get", session_id)
        record = self.records.get(session_id)
        return None if record is None else record.session

    def put(self, session: Session) -> None:
        self._enter("put", session.session_id)
        current = self.records.get(session.session_id)
        self.records[session.session_id] = SessionRecord(
            session=session.model_copy(deep=True),
            version=1 if current is None else current.version + 1,
            deliverables_generated=False if current is None else current.deliverables_generated,
        )

    def delete(self, session_id: str) -> None:
        self._enter("delete", session_id)
        self.records.pop(session_id, None)

    def purge_expired(self) -> int:
        self._enter("purge_expired")
        return 0

    # -- VersionedSessionStore
    def load(self, session_id: str) -> SessionRecord | None:
        self._enter("load", session_id)
        return self.records.get(session_id)

    def replace(self, session: Session, *, expected_version: int) -> None:
        self._enter("replace", session.session_id, expected_version)
        current = self.records.get(session.session_id)
        if current is None or current.version != expected_version:
            raise SessionConflictError()
        self.records[session.session_id] = SessionRecord(
            session=session.model_copy(deep=True),
            version=current.version + 1,
            deliverables_generated=current.deliverables_generated,
        )

    def mark_deliverables_generated(self, session_id: str) -> bool:
        self._enter("mark_deliverables_generated", session_id)
        current = self.records.get(session_id)
        if current is None:
            return False
        self.records[session_id] = dataclasses.replace(current, deliverables_generated=True)
        return True


def scripted(
    recording: RecordingVersionedStore, script: list[Any] | None = None, **kwargs: Any
) -> TestClient:
    """The localhost factory over a versioned store and a scripted client."""
    client = FixtureLLMClient(script if script is not None else script_for())
    return TestClient(create_app(client, recording), **kwargs)


def scripted_to_selection(http: TestClient) -> str:
    session_id = str(http.post("/api/sessions").json()["session_id"])
    for message in user_messages():
        assert (
            http.post(f"/api/sessions/{session_id}/messages", json={"message": message})
        ).status_code == 200
    return session_id


def scripted_to_complete(http: TestClient) -> str:
    session_id = scripted_to_selection(http)
    chosen = scenario().candidate_id
    response = http.post(f"/api/sessions/{session_id}/select", json={"candidate_id": chosen})
    assert response.status_code == 200, response.text
    return session_id


# --- R54: the protocol ----------------------------------------------------------------


class TestVersionedStoreProtocolR54:
    def test_r54_the_in_memory_store_is_not_versioned(self) -> None:
        assert not isinstance(InMemorySessionStore(), VersionedSessionStore)

    def test_r54_the_dynamo_store_and_the_test_store_are(self) -> None:
        assert isinstance(
            DynamoSessionStore(InMemoryDynamoClient(), TABLE_NAME), VersionedSessionStore
        )
        assert isinstance(RecordingVersionedStore(), VersionedSessionStore)

    def test_r54_the_protocol_adds_exactly_three_methods_to_the_four(self) -> None:
        def methods(protocol: type) -> set[str]:
            return {
                name
                for name, member in vars(protocol).items()
                if inspect.isfunction(member) and not name.startswith("_")
            }

        assert methods(SessionStore) == {"get", "put", "delete", "purge_expired"}
        assert methods(VersionedSessionStore) == {
            "load",
            "replace",
            "mark_deliverables_generated",
        }
        assert SessionStore in VersionedSessionStore.__mro__

    def test_r54_a_store_missing_any_one_method_is_not_versioned(self) -> None:
        """The control for the two ``isinstance`` checks: the runtime check
        really does look at all seven methods."""
        for missing in ("load", "replace", "mark_deliverables_generated", "get", "purge_expired"):
            namespace = {
                name: member
                for name, member in vars(RecordingVersionedStore).items()
                if name != missing
            }
            partial = type("Partial", (), namespace)
            assert not isinstance(partial(), VersionedSessionStore), missing

    def test_r54_the_signatures_are_the_pinned_ones(self) -> None:
        replace = inspect.signature(VersionedSessionStore.replace).parameters
        assert list(replace) == ["self", "session", "expected_version"]
        assert replace["expected_version"].kind is inspect.Parameter.KEYWORD_ONLY
        assert list(inspect.signature(VersionedSessionStore.load).parameters) == [
            "self",
            "session_id",
        ]
        dynamo_replace = inspect.signature(DynamoSessionStore.replace).parameters
        assert dynamo_replace["expected_version"].kind is inspect.Parameter.KEYWORD_ONLY

    def test_r54_session_record_is_a_frozen_dataclass_of_three_fields(self) -> None:
        assert [field.name for field in dataclasses.fields(SessionRecord)] == [
            "session",
            "version",
            "deliverables_generated",
        ]
        record = SessionRecord(Session(session_id="s"), 3, True)
        with pytest.raises(dataclasses.FrozenInstanceError):
            record.version = 4  # type: ignore[misc]

    def test_r54_the_conflict_error_is_fixed_text_and_takes_nothing(self) -> None:
        error = SessionConflictError()
        assert str(error) == store.SESSION_CONFLICT_MESSAGE
        with pytest.raises(TypeError):
            SessionConflictError("session 1234 changed")  # type: ignore[call-arg]

    def test_r54_the_unavailable_error_carries_one_sanitized_line(self) -> None:
        error = StoreUnavailableError("first\nsecond\tthird" + "x" * 500)
        assert "\n" not in error.message and "\t" not in error.message
        assert len(error.message) <= 200
        assert str(error) == error.message
        assert StoreUnavailableError().message == store.STORE_UNAVAILABLE_MESSAGE

    def test_r54_the_two_errors_are_unrelated_types(self) -> None:
        assert not issubclass(SessionConflictError, StoreUnavailableError)
        assert not issubclass(StoreUnavailableError, SessionConflictError)

    def test_r53_the_in_memory_store_raises_neither(self) -> None:
        """R53: "Neither can occur with ``InMemorySessionStore``" — read off
        its class body, which raises the cap error and argument errors only."""
        tree = ast.parse(inspect.getsource(InMemorySessionStore).lstrip())
        raised = {
            node.exc.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Raise)
            and isinstance(node.exc, ast.Call)
            and isinstance(node.exc.func, ast.Name)
        }
        assert raised == {"SessionLimitError", "ValueError"}


# --- R53: the two error codes -----------------------------------------------------------


class TestTwoErrorCodesR53:
    def test_r53_a_conflict_is_409_with_the_pinned_body(self) -> None:
        recording = RecordingVersionedStore()
        http = scripted(recording)
        session_id = http.post("/api/sessions").json()["session_id"]
        recording.fail_next["replace"] = SessionConflictError()
        response = http.post(f"/api/sessions/{session_id}/messages", json={"message": "x"})
        assert response.status_code == 409
        assert response.json() == CONFLICT_BODY
        assert error_of(response)["retryable"] is True

    @pytest.mark.parametrize(
        "method", ["load", "replace", "put", "mark_deliverables_generated", "delete"]
    )
    def test_r53_an_unavailable_store_is_503_with_the_pinned_body_whatever_it_said(
        self, method: str
    ) -> None:
        marker = "zq-88d1 the backend said: table arn:aws:dynamodb:us-east-1:1:table/t"
        recording = RecordingVersionedStore()
        failure = StoreUnavailableError(marker)
        assert "zq-88d1" in str(failure), "premise: the marker is in the exception"
        if method == "put":
            recording.fail_next[method] = failure
            response = scripted(recording).post("/api/sessions")
        elif method == "delete":
            # The opening turn fails, then so does the cleanup (R55 d).
            recording.fail_next[method] = failure
            response = scripted(recording, [LLMTransportError("opening turn")]).post(
                "/api/sessions"
            )
        elif method == "replace":
            http = scripted(recording)
            session_id = http.post("/api/sessions").json()["session_id"]
            recording.fail_next[method] = failure
            response = http.post(
                f"/api/sessions/{session_id}/messages", json={"message": user_messages()[0]}
            )
        else:
            http = scripted(recording)
            session_id = scripted_to_complete(http)
            recording.fail_next[method] = failure
            if method == "mark_deliverables_generated":
                response = http.post(f"/api/sessions/{session_id}/deliverables")
            else:
                response = http.get(f"/api/sessions/{session_id}")
        assert method in recording.names(), "premise: the failing method was reached"
        assert response.status_code == 503, response.text
        assert response.json() == UNAVAILABLE_BODY
        assert "zq-88d1" not in response.text
        assert "arn:aws" not in response.text

    def test_r53_the_pinned_messages_are_module_constants(self) -> None:
        assert CONFLICT_BODY["error"]["message"] == api.SESSION_CONFLICT_MESSAGE
        assert UNAVAILABLE_BODY["error"]["message"] == api.STORE_UNAVAILABLE_MESSAGE


# --- R55: semantics over a versioned store ------------------------------------------------


class TestOneLoadPerRequestR55:
    def test_r55a_every_route_that_reads_a_session_loads_exactly_once(self) -> None:
        recording = RecordingVersionedStore()
        http = scripted(recording)
        session_id = scripted_to_selection(http)
        chosen = scenario().candidate_id
        base = f"/api/sessions/{session_id}"
        steps: list[tuple[str, Callable[[], Any], list[str]]] = [
            ("get", lambda: http.get(base), ["load"]),
            (
                "select",
                lambda: http.post(f"{base}/select", json={"candidate_id": chosen}),
                ["load", "replace"],
            ),
            (
                "download-before",
                lambda: http.get(f"{base}/deliverables/architecture.md"),
                ["load"],
            ),
            (
                "generate",
                lambda: http.post(f"{base}/deliverables"),
                ["load", "mark_deliverables_generated"],
            ),
            ("download", lambda: http.get(f"{base}/deliverables/architecture.md"), ["load"]),
            ("get-after", lambda: http.get(base), ["load"]),
            (
                "late-message",
                lambda: http.post(f"{base}/messages", json={"message": "late"}),
                ["load"],
            ),
        ]
        for name, request, expected in steps:
            recording.calls.clear()
            request()
            assert recording.names() == expected, name

    def test_r55a_a_message_is_one_load_and_one_replace(self) -> None:
        recording = RecordingVersionedStore()
        http = scripted(recording)
        session_id = http.post("/api/sessions").json()["session_id"]
        recording.calls.clear()
        response = http.post(
            f"/api/sessions/{session_id}/messages", json={"message": user_messages()[0]}
        )
        assert response.status_code == 200
        assert recording.calls == [("load", session_id), ("replace", session_id, 2)]

    def test_r55d_create_is_reserve_then_commit_with_put(self) -> None:
        recording = RecordingVersionedStore()
        http = scripted(recording)
        response = http.post("/api/sessions")
        session_id = response.json()["session_id"]
        assert recording.calls == [("put", session_id), ("put", session_id)]
        assert recording.records[session_id].version == 2
        assert response.json()["deliverables_ready"] is False

    def test_r55a_nothing_is_remembered_from_an_earlier_request(self) -> None:
        """The store is changed behind the app's back between requests, as
        another process would change it; the next response is about what is
        stored now."""
        recording = RecordingVersionedStore()
        http = scripted(recording)
        session_id = scripted_to_complete(http)
        base = f"/api/sessions/{session_id}"
        assert http.post(f"{base}/deliverables").json()["deliverables_ready"] is True
        assert http.get(f"{base}/deliverables/terraform.zip").status_code == 200

        current = recording.records[session_id]
        recording.records[session_id] = dataclasses.replace(current, deliverables_generated=False)
        assert http.get(base).json()["deliverables_ready"] is False
        not_generated = http.get(f"{base}/deliverables/terraform.zip")
        assert not_generated.status_code == 409
        assert error_of(not_generated)["code"] == "not_generated"

        recording.records[session_id] = SessionRecord(
            Session(session_id=session_id, stage=StageId.SELECTION), 9, False
        )
        assert http.get(base).json()["stage"] == "SELECTION"
        del recording.records[session_id]
        assert http.get(base).status_code == 404

    def test_r62_readiness_is_the_stored_marker_in_every_view(self) -> None:
        """Literally: the view says what the record says, whatever the stage."""
        recording = RecordingVersionedStore()
        http = scripted(recording)
        session_id = http.post("/api/sessions").json()["session_id"]
        current = recording.records[session_id]
        recording.records[session_id] = dataclasses.replace(current, deliverables_generated=True)
        assert http.get(f"/api/sessions/{session_id}").json()["deliverables_ready"] is True
        posted = http.post(
            f"/api/sessions/{session_id}/messages", json={"message": user_messages()[0]}
        )
        assert posted.json()["deliverables_ready"] is True


class TestCommitDisciplineR55:
    def test_r55b_the_engine_runs_on_a_copy_and_commits_at_the_version_read(self) -> None:
        recording = RecordingVersionedStore()
        http = scripted(recording)
        session_id = http.post("/api/sessions").json()["session_id"]
        stored_before = recording.records[session_id].session
        snapshot = stored_before.model_dump_json()
        seen: list[Session] = []
        engine = http.app.state.context.engine  # type: ignore[attr-defined]
        original = engine.submit_message

        def spying(session: Session, message: str) -> Session:
            seen.append(session)
            return original(session, message)  # type: ignore[no-any-return]

        engine.submit_message = spying
        recording.calls.clear()
        response = http.post(
            f"/api/sessions/{session_id}/messages", json={"message": user_messages()[0]}
        )
        assert response.status_code == 200
        assert seen[0] is not stored_before, "the engine was handed the stored object"
        assert stored_before.model_dump_json() == snapshot, "the stored object was mutated"
        assert ("replace", session_id, 2) in recording.calls
        assert recording.records[session_id].version == 3

    def test_r55c_a_stage_error_commits_nothing(self) -> None:
        """v1 R37 over a versioned store: the failed request writes nothing,
        and the identical request sent again succeeds."""
        script = script_for()
        script.insert(1, LLMTransportError("transient upstream failure"))
        recording = RecordingVersionedStore()
        http = scripted(recording, script)
        session_id = http.post("/api/sessions").json()["session_id"]
        before = recording.records[session_id]
        snapshot = before.session.model_dump_json()
        recording.calls.clear()
        body = {"message": user_messages()[0]}
        failed = http.post(f"/api/sessions/{session_id}/messages", json=body)
        assert failed.status_code == 502
        assert error_of(failed)["code"] == "stage_error"
        assert recording.names() == ["load"], "a failed stage must not reach replace"
        assert recording.records[session_id] is before
        assert before.session.model_dump_json() == snapshot
        again = http.post(f"/api/sessions/{session_id}/messages", json=body)
        assert again.status_code == 200
        assert recording.records[session_id].version == before.version + 1

    def test_r55c_a_wrong_stage_and_an_unknown_candidate_commit_nothing(self) -> None:
        recording = RecordingVersionedStore()
        http = scripted(recording)
        session_id = scripted_to_selection(http)
        before = recording.records[session_id]
        recording.calls.clear()
        late = http.post(f"/api/sessions/{session_id}/messages", json={"message": "late"})
        unknown = http.post(f"/api/sessions/{session_id}/select", json={"candidate_id": "nope"})
        assert (late.status_code, unknown.status_code) == (409, 409)
        assert recording.names() == ["load", "load"]
        assert recording.records[session_id] is before

    def test_r55d_a_failed_opening_turn_deletes_the_reservation(self) -> None:
        recording = RecordingVersionedStore()
        http = scripted(recording, [LLMTransportError("opening turn failed")])
        response = http.post("/api/sessions")
        assert response.status_code == 502
        assert recording.names() == ["put", "delete"]
        assert recording.records == {}

    def test_r55d_a_failed_second_put_deletes_the_reservation(self) -> None:
        recording = RecordingVersionedStore()
        http = scripted(recording)
        puts = iter([None, StoreUnavailableError("second put")])

        def fail_second() -> None:
            failure = next(puts)
            recording.before["put"] = fail_second
            if failure is not None:
                raise failure

        recording.before["put"] = fail_second
        response = http.post("/api/sessions")
        assert response.status_code == 503
        assert response.json() == UNAVAILABLE_BODY
        assert recording.names() == ["put", "put", "delete"]
        assert recording.records == {}

    def test_r55d_if_the_cleanup_fails_too_the_answer_is_the_stores_503(self) -> None:
        """Amended R55 (d): the response is the store's 503 rather than the
        original error, and the empty reservation stays until its TTL."""
        recording = RecordingVersionedStore()
        http = scripted(recording, [LLMTransportError("opening turn failed")])
        recording.fail_next["delete"] = StoreUnavailableError("cleanup failed")
        response = http.post("/api/sessions")
        assert response.status_code == 503
        assert response.json() == UNAVAILABLE_BODY
        assert len(recording.records) == 1
        (leftover,) = recording.records.values()
        assert leftover.session.transcript == []
        assert leftover.version == 1


class TestNoPerSessionStateR55:
    def test_ac18_fifty_sessions_leave_no_lock_and_no_cached_bundle(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        http = hosted_http(double)
        context = http.app.state.context  # type: ignore[attr-defined]
        for index in range(50):
            completed = walk(lambda: http, candidate=CANDIDATES[index % 2])
            assert completed.ready == WALK_READY
        assert len(double.items) == 50
        assert context._locks == {}
        assert len(context.deliverables) == 0
        assert context.deliverables._bundles == {}

    def test_ac18_control_the_in_process_path_does_hold_a_lock_and_a_bundle(self) -> None:
        """The control: the same walk over ``InMemorySessionStore`` leaves
        exactly the state the test above says is absent — so the two
        attributes it reads are the right ones, and they do fill."""
        http = TestClient(create_hosted_app(InMemorySessionStore()))
        context = http.app.state.context  # type: ignore[attr-defined]
        ids = {walk(lambda: http).session_id for _ in range(3)}
        assert set(context._locks) == ids
        assert len(context.deliverables) == 3

    def test_r55e_no_attribute_of_the_context_mentions_a_served_session(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """Beyond the two named attributes: after a complete session, the
        session id appears nowhere in the context's own state."""
        http = hosted_http(double)
        completed = walk(lambda: http)
        context = http.app.state.context  # type: ignore[attr-defined]
        held = {
            name: value
            for name, value in vars(context).items()
            if name not in {"store", "engine", "pricing_source"}
        }
        assert completed.session_id not in repr(held)
        assert completed.session_id not in repr(vars(context.deliverables))
        assert completed.session_id not in repr(vars(context.engine))
        assert completed.session_id not in repr(vars(context.store) | {"_client": None})

    def test_r55_the_strategy_is_asked_of_the_store_on_every_request(self) -> None:
        """Swap the store under a built app: the very next request takes the
        other path. Nothing remembers which kind of store there was."""
        http = TestClient(create_hosted_app(InMemorySessionStore()))
        context = http.app.state.context  # type: ignore[attr-defined]
        assert context.versioned is None
        recording = RecordingVersionedStore()
        context.store = recording
        assert context.versioned is recording
        session_id = http.post("/api/sessions").json()["session_id"]
        http.get(f"/api/sessions/{session_id}")
        assert recording.names() == ["put", "put", "load"]
        assert context._locks == {}


# --- AC18: every request on a fresh instance ---------------------------------------------


def localhost_walk(candidate: str) -> Any:
    http = TestClient(create_app_from_env({}, InMemorySessionStore()))
    return walk(lambda: http, candidate=candidate)


class TestAFreshAppPerRequestAC18:
    @pytest.mark.parametrize("candidate", CANDIDATES)
    def test_ac18_a_complete_session_with_each_request_on_a_freshly_built_app(
        self, double: InMemoryDynamoClient, candidate: str  # noqa: F811
    ) -> None:
        built: list[TestClient] = []

        def fresh() -> TestClient:
            built.append(hosted_http(double))
            return built[-1]

        completed = walk(fresh, candidate=candidate)
        assert len(built) == 11, "create, 3 answers, select, GET, generate, 3 downloads, GET"
        assert len({id(http.app) for http in built}) == 11
        assert completed.stages == WALK_STAGES
        assert completed.ready == WALK_READY
        assert completed.final["deliverables_ready"] is True
        assert completed.final["deliverables"] == list(DELIVERABLES)
        said = [turn["text"] for turn in completed.final["transcript"] if turn["role"] == "user"]
        assert said == list(ANSWERS)
        # ... and byte-identical to localhost mode's for the same session state.
        assert completed.downloads == localhost_walk(candidate).downloads
        assert set(completed.downloads) == set(DELIVERABLES)
        assert all(len(content) > 100 for content in completed.downloads.values())
        # No instance kept anything.
        for http in built:
            context = http.app.state.context  # type: ignore[attr-defined]
            assert context._locks == {} and len(context.deliverables) == 0

    def test_ac18_control_a_different_session_state_gives_different_downloads(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """The comparison above can fail: the other candidate's documents
        differ, file for file."""
        chosen = walk(lambda: hosted_http(double), candidate=CANDIDATES[0]).downloads
        other = localhost_walk(CANDIDATES[1]).downloads
        for name in DELIVERABLES:
            assert chosen[name] != other[name], name

    def test_ac18_readiness_is_visible_to_an_instance_that_did_not_generate(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        generating, observing = hosted_http(double), hosted_http(double)
        view = to_complete(generating)
        base = f"/api/sessions/{view['session_id']}"
        assert observing.get(base).json()["deliverables_ready"] is False
        before = observing.get(f"{base}/deliverables/terraform.zip")
        assert before.status_code == 409 and error_of(before)["code"] == "not_generated"
        assert generating.post(f"{base}/deliverables").json()["deliverables_ready"] is True
        assert observing.get(base).json()["deliverables_ready"] is True
        assert observing.get(f"{base}/deliverables/terraform.zip").status_code == 200
        assert hosted_http(double).get(base).json()["deliverables_ready"] is True

    def test_ac18_a_session_started_on_one_instance_continues_on_another(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        session_id = create_session(hosted_http(double))["session_id"]
        view = answer(hosted_http(double), session_id, ANSWERS[0])
        assert [turn["role"] for turn in view["transcript"]] == ["assistant", "user", "assistant"]
        assert double.items[session_id]["version"] == {"N": "3"}


# --- AC19: the lost update ------------------------------------------------------------------


def lost_answers(stored_transcript: list[str], acknowledged: list[str]) -> list[str]:
    """Answers a client was told were accepted (HTTP 200) that are not in the
    stored transcript. The detector AC19 asks the test to own."""
    return [text for text in acknowledged if text not in stored_transcript]


def stored_user_turns(client: InMemoryDynamoClient, session_id: str) -> list[str]:
    payload = Session.model_validate_json(client.items[session_id]["payload"]["S"])
    return [turn.content for turn in payload.transcript if turn.role == "user"]


def race(client: InMemoryDynamoClient) -> tuple[str, Any, Any, TestClient]:
    """Two instances, one session in INTERVIEW. Both load it; the first
    commits ``first answer`` before the second commits ``second answer``.

    The overlap is made deterministic by the second instance's client: it
    lets the read through, and just before the write it runs the first
    instance's whole request. Returns the id, both responses, and the second
    instance for a retry.
    """
    first = hosted_http(client)
    session_id = create_session(first)["session_id"]
    first_response: list[Any] = []

    def first_commits() -> None:
        first_response.append(
            first.post(f"/api/sessions/{session_id}/messages", json={"message": "first answer"})
        )

    second = hosted_http(InterleavingClient(client, before_update=first_commits))
    second_response = second.post(
        f"/api/sessions/{session_id}/messages", json={"message": "second answer"}
    )
    assert len(first_response) == 1, "the first request did not run inside the second"
    return session_id, first_response[0], second_response, second


class TestLostUpdateAC19:
    def test_ac19_the_second_writer_gets_409_and_the_first_answer_is_stored_once(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        session_id, first, second, second_http = race(double)
        assert first.status_code == 200
        assert second.status_code == 409
        assert second.json() == CONFLICT_BODY
        assert stored_user_turns(double, session_id) == ["first answer"]
        acknowledged = [
            text
            for text, response in (("first answer", first), ("second answer", second))
            if response.status_code == 200
        ]
        assert lost_answers(stored_user_turns(double, session_id), acknowledged) == []
        # Byte for byte what the winner wrote: the view it was sent is the
        # view a fresh instance reads back now.
        assert hosted_http(double).get(f"/api/sessions/{session_id}").json() == first.json()
        assert double.items[session_id]["version"] == {"N": "3"}

        # Sent again, the loser's request runs against the new state.
        again = second_http.post(
            f"/api/sessions/{session_id}/messages", json={"message": "second answer"}
        )
        assert again.status_code == 200
        assert stored_user_turns(double, session_id) == ["first answer", "second answer"]
        assert double.items[session_id]["version"] == {"N": "4"}

    def test_ac19_control_without_conditions_the_first_answer_is_lost_and_detected(self) -> None:
        """The control AC19 names. The same scenario against a backend that
        ignores condition expressions: both requests are told 200, the stored
        transcript holds only the second answer, and the detector reports the
        first as lost. If this did not happen, the detector's silence in the
        test above would mean nothing."""
        lenient = ConditionIgnoringDynamoClient()
        session_id, first, second, _ = race(lenient)
        assert (first.status_code, second.status_code) == (200, 200)
        stored = stored_user_turns(lenient, session_id)
        assert stored == ["second answer"]
        assert lost_answers(stored, ["first answer", "second answer"]) == ["first answer"]

    def test_ac19_the_write_that_loses_is_the_conditional_one(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """What the double saw: the loser's ``update_item`` carried a
        condition on the version it had read."""
        session_id, _, _, _ = race(double)
        writes = [kwargs for operation, kwargs in double.calls if operation == "update_item"]
        loser = writes[-1]
        assert loser["ConditionExpression"] == "#version = :expected"
        assert loser["ExpressionAttributeValues"][":expected"] == {"N": "2"}
        assert "second answer" in loser["ExpressionAttributeValues"][":payload"]["S"]
        assert loser["Key"] == {"session_id": {"S": session_id}}

    def test_ac19_a_select_that_loses_a_race_also_conflicts(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        steady = hosted_http(double)
        session_id = to_selection(steady)["session_id"]

        def other_tab_chooses() -> None:
            response = steady.post(
                f"/api/sessions/{session_id}/select", json={"candidate_id": CANDIDATES[0]}
            )
            assert response.status_code == 200

        racing = hosted_http(InterleavingClient(double, before_update=other_tab_chooses))
        lost = racing.post(
            f"/api/sessions/{session_id}/select", json={"candidate_id": CANDIDATES[1]}
        )
        assert lost.status_code == 409 and lost.json() == CONFLICT_BODY
        final = steady.get(f"/api/sessions/{session_id}").json()
        assert final["selection"]["candidate_id"] == CANDIDATES[0]
        again = racing.post(
            f"/api/sessions/{session_id}/select", json={"candidate_id": CANDIDATES[1]}
        )
        assert again.status_code == 409
        assert error_of(again)["code"] == "wrong_stage", "the retry sees the new state"

    def test_ac19_a_session_deleted_mid_request_is_a_conflict_not_a_resurrection(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        steady = hosted_http(double)
        session_id = create_session(steady)["session_id"]
        racing = hosted_http(
            InterleavingClient(double, before_update=lambda: double.items.pop(session_id))
        )
        response = racing.post(f"/api/sessions/{session_id}/messages", json={"message": "x"})
        assert response.status_code == 409 and response.json() == CONFLICT_BODY
        assert session_id not in double.items


# --- R62: deliverables over a versioned store ------------------------------------------------


class TestDeliverablesR62:
    def test_r62_generate_requires_complete_and_marks_nothing_otherwise(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        http = hosted_http(double)
        interviewing = create_session(http)["session_id"]
        selecting = to_selection(http)["session_id"]
        for session_id, stage in ((interviewing, "INTERVIEW"), (selecting, "SELECTION")):
            before = len(double.calls)
            response = http.post(f"/api/sessions/{session_id}/deliverables")
            assert response.status_code == 409
            assert error_of(response)["code"] == "wrong_stage"
            assert stage in error_of(response)["message"]
            assert [operation for operation, _ in double.calls[before:]] == ["get_item"]
            assert "deliverables_generated" not in double.items[session_id]
        unknown = http.post("/api/sessions/00000000-0000-4000-8000-000000000000/deliverables")
        assert unknown.status_code == 404 and error_of(unknown)["code"] == "unknown_session"

    def test_r62_generate_renders_once_marks_and_stores_no_bytes(
        self, double: InMemoryDynamoClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
    ) -> None:
        http = hosted_http(double)
        session_id = to_complete(http)["session_id"]
        item_before = dict(double.items[session_id])
        rendered: list[str] = []
        real = api.build_bundle

        def counting(session: Session, source: Any) -> Any:
            rendered.append(session.session_id)
            return real(session, source)

        monkeypatch.setattr(api, "build_bundle", counting)
        before = len(double.calls)
        response = http.post(f"/api/sessions/{session_id}/deliverables")
        assert response.status_code == 200
        assert response.json()["deliverables_ready"] is True
        assert response.json()["stage"] == "COMPLETE"
        assert rendered == [session_id], "rendered exactly once, to prove it renders"
        assert [operation for operation, _ in double.calls[before:]] == ["get_item", "update_item"]
        # No bytes anywhere: the item gained one BOOL and nothing else changed.
        assert double.items[session_id] == {
            **item_before,
            "deliverables_generated": {"BOOL": True},
        }
        context = http.app.state.context  # type: ignore[attr-defined]
        assert len(context.deliverables) == 0

    def test_r62_generating_twice_is_harmless(self, double: InMemoryDynamoClient) -> None:  # noqa: F811
        http = hosted_http(double)
        session_id = to_complete(http)["session_id"]
        first = http.post(f"/api/sessions/{session_id}/deliverables")
        item = dict(double.items[session_id])
        second = hosted_http(double).post(f"/api/sessions/{session_id}/deliverables")
        assert first.json() == second.json()
        assert double.items[session_id] == item

    def test_r62_a_bundle_that_does_not_render_is_never_marked_generated(
        self, double: InMemoryDynamoClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
    ) -> None:
        """"Renders the bundle once to prove it renders, calls
        ``mark_deliverables_generated``" — in that order. A marker set before
        a failed render would promise downloads that then fail."""
        http = hosted_http(double)
        session_id = to_complete(http)["session_id"]

        def broken(session: Session, source: Any) -> Any:
            raise DeliverableError("an identifier failed the assertion")

        monkeypatch.setattr(api, "build_bundle", broken)
        before = len(double.calls)
        response = http.post(f"/api/sessions/{session_id}/deliverables")
        assert response.status_code == 500
        assert error_of(response)["code"] == "deliverable_error"
        assert [operation for operation, _ in double.calls[before:]] == ["get_item"]
        assert "deliverables_generated" not in double.items[session_id]
        monkeypatch.undo()
        assert http.get(f"/api/sessions/{session_id}").json()["deliverables_ready"] is False

    def test_r62_a_session_that_vanishes_before_the_marker_is_unknown(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """Amended R62: 404 ``unknown_session`` if the marker call reports
        that the session went away between the read and the write."""
        session_id = to_complete(hosted_http(double))["session_id"]
        racing = hosted_http(
            InterleavingClient(double, before_update=lambda: double.items.pop(session_id))
        )
        response = racing.post(f"/api/sessions/{session_id}/deliverables")
        assert response.status_code == 404
        assert error_of(response)["code"] == "unknown_session"
        assert session_id not in double.items, "the marker must not recreate the item"

    def test_r62_download_answers_in_v1s_order(self, double: InMemoryDynamoClient) -> None:  # noqa: F811
        http = hosted_http(double)
        session_id = to_complete(http)["session_id"]
        missing = "00000000-0000-4000-8000-000000000000"
        cases = [
            (f"/api/sessions/{missing}/deliverables/passwd", 404, "unknown_session"),
            (f"/api/sessions/{missing}/deliverables/terraform.zip", 404, "unknown_session"),
            (f"/api/sessions/{session_id}/deliverables/passwd", 404, "unknown_deliverable"),
            (f"/api/sessions/{session_id}/deliverables/terraform.zip", 409, "not_generated"),
        ]
        for path, status, code in cases:
            response = http.get(path)
            assert (response.status_code, error_of(response)["code"]) == (status, code), path
        http.post(f"/api/sessions/{session_id}/deliverables")
        still_unknown = http.get(f"/api/sessions/{session_id}/deliverables/passwd")
        assert error_of(still_unknown)["code"] == "unknown_deliverable"

    def test_r62_a_download_before_complete_is_not_generated_not_a_crash(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        http = hosted_http(double)
        session_id = create_session(http)["session_id"]
        response = http.get(f"/api/sessions/{session_id}/deliverables/architecture.md")
        assert response.status_code == 409 and error_of(response)["code"] == "not_generated"

    @pytest.mark.parametrize(
        ("name", "media_type"),
        [
            ("architecture.md", "text/markdown; charset=utf-8"),
            ("cost-estimate.md", "text/markdown; charset=utf-8"),
            ("terraform.zip", "application/zip"),
        ],
    )
    def test_r62_each_download_is_re_rendered_with_v1s_type_and_disposition(
        self,
        double: InMemoryDynamoClient,  # noqa: F811
        monkeypatch: pytest.MonkeyPatch,
        name: str,
        media_type: str,
    ) -> None:
        session_id = to_generated(hosted_http(double))["session_id"]
        rendered: list[str] = []
        real = api.build_bundle

        def counting(session: Session, source: Any) -> Any:
            rendered.append(session.session_id)
            return real(session, source)

        monkeypatch.setattr(api, "build_bundle", counting)
        url = f"/api/sessions/{session_id}/deliverables/{name}"
        first, second = hosted_http(double).get(url), hosted_http(double).get(url)
        assert first.status_code == 200
        assert first.headers["content-type"] == media_type
        assert first.headers["content-disposition"] == f'attachment; filename="{name}"'
        assert first.content == second.content and len(first.content) > 100
        assert rendered == [session_id, session_id], "one render per download, none cached"

    def test_r62_a_marker_on_an_incomplete_session_cannot_crash_a_download(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """Not reachable through the routes — the marker is only set at
        COMPLETE — but the item is shared state, so the route must answer
        something sane for it: v1's 409 ``wrong_stage`` (A-h7), no 500."""
        http = hosted_http(double)
        session_id = create_session(http)["session_id"]
        double.items[session_id]["deliverables_generated"] = {"BOOL": True}
        response = http.get(f"/api/sessions/{session_id}/deliverables/architecture.md")
        assert response.status_code == 409
        assert error_of(response)["code"] == "wrong_stage"

    def test_r62_control_over_a_non_versioned_store_the_bundle_is_cached(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """v1 behaviour unchanged, and the control for "one render per
        download": the in-process path renders once and serves from memory."""
        http = TestClient(create_hosted_app(InMemorySessionStore()))
        session_id = to_complete(http)["session_id"]
        rendered: list[str] = []
        real = api.build_bundle

        def counting(session: Session, source: Any) -> Any:
            rendered.append(session.session_id)
            return real(session, source)

        monkeypatch.setattr(api, "build_bundle", counting)
        http.post(f"/api/sessions/{session_id}/deliverables")
        for name in DELIVERABLES:
            assert http.get(f"/api/sessions/{session_id}/deliverables/{name}").status_code == 200
        assert rendered == [session_id]


class TestStoreOutageDuringCreateR55:
    """R55 (d) against the real store: which client calls happen, and what
    is left in the table."""

    def test_r55d_a_new_session_is_at_version_2_when_the_response_is_sent(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        session_id = create_session(hosted_http(double))["session_id"]
        assert double.operations() == ["update_item", "update_item"]
        assert double.items[session_id]["version"] == {"N": "2"}
        assert all("ConditionExpression" not in kwargs for _, kwargs in double.calls)

    def test_r55d_a_failed_second_put_deletes_the_reservation(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        failing = ScriptedFailureClient(
            double,
            lambda operation, index: DoubleClientError("ThrottlingException")
            if index == 1
            else None,
        )
        response = hosted_http(failing).post("/api/sessions")
        assert response.status_code == 503 and response.json() == UNAVAILABLE_BODY
        assert failing.attempts == ["update_item", "update_item", "delete_item"]
        assert double.items == {}

    def test_r55d_if_the_delete_fails_too_the_empty_reservation_stays(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        failing = ScriptedFailureClient(
            double,
            lambda operation, index: DoubleClientError("ThrottlingException")
            if index >= 1
            else None,
        )
        response = hosted_http(failing).post("/api/sessions")
        assert response.status_code == 503 and response.json() == UNAVAILABLE_BODY
        assert failing.failures == ["update_item", "delete_item"]
        assert len(double.items) == 1
        (item,) = double.items.values()
        assert item["version"] == {"N": "1"}
        assert Session.model_validate_json(item["payload"]["S"]).transcript == []
