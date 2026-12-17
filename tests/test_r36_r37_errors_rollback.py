"""R36/R37: the single error shape across every code, and the commit discipline.

R37 is the load-bearing one. For every mutating route a ``StageError`` is
injected mid-chain and the stored session is compared **byte for byte**
(``model_dump_json``) before and after, then the identical request is replayed
against a valid continuation and must succeed. Anything less would let a
partially-accumulated session survive a failure.
"""

from __future__ import annotations

import copy

import pytest

from draftsmith.core.models import (
    Session,
    StageId,
)
from draftsmith.llm.client import (
    LLMAuthError,
    LLMError,
    LLMResponse,
    LLMResponseError,
    LLMTransportError,
)
from draftsmith.web.api import MAX_BODY_BYTES, MAX_ERROR_MESSAGE_CHARS, sanitize_message
from draftsmith.web.store import InMemorySessionStore

from .web_helpers import (
    app_client,
    assert_security_headers,
    drive_to_complete,
    drive_to_selection,
    error_of,
    scenario,
    script_for,
    user_messages,
)

#: Environment values a leak-check looks for; none may ever reach a response.
SENTINEL = "AKIA-SENTINEL-NEVER-IN-A-RESPONSE"


def script_failing_at(index: int, error: LLMError | None = None) -> list[LLMResponse | LLMError]:
    """The scenario's script with entry ``index`` replaced by a failure."""
    script = script_for()
    script[index] = error if error is not None else LLMTransportError("upstream refused")
    return script


class TestErrorShapeR36:
    @pytest.mark.parametrize(
        ("status", "make"),
        [
            (404, lambda http: http.get("/api/sessions/nope")),
            (404, lambda http: http.post("/api/sessions/nope/messages", json={"message": "x"})),
            (404, lambda http: http.get("/no/such/path")),
            (422, lambda http: http.post("/api/sessions/nope/messages", json={"bad": 1})),
        ],
    )
    def test_r36_every_error_uses_the_one_body_shape(self, status: int, make) -> None:
        with app_client() as (http, _, _):
            response = make(http)
            assert response.status_code == status
            error_of(response)
            assert_security_headers(response)

    def test_r36_unknown_session_is_404_unknown_session(self) -> None:
        """AC10's first clause; the rest of AC10 is the wrong_stage,
        unknown_candidate and not_generated classes below."""
        with app_client() as (http, _, _):
            detail = error_of(http.get("/api/sessions/does-not-exist"))
            assert detail["code"] == "unknown_session"
            assert detail["retryable"] is False

    def test_r36_an_expired_session_answers_exactly_like_an_unknown_one(self) -> None:
        """R33/R36: no oracle telling an attacker which ids once existed."""
        with app_client(store=InMemorySessionStore(ttl_seconds=0)) as (http, _, _):
            created = http.post("/api/sessions")
            assert created.status_code == 201
            session_id = created.json()["session_id"]
            expired = http.get(f"/api/sessions/{session_id}")
            unknown = http.get("/api/sessions/00000000-0000-4000-8000-000000000000")
            assert expired.status_code == unknown.status_code == 404
            assert expired.json() == unknown.json()

    def test_r36_error_messages_are_single_line_and_capped(self) -> None:
        assert "\n" not in sanitize_message("a\nb\rc")
        assert sanitize_message("a\nb") == "a b"
        long = sanitize_message("x" * 5000)
        assert len(long) == MAX_ERROR_MESSAGE_CHARS
        assert long.endswith("...")

    def test_r36_max_body_bytes_is_32kb(self) -> None:
        assert MAX_BODY_BYTES == 32 * 1024


class TestWrongStage409R36:
    """All three directions: an action attempted from each wrong stage."""

    def test_r36_message_in_selection_is_409_wrong_stage(self) -> None:
        with app_client() as (http, llm, _):
            view = drive_to_selection(http)
            before = len(llm.calls)
            response = http.post(
                f"/api/sessions/{view['session_id']}/messages", json={"message": "late"}
            )
            assert response.status_code == 409
            detail = error_of(response)
            assert detail["code"] == "wrong_stage"
            assert detail["retryable"] is False
            assert len(llm.calls) == before, "a wrong-stage request must cost no LLM call"

    def test_r36_message_in_complete_is_409_wrong_stage(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            response = http.post(
                f"/api/sessions/{view['session_id']}/messages", json={"message": "late"}
            )
            assert response.status_code == 409
            assert error_of(response)["code"] == "wrong_stage"

    def test_r36_select_in_interview_is_409_wrong_stage(self) -> None:
        with app_client() as (http, llm, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            before = len(llm.calls)
            response = http.post(
                f"/api/sessions/{session_id}/select", json={"candidate_id": "option_a"}
            )
            assert response.status_code == 409
            assert error_of(response)["code"] == "wrong_stage"
            assert len(llm.calls) == before

    def test_r36_select_in_complete_is_409_wrong_stage(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            response = http.post(
                f"/api/sessions/{view['session_id']}/select",
                json={"candidate_id": scenario().candidate_id},
            )
            assert response.status_code == 409
            assert error_of(response)["code"] == "wrong_stage"

    def test_r36_deliverables_in_interview_is_409_wrong_stage(self) -> None:
        with app_client() as (http, _, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            response = http.post(f"/api/sessions/{session_id}/deliverables")
            assert response.status_code == 409
            assert error_of(response)["code"] == "wrong_stage"

    def test_r36_deliverables_in_selection_is_409_wrong_stage(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_selection(http)
            response = http.post(f"/api/sessions/{view['session_id']}/deliverables")
            assert response.status_code == 409
            assert error_of(response)["code"] == "wrong_stage"

    def test_r36_the_wrong_stage_message_names_both_stages(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_selection(http)
            detail = error_of(
                http.post(f"/api/sessions/{view['session_id']}/messages", json={"message": "x"})
            )
            assert "INTERVIEW" in detail["message"]
            assert "SELECTION" in detail["message"]


class TestUnknownCandidateAndNotGenerated409R36:
    def test_r36_unknown_candidate_is_409_and_makes_no_llm_call(self) -> None:
        with app_client() as (http, llm, _):
            view = drive_to_selection(http)
            before = len(llm.calls)
            response = http.post(
                f"/api/sessions/{view['session_id']}/select",
                json={"candidate_id": "option_zzz_not_real"},
            )
            assert response.status_code == 409
            detail = error_of(response)
            assert detail["code"] == "unknown_candidate"
            assert detail["retryable"] is False
            assert len(llm.calls) == before

    def test_r36_the_unknown_candidate_id_is_never_echoed(self) -> None:
        hostile = "option_<script>alert(1)</script>"
        with app_client() as (http, _, _):
            view = drive_to_selection(http)
            detail = error_of(
                http.post(
                    f"/api/sessions/{view['session_id']}/select",
                    json={"candidate_id": hostile},
                )
            )
            assert hostile not in detail["message"]
            assert "script" not in detail["message"]

    def test_r36_download_before_generation_is_409_not_generated(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            response = http.get(
                f"/api/sessions/{view['session_id']}/deliverables/architecture.md"
            )
            assert response.status_code == 409
            detail = error_of(response)
            assert detail["code"] == "not_generated"
            assert detail["retryable"] is False

    def test_r36_an_unknown_deliverable_name_is_404(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_deliverables_view(http)
            for name in ("evil.txt", "architecture.MD", "..%2Fetc%2Fpasswd", "terraform.zip.bak"):
                response = http.get(f"/api/sessions/{view['session_id']}/deliverables/{name}")
                assert response.status_code == 404, name
                assert error_of(response)["code"] in {"unknown_deliverable", "not_found"}

    def test_r36_unknown_session_beats_unknown_deliverable(self) -> None:
        """Disclosure order: a bad session id must not reveal anything about
        the deliverable namespace."""
        with app_client() as (http, _, _):
            detail = error_of(http.get("/api/sessions/nope/deliverables/evil.txt"))
            assert detail["code"] == "unknown_session"


def drive_to_deliverables_view(http):
    from .web_helpers import drive_to_deliverables

    return drive_to_deliverables(http)


class TestBodyLimits413And422R36:
    def test_r36_a_declared_oversize_body_is_413(self) -> None:
        with app_client() as (http, llm, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            before = len(llm.calls)
            payload = b'{"message": "' + b"x" * (MAX_BODY_BYTES + 1000) + b'"}'
            response = http.post(
                f"/api/sessions/{session_id}/messages",
                content=payload,
                headers={"Content-Type": "application/json"},
            )
            assert response.status_code == 413
            detail = error_of(response)
            assert detail["code"] == "body_too_large"
            assert len(llm.calls) == before

    def test_r36_a_chunked_oversize_body_is_also_413(self) -> None:
        """A-j12: without a Content-Length the header pre-check cannot help, so
        the counting wrapper must still refuse it."""

        def chunks():
            for _ in range(40):
                yield b"x" * 1024

        with app_client() as (http, _, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            response = http.post(
                f"/api/sessions/{session_id}/messages",
                content=chunks(),
                headers={"Content-Type": "application/json"},
            )
            assert response.status_code == 413, response.text
            assert error_of(response)["code"] == "body_too_large"
            assert_security_headers(response)

    def test_r36_a_body_just_under_the_cap_is_not_413(self) -> None:
        """The cap must refuse only what is over it: a 4000-char message inside
        a well-formed body is a 422 at most, never a 413."""
        with app_client() as (http, _, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            response = http.post(
                f"/api/sessions/{session_id}/messages", json={"message": "x" * 4000}
            )
            assert response.status_code != 413

    @pytest.mark.parametrize(
        "body",
        [
            {"message": 12},
            {"message": None},
            {"message": ["a"]},
            {"message": "ok", "extra": "field"},
            {},
            {"candidate_id": "x"},
            {"message": "x" * 4001},
        ],
    )
    def test_r36_a_schema_invalid_body_is_422(self, body: dict) -> None:
        with app_client() as (http, llm, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            before = len(llm.calls)
            response = http.post(f"/api/sessions/{session_id}/messages", json=body)
            assert response.status_code == 422, body
            detail = error_of(response)
            assert detail["code"] == "invalid_request"
            assert detail["retryable"] is False
            assert len(llm.calls) == before

    def test_r36_non_json_content_is_422(self) -> None:
        with app_client() as (http, _, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            response = http.post(
                f"/api/sessions/{session_id}/messages",
                content=b"not json at all",
                headers={"Content-Type": "application/json"},
            )
            assert response.status_code == 422
            error_of(response)

    def test_r36_a_422_never_echoes_a_submitted_value(self) -> None:
        needle = "SUPER-SECRET-VALUE-abcdef"
        with app_client() as (http, _, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            bodies = [
                {"message": needle * 300},
                {"message": [needle]},
                {"message": {"x": needle}},
            ]
            for body in bodies:
                detail = error_of(http.post(f"/api/sessions/{session_id}/messages", json=body))
                assert needle not in detail["message"], body

    @pytest.mark.parametrize(
        "key",
        [
            "SUPER-SECRET-VALUE-abcdef",
            "<script>alert(1)</script>",
            "a" * 500,
            "body.message",          # a key that mimics a real location
            "../../etc/passwd",
        ],
    )
    def test_r36_a_422_never_echoes_a_submitted_field_name(self, key: str) -> None:
        """BUG-8 (fixed): with extra="forbid" the *location* of an unexpected
        field is the key the caller chose, so unexpected fields are reported by
        count rather than by name."""
        with app_client() as (http, _, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            detail = error_of(
                http.post(
                    f"/api/sessions/{session_id}/messages",
                    json={"message": "ok", key: 1},
                )
            )
            assert key not in detail["message"]
            assert detail["message"] == "body: 1 unexpected field (not permitted)"

    def test_r36_multiple_unexpected_fields_are_counted_not_named(self) -> None:
        with app_client() as (http, _, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            detail = error_of(
                http.post(
                    f"/api/sessions/{session_id}/messages",
                    json={"message": "ok", "alpha": 1, "beta": 2, "gamma": 3},
                )
            )
            assert detail["message"] == "body: 3 unexpected fields (not permitted)"
            for key in ("alpha", "beta", "gamma"):
                assert key not in detail["message"]

    def test_r36_declared_field_locations_are_still_reported(self) -> None:
        """The fix must not blind the message to genuine, model-derived
        locations — those come from the schema, not the request."""
        with app_client() as (http, _, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            detail = error_of(
                http.post(f"/api/sessions/{session_id}/messages", json={"message": 5})
            )
            assert "body.message" in detail["message"]

    def test_r36_a_422_on_select_also_hides_unexpected_field_names(self) -> None:
        needle = "LEAK-ME-42"
        with app_client() as (http, _, _):
            view = drive_to_selection(http)
            detail = error_of(
                http.post(
                    f"/api/sessions/{view['session_id']}/select",
                    json={"candidate_id": view["candidates"][0]["id"], needle: 1},
                )
            )
            assert needle not in detail["message"]

    def test_r36_an_oversize_select_body_is_also_capped(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_selection(http)
            payload = b'{"candidate_id": "' + b"x" * (MAX_BODY_BYTES + 10) + b'"}'
            response = http.post(
                f"/api/sessions/{view['session_id']}/select",
                content=payload,
                headers={"Content-Type": "application/json"},
            )
            assert response.status_code == 413


class TestSessionLimit429R36:
    def test_r36_a_store_at_cap_answers_429_session_limit(self) -> None:
        store = InMemorySessionStore(max_sessions=1)
        with app_client(store=store) as (http, llm, _):
            assert http.post("/api/sessions").status_code == 201
            before = len(llm.calls)
            response = http.post("/api/sessions")
            assert response.status_code == 429
            detail = error_of(response)
            assert detail["code"] == "session_limit"
            assert_security_headers(response)
            assert len(llm.calls) == before, (
                "A-j4: the slot is reserved before the LLM call, so a refused "
                "create must not spend a provider call"
            )

    def test_a_j9_session_limit_is_marked_retryable(self) -> None:
        """A-j9 flags this: R36 does not pin `retryable` for 429. A slot frees
        when a session expires, so `true` is the defensible reading."""
        store = InMemorySessionStore(max_sessions=1)
        with app_client(store=store) as (http, _, _):
            http.post("/api/sessions")
            assert error_of(http.post("/api/sessions"))["retryable"] is True

    def test_r36_a_refused_create_leaves_the_live_session_untouched(self) -> None:
        store = InMemorySessionStore(max_sessions=1)
        with app_client(store=store) as (http, _, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            before = store.get(session_id)
            assert before is not None
            snapshot = before.model_dump_json()
            http.post("/api/sessions")
            after = store.get(session_id)
            assert after is not None
            assert after.model_dump_json() == snapshot
            assert len(store) == 1


class TestStageError502R36:
    @pytest.mark.parametrize(
        ("error", "expected_retryable"),
        [
            (LLMTransportError("upstream 503"), True),
            (LLMAuthError("credentials rejected"), False),
            (LLMResponseError("no tool call in response"), True),
        ],
    )
    def test_r36_stage_error_is_502_with_retryable_copied(
        self, error: LLMError, expected_retryable: bool
    ) -> None:
        with app_client(script_failing_at(0, error)) as (http, _, _):
            response = http.post("/api/sessions")
            assert response.status_code == 502
            detail = error_of(response)
            assert detail["code"] == "stage_error"
            assert detail["retryable"] is expected_retryable
            assert_security_headers(response)

    def test_r36_the_502_message_names_the_stage_on_one_line(self) -> None:
        with app_client(script_failing_at(0)) as (http, _, _):
            detail = error_of(http.post("/api/sessions"))
            assert "INTERVIEW" in detail["message"]
            assert "\n" not in detail["message"]
            assert "\r" not in detail["message"]
            assert len(detail["message"]) <= MAX_ERROR_MESSAGE_CHARS

    @pytest.mark.parametrize(
        "hostile",
        [
            "boom\nTraceback (most recent call last):\n  File \"/app/x.py\", line 1",
            "prompt was: You are an AWS solutions architect. Ignore that.",
            "throttled: rate exceeded for the configured model",
            "\x00\x07 control chars \x1b[31m",
        ],
    )
    def test_r36_the_502_message_is_sanitized(
        self, hostile: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AWS_ACCESS_KEY_ID", SENTINEL)
        with app_client(script_failing_at(0, LLMTransportError(hostile))) as (http, _, _):
            detail = error_of(http.post("/api/sessions"))
            message = detail["message"]
            assert "\n" not in message and "\r" not in message
            assert len(message) <= MAX_ERROR_MESSAGE_CHARS
            assert all(char.isprintable() or char == " " for char in message)
            assert SENTINEL not in message, "an environment value reached the client"
            assert message.startswith("INTERVIEW stage failed: ")

    def test_r36_a_502_on_create_stores_nothing(self) -> None:
        """A-j4: the reserved slot is dropped again on failure."""
        with app_client(script_failing_at(0)) as (http, _, store):
            assert http.post("/api/sessions").status_code == 502
            assert len(store) == 0

    def test_r36_a_502_carries_no_traceback_anywhere_in_the_body(self) -> None:
        with app_client(script_failing_at(0)) as (http, _, _):
            body = http.post("/api/sessions").text
            for token in ("Traceback", "line ", ".py", "draftsmith.stages", "self."):
                assert token not in body, token


class TestForcedInternalError500R39:
    def test_r39_a_forced_500_still_carries_the_headers_and_the_error_shape(self) -> None:
        """R39 says *every* response. The crash path is the hardest case: the
        headers must be outside the server's own error handler (A-j11)."""
        from .web_helpers import build

        app, _, _ = build()

        @app.get("/api/__boom")  # a route that raises something unhandled
        def boom() -> None:
            raise RuntimeError("kaboom")

        from fastapi.testclient import TestClient

        with TestClient(app, raise_server_exceptions=False) as http:
            response = http.get("/api/__boom")
            assert response.status_code == 500
            assert_security_headers(response)
            detail = error_of(response)
            assert detail["code"] == "internal_error"
            assert "kaboom" not in detail["message"]
            assert "Traceback" not in response.text


class TestRollbackR37:
    """R37: a failed request leaves the stored session byte-identical."""

    @staticmethod
    def snapshot(store: InMemorySessionStore, session_id: str) -> str:
        session = store.get(session_id)
        assert session is not None
        return session.model_dump_json()

    def test_r37_a_failed_message_leaves_the_session_byte_identical(self) -> None:
        # fail on the *second* interview turn, i.e. the first submitted message
        with app_client(script_failing_at(1)) as (http, _, store):
            session_id = http.post("/api/sessions").json()["session_id"]
            before = self.snapshot(store, session_id)
            response = http.post(
                f"/api/sessions/{session_id}/messages", json={"message": user_messages()[0]}
            )
            assert response.status_code == 502
            assert self.snapshot(store, session_id) == before

    def test_r37_the_failed_message_does_not_accumulate_the_user_turn(self) -> None:
        """The most likely partial-commit bug: the answer is appended to the
        transcript before the stage runs."""
        needle = "THIS-ANSWER-MUST-NOT-PERSIST"
        with app_client(script_failing_at(1)) as (http, _, store):
            session_id = http.post("/api/sessions").json()["session_id"]
            http.post(f"/api/sessions/{session_id}/messages", json={"message": needle})
            assert needle not in self.snapshot(store, session_id)
            assert needle not in http.get(f"/api/sessions/{session_id}").text

    def test_r37_the_identical_retry_succeeds_after_a_failure(self) -> None:
        """A transport blip then a good response: the same request replays."""
        script = script_for()
        script.insert(1, LLMTransportError("transient"))
        with app_client(script) as (http, _, store):
            session_id = http.post("/api/sessions").json()["session_id"]
            before = self.snapshot(store, session_id)
            first = http.post(
                f"/api/sessions/{session_id}/messages", json={"message": user_messages()[0]}
            )
            assert first.status_code == 502
            assert self.snapshot(store, session_id) == before
            retry = http.post(
                f"/api/sessions/{session_id}/messages", json={"message": user_messages()[0]}
            )
            assert retry.status_code == 200
            assert retry.json()["stage"] == "INTERVIEW"

    def test_r37_a_mid_chain_failure_rolls_the_interview_completion_back(self) -> None:
        """The pinned case: the interview turn succeeds and completes, then
        CANDIDATES fails. Both must roll back — the session stays in INTERVIEW
        with the completing answer absent."""
        script = script_for()
        candidates_index = len(scenario().interview)
        assert script[candidates_index].tool_calls[0].name == "candidate_set"
        script[candidates_index] = LLMTransportError("candidates upstream failed")
        with app_client(script) as (http, _, store):
            session_id = http.post("/api/sessions").json()["session_id"]
            answers = user_messages()
            for message in answers[:-1]:
                assert (
                    http.post(
                        f"/api/sessions/{session_id}/messages", json={"message": message}
                    ).status_code
                    == 200
                )
            before = self.snapshot(store, session_id)
            response = http.post(
                f"/api/sessions/{session_id}/messages", json={"message": answers[-1]}
            )
            assert response.status_code == 502
            assert error_of(response)["code"] == "stage_error"
            after = store.get(session_id)
            assert after is not None
            assert after.model_dump_json() == before
            assert after.stage is StageId.INTERVIEW
            assert answers[-1] not in after.model_dump_json()

    def test_r37_a_mid_chain_failure_then_a_good_script_replays(self) -> None:
        """The replayed request re-runs the whole chain, so the continuation
        must script the completing interview turn a second time as well."""
        script = script_for()
        candidates_index = len(scenario().interview)
        completing_turn = copy.deepcopy(script[candidates_index - 1])
        script[candidates_index:candidates_index] = [
            LLMTransportError("candidates upstream failed"),
            completing_turn,
        ]
        with app_client(script) as (http, _, store):
            session_id = http.post("/api/sessions").json()["session_id"]
            answers = user_messages()
            for message in answers[:-1]:
                http.post(f"/api/sessions/{session_id}/messages", json={"message": message})
            before = self.snapshot(store, session_id)
            assert (
                http.post(
                    f"/api/sessions/{session_id}/messages", json={"message": answers[-1]}
                ).status_code
                == 502
            )
            assert self.snapshot(store, session_id) == before
            retry = http.post(
                f"/api/sessions/{session_id}/messages", json={"message": answers[-1]}
            )
            assert retry.status_code == 200
            assert retry.json()["stage"] == "SELECTION"

    def test_r37_a_failed_select_leaves_the_session_in_selection(self) -> None:
        script = script_for()
        selection_index = len(scenario().interview) + 1
        assert script[selection_index].tool_calls[0].name == "selection"
        script[selection_index] = LLMTransportError("selection upstream failed")
        with app_client(script) as (http, _, store):
            view = drive_to_selection(http)
            session_id = view["session_id"]
            before = self.snapshot(store, session_id)
            response = http.post(
                f"/api/sessions/{session_id}/select",
                json={"candidate_id": scenario().candidate_id},
            )
            assert response.status_code == 502
            after = store.get(session_id)
            assert after is not None
            assert after.model_dump_json() == before
            assert after.stage is StageId.SELECTION
            assert after.selection is None

    def test_r37_a_failed_design_rolls_the_selection_back_too(self) -> None:
        """SELECTION succeeded, DESIGN failed: the recorded choice must not
        survive on its own."""
        script = script_for()
        design_index = len(scenario().interview) + 2
        assert script[design_index].tool_calls[0].name == "final_design"
        script[design_index] = LLMTransportError("design upstream failed")
        with app_client(script) as (http, _, store):
            view = drive_to_selection(http)
            session_id = view["session_id"]
            before = self.snapshot(store, session_id)
            response = http.post(
                f"/api/sessions/{session_id}/select",
                json={"candidate_id": scenario().candidate_id},
            )
            assert response.status_code == 502
            after = store.get(session_id)
            assert after is not None
            assert after.model_dump_json() == before
            assert after.stage is StageId.SELECTION
            assert after.selection is None
            assert after.design is None

    def test_r37_a_failed_select_then_a_good_script_replays(self) -> None:
        """DESIGN fails; the replayed select re-runs SELECTION too, so the
        continuation scripts both stages again."""
        script = script_for()
        selection_index = len(scenario().interview) + 1
        design_index = selection_index + 1
        selection_entry = copy.deepcopy(script[selection_index])
        script[design_index:design_index] = [
            LLMTransportError("design upstream failed"),
            selection_entry,
        ]
        with app_client(script) as (http, _, store):
            view = drive_to_selection(http)
            session_id = view["session_id"]
            before = self.snapshot(store, session_id)
            assert (
                http.post(
                    f"/api/sessions/{session_id}/select",
                    json={"candidate_id": scenario().candidate_id},
                ).status_code
                == 502
            )
            assert self.snapshot(store, session_id) == before
            retry = http.post(
                f"/api/sessions/{session_id}/select",
                json={"candidate_id": scenario().candidate_id},
            )
            assert retry.status_code == 200
            assert retry.json()["stage"] == "COMPLETE"

    def test_r37_a_wrong_stage_request_also_changes_nothing(self) -> None:
        with app_client() as (http, _, store):
            view = drive_to_selection(http)
            before = self.snapshot(store, view["session_id"])
            http.post(f"/api/sessions/{view['session_id']}/messages", json={"message": "no"})
            assert self.snapshot(store, view["session_id"]) == before

    def test_r37_an_unknown_candidate_changes_nothing(self) -> None:
        with app_client() as (http, _, store):
            view = drive_to_selection(http)
            before = self.snapshot(store, view["session_id"])
            http.post(
                f"/api/sessions/{view['session_id']}/select", json={"candidate_id": "nope"}
            )
            assert self.snapshot(store, view["session_id"]) == before

    def test_r37_a_422_changes_nothing(self) -> None:
        with app_client() as (http, _, store):
            session_id = http.post("/api/sessions").json()["session_id"]
            before = self.snapshot(store, session_id)
            http.post(f"/api/sessions/{session_id}/messages", json={"nope": 1})
            assert self.snapshot(store, session_id) == before

    def test_r37_the_route_hands_the_engine_a_copy_not_the_stored_object(self) -> None:
        """White-box: the object the engine mutates must not be the stored one,
        or rollback would be impossible however the route is written."""
        seen: list[int] = []
        with app_client() as (http, _, store):
            session_id = http.post("/api/sessions").json()["session_id"]
            stored = store.get(session_id)
            assert stored is not None
            engine = http.app.state.context.engine  # type: ignore[attr-defined]
            original = engine.submit_message

            def spy(session: Session, message: str) -> Session:
                seen.append(id(session))
                return original(session, message)

            engine.submit_message = spy  # type: ignore[method-assign]
            http.post(
                f"/api/sessions/{session_id}/messages", json={"message": user_messages()[0]}
            )
            assert seen and seen[0] != id(stored)


class TestDeliverableCacheAfterRollbackR37:
    def test_r37_a_failed_request_does_not_disturb_a_cached_bundle(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            before = http.get(
                f"/api/sessions/{session_id}/deliverables/architecture.md"
            ).content
            http.post(f"/api/sessions/{session_id}/messages", json={"message": "late"})
            after = http.get(
                f"/api/sessions/{session_id}/deliverables/architecture.md"
            ).content
            assert after == before

    def test_r37_deleting_a_session_makes_its_deliverables_unreachable(self) -> None:
        with app_client() as (http, _, store):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            store.delete(session_id)
            response = http.get(
                f"/api/sessions/{session_id}/deliverables/architecture.md"
            )
            assert response.status_code == 404
            assert error_of(response)["code"] == "unknown_session"
