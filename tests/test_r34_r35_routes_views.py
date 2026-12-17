"""R34/R35: the pinned route surface and the session view's exact JSON shape.

R35's real content is a *negative*: the view carries transcript and model data
and nothing else — no prompt template, no raw tool-call payload, no traceback.
So the shape is asserted exactly (key sets, not subsets) and the whole response
body is swept for prompt text drawn from the live stage prompts.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from draftsmith.core.models import StageId
from draftsmith.deliverables.bundle import DELIVERABLE_NAMES
from draftsmith.web.api import MAX_MESSAGE_CHARS, SessionView, build_session_view

from .web_helpers import (
    app_client,
    assert_security_headers,
    drive_to_complete,
    drive_to_deliverables,
    drive_to_selection,
    error_of,
    scenario,
    user_messages,
)

#: Every key the R35 view may ever carry.
VIEW_KEYS = {
    "session_id",
    "stage",
    "transcript",
    "question",
    "candidates",
    "selection",
    "design",
    "deliverables",
    "deliverables_ready",
}


def _flatten(routes: object) -> list:
    """Every concrete route, unwrapping this FastAPI version's lazy router
    wrapper so the surface can be enumerated rather than probed."""
    found: list = []
    for route in routes:  # type: ignore[attr-defined]
        inner = getattr(route, "original_router", None)
        if inner is not None:
            found.extend(_flatten(inner.routes))
        elif getattr(route, "path", None) is not None:
            found.append(route)
    return found


class TestRouteSurfaceR34:
    def test_r34_exactly_the_pinned_routes_exist(self) -> None:
        from .web_helpers import build

        app, _, _ = build()
        routes = {
            (route.path, method)
            for route in _flatten(app.routes)
            for method in getattr(route, "methods", None) or set()
            if method not in {"HEAD", "OPTIONS"}
        }
        assert ("/api/sessions", "POST") in routes
        assert ("/api/sessions/{session_id}", "GET") in routes
        assert ("/api/sessions/{session_id}/messages", "POST") in routes
        assert ("/api/sessions/{session_id}/select", "POST") in routes
        assert ("/api/sessions/{session_id}/deliverables", "POST") in routes
        assert ("/api/sessions/{session_id}/deliverables/{name}", "GET") in routes
        assert ("/", "GET") in routes
        api_routes = {entry for entry in routes if entry[0].startswith("/api/")}
        assert len(api_routes) == 6, sorted(api_routes)

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", "/api/sessions"),
            ("DELETE", "/api/sessions/x"),
            ("PUT", "/api/sessions/x"),
            ("POST", "/api/sessions/x"),
            ("GET", "/api/sessions/x/messages"),
            ("GET", "/api/sessions/x/select"),
            ("DELETE", "/api/sessions/x/deliverables"),
        ],
    )
    def test_r34_unpinned_methods_are_refused(self, method: str, path: str) -> None:
        with app_client() as (http, _, _):
            response = http.request(method, path)
            assert response.status_code in {404, 405}, (method, path, response.status_code)
            error_of(response)
            assert_security_headers(response)

    def test_r34_create_returns_201_with_the_first_question(self) -> None:
        with app_client() as (http, llm, _):
            response = http.post("/api/sessions")
            assert response.status_code == 201
            view = response.json()
            assert view["stage"] == "INTERVIEW"
            assert view["question"] == scenario().interview[0].turn["question"]
            assert len(llm.calls) == 1, "the opening turn is one LLM call"

    def test_r34_the_returned_id_is_a_server_generated_uuid4(self) -> None:
        import uuid

        with app_client() as (http, _, store):
            session_id = http.post("/api/sessions").json()["session_id"]
            assert uuid.UUID(session_id).version == 4
            assert store.get(session_id) is not None

    def test_r34_get_returns_the_stored_view(self) -> None:
        with app_client() as (http, _, _):
            created = http.post("/api/sessions").json()
            fetched = http.get(f"/api/sessions/{created['session_id']}")
            assert fetched.status_code == 200
            assert fetched.json() == created

    def test_r34_get_makes_no_llm_call(self) -> None:
        with app_client() as (http, llm, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            before = len(llm.calls)
            http.get(f"/api/sessions/{session_id}")
            assert len(llm.calls) == before

    def test_r34_interview_completion_chains_candidates_in_one_request(self) -> None:
        with app_client() as (http, llm, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            answers = user_messages()
            for message in answers[:-1]:
                view = http.post(
                    f"/api/sessions/{session_id}/messages", json={"message": message}
                ).json()
                assert view["stage"] == "INTERVIEW"
            final = http.post(
                f"/api/sessions/{session_id}/messages", json={"message": answers[-1]}
            )
            assert final.status_code == 200
            view = final.json()
            assert view["stage"] == "SELECTION"
            assert view["candidates"], "the chained CANDIDATES stage must be in the view"
            assert llm.calls[-1].tool_choice == "candidate_set"

    def test_r34_select_chains_selection_and_design_to_complete(self) -> None:
        with app_client() as (http, llm, _):
            view = drive_to_selection(http)
            before = len(llm.calls)
            response = http.post(
                f"/api/sessions/{view['session_id']}/select",
                json={"candidate_id": scenario().candidate_id},
            )
            assert response.status_code == 200
            assert response.json()["stage"] == "COMPLETE"
            assert [call.tool_choice for call in llm.calls[before:]] == [
                "selection",
                "final_design",
            ]

    def test_r34_deliverables_generation_is_idempotent(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            first = http.post(f"/api/sessions/{session_id}/deliverables")
            second = http.post(f"/api/sessions/{session_id}/deliverables")
            assert first.status_code == second.status_code == 200
            assert first.json() == second.json()
            downloads = [
                http.get(f"/api/sessions/{session_id}/deliverables/{name}").content
                for name in DELIVERABLE_NAMES
            ]
            http.post(f"/api/sessions/{session_id}/deliverables")
            again = [
                http.get(f"/api/sessions/{session_id}/deliverables/{name}").content
                for name in DELIVERABLE_NAMES
            ]
            assert downloads == again

    @pytest.mark.parametrize(
        ("name", "media_type"),
        [
            ("architecture.md", "text/markdown; charset=utf-8"),
            ("cost-estimate.md", "text/markdown; charset=utf-8"),
            ("terraform.zip", "application/zip"),
        ],
    )
    def test_r34_downloads_carry_their_content_type_and_disposition(
        self, name: str, media_type: str
    ) -> None:
        with app_client() as (http, _, _):
            view = drive_to_deliverables(http)
            response = http.get(f"/api/sessions/{view['session_id']}/deliverables/{name}")
            assert response.status_code == 200
            assert response.headers["content-type"] == media_type
            assert response.headers["content-disposition"] == f'attachment; filename="{name}"'
            assert response.content

    def test_r34_root_serves_the_chat_page(self) -> None:
        with app_client() as (http, _, _):
            response = http.get("/")
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/html")
            assert "<title>draftsmith</title>" in response.text
            assert_security_headers(response)

    def test_r34_static_assets_are_served(self) -> None:
        with app_client() as (http, _, _):
            for name in ("app.js", "styles.css"):
                response = http.get(f"/static/{name}")
                assert response.status_code == 200, name
                assert_security_headers(response)


class TestSessionViewShapeR35:
    def assert_view_shape(self, view: dict) -> None:
        assert set(view) == VIEW_KEYS, set(view) ^ VIEW_KEYS
        assert isinstance(view["session_id"], str)
        assert view["stage"] in {stage.value for stage in StageId}
        for entry in view["transcript"]:
            assert set(entry) == {"role", "text"}
            assert entry["role"] in {"user", "assistant"}
            assert isinstance(entry["text"], str)

    def test_r35_view_shape_in_interview(self) -> None:
        with app_client() as (http, _, _):
            view = http.post("/api/sessions").json()
            self.assert_view_shape(view)
            assert view["question"] is not None
            assert view["candidates"] is None
            assert view["selection"] is None
            assert view["design"] is None
            assert view["deliverables"] is None
            assert view["deliverables_ready"] is False

    def test_r35_view_shape_in_selection(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_selection(http)
            self.assert_view_shape(view)
            assert view["candidates"] is not None
            for candidate in view["candidates"]:
                assert set(candidate) == {"id", "title", "summary", "tradeoffs"}
            assert view["question"] is None
            assert view["design"] is None
            assert view["selection"] is None

    def test_r35_view_shape_in_complete(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            self.assert_view_shape(view)
            assert set(view["selection"]) == {"candidate_id", "rationale"}
            assert set(view["design"]) == {"title", "overview", "region", "components"}
            for component in view["design"]["components"]:
                assert set(component) == {"name", "kind", "summary"}
            assert view["deliverables"] == list(DELIVERABLE_NAMES)
            assert view["candidates"] is None, "A-j14: candidates only in SELECTION"
            assert view["question"] is None

    def test_r35_deliverables_ready_flips_only_after_generation(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            assert view["deliverables_ready"] is False
            generated = http.post(f"/api/sessions/{view['session_id']}/deliverables").json()
            assert generated["deliverables_ready"] is True
            assert http.get(f"/api/sessions/{view['session_id']}").json()[
                "deliverables_ready"
            ] is True

    def test_r35_transcript_alternates_and_carries_the_answers(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_selection(http)
            texts = [entry["text"] for entry in view["transcript"] if entry["role"] == "user"]
            assert texts == user_messages()

    def test_r35_the_view_model_declares_exactly_these_fields(self) -> None:
        assert set(SessionView.model_fields) == VIEW_KEYS

    def test_r35_the_view_is_frozen(self) -> None:
        from pydantic import ValidationError

        view = build_session_view(
            __import__("draftsmith.core.models", fromlist=["Session"]).Session(session_id="x")
        )
        with pytest.raises(ValidationError):
            view.session_id = "y"  # type: ignore[misc]


class TestNoInternalLeakageR35:
    """R35: prompts, raw payloads and tracebacks never reach a response."""

    def prompt_corpus(self) -> list[str]:
        """Distinctive lines from the live stage prompt templates."""
        prompts = Path("draftsmith/stages/prompts")
        lines: list[str] = []
        for path in sorted(prompts.glob("*.md")):
            for line in path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if len(stripped) > 40 and not stripped.startswith(("#", "-", "*")):
                    lines.append(stripped)
        assert lines, "no prompt text found to check against"
        return lines

    def all_bodies(self, http: TestClient) -> list[str]:
        bodies: list[str] = []
        view = http.post("/api/sessions")
        bodies.append(view.text)
        session_id = view.json()["session_id"]
        for message in user_messages():
            bodies.append(
                http.post(
                    f"/api/sessions/{session_id}/messages", json={"message": message}
                ).text
            )
        bodies.append(
            http.post(
                f"/api/sessions/{session_id}/select",
                json={"candidate_id": scenario().candidate_id},
            ).text
        )
        bodies.append(http.post(f"/api/sessions/{session_id}/deliverables").text)
        bodies.append(http.get(f"/api/sessions/{session_id}").text)
        return bodies

    def test_r35_no_prompt_text_appears_in_any_response(self) -> None:
        corpus = self.prompt_corpus()
        with app_client() as (http, _, _):
            for body in self.all_bodies(http):
                for line in corpus:
                    assert line not in body, line[:60]

    @pytest.mark.parametrize(
        "token",
        [
            "Traceback",
            "File \"/",
            "tool_calls",
            "stop_reason",
            "tool_choice",
            "\"system\"",
            "LLMRequest",
            "ToolCall",
            "input_schema",
            "draftsmith.stages",
        ],
    )
    def test_r35_no_internal_token_appears_in_any_response(self, token: str) -> None:
        with app_client() as (http, _, _):
            for body in self.all_bodies(http):
                assert token not in body, token

    def test_r35_the_view_carries_no_well_architected_prose(self) -> None:
        """A-j14/R35: the design *summary* only; the full review is a
        deliverable, not chat data."""
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            body = str(view)
            assert "well_architected" not in body
            assert "operational_excellence" not in body

    def test_r35_the_view_never_carries_deliverable_bytes(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_deliverables(http)
            assert view["deliverables"] == list(DELIVERABLE_NAMES)
            assert "# " not in str(view["deliverables"])
            assert "PK" not in str(view["deliverables"])


class TestMessageBoundsR34:
    def test_r34_a_message_at_the_cap_is_accepted_by_the_schema(self) -> None:
        """4000 chars is valid; 4001 is not. Asserted at the model so the
        engine's script does not have to absorb a giant answer."""
        from draftsmith.web.api import MessageRequest

        assert MessageRequest(message="x" * MAX_MESSAGE_CHARS).message
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            MessageRequest(message="x" * (MAX_MESSAGE_CHARS + 1))

    def test_r34_max_message_chars_is_4000(self) -> None:
        assert MAX_MESSAGE_CHARS == 4000
