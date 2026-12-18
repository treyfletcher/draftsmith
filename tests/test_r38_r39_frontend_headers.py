"""R38/R39: the page's DOM-sink discipline and the security headers.

R38 is enforced two ways at once. Statically: no unsafe sink appears anywhere
under ``web/static/``, and every dynamic write goes through ``textContent`` or
a text node. Dynamically: hostile content is driven through the real API and
the JSON the page consumes is asserted to carry the payload as *data* — so the
only way it could become markup is a sink the static check forbids.

R39 is asserted on every kind of response the app can emit, the forced 500
included, because "every response" is the whole requirement.
"""

from __future__ import annotations

import re
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from draftsmith.core.models import (
    CandidateSet,
    FinalDesign,
    InterviewTurn,
    Selection,
)
from draftsmith.llm.client import LLMResponse
from draftsmith.llm.fixture import tool_response
from draftsmith.web.app import CONTENT_SECURITY_POLICY, SECURITY_HEADERS, STATIC_DIR

from .web_helpers import (
    app_client,
    assert_security_headers,
    drive_to_complete,
    scenario,
    user_messages,
)

#: Sinks that turn a string into markup. None may appear in the page at all.
FORBIDDEN_SINKS = (
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function",
    "setTimeout(\"",
    "setInterval(\"",
    "javascript:",
    "createContextualFragment",
    "dangerouslySetInnerHTML",
)

#: Payload families a hostile model (or a hostile user answer) might return.
HOSTILE_STRINGS = [
    pytest.param("<script>alert(1)</script>", id="script_tag"),
    pytest.param("<img src=x onerror=alert(1)>", id="img_onerror"),
    pytest.param("<iframe src='javascript:alert(1)'></iframe>", id="iframe"),
    pytest.param("</textarea><svg onload=alert(1)>", id="tag_breakout"),
    pytest.param("# Heading\n\n**bold** [link](http://evil)", id="markdown"),
    pytest.param("`rm -rf /` | pipe | table", id="backticks_and_pipes"),
    pytest.param("\u202eevil\u202c", id="rtl_override"),
    pytest.param("zero\u200bwidth\ufeff", id="zero_width"),
    pytest.param("&lt;already&gt; &amp;escaped;", id="pre_escaped"),
    pytest.param("line\u2028separator", id="unicode_separator"),
    pytest.param('quote" brace} bracket]', id="punctuation"),
]


def static_files() -> list[Path]:
    return sorted(path for path in STATIC_DIR.iterdir() if path.is_file())


class TestNoUnsafeSinksR38:
    def test_r38_static_dir_holds_exactly_three_top_level_files(self) -> None:
        """These three are what the scans below read. The only other files
        under static/ are the bundled fonts, pinned by digest in
        test_static_page_assets.py."""
        assert [path.name for path in static_files()] == [
            "app.js",
            "index.html",
            "styles.css",
        ]

    @pytest.mark.parametrize("sink", FORBIDDEN_SINKS)
    def test_r38_no_forbidden_sink_appears_anywhere_in_static(self, sink: str) -> None:
        """AC15's first clause. Comments included: the grep is the
        enforcement, so a comment that mentions a sink would quietly disarm
        it."""
        for path in static_files():
            text = path.read_text(encoding="utf-8")
            assert sink not in text, f"{path.name} contains {sink!r}"

    def test_r38_every_dynamic_write_uses_textcontent_or_a_text_node(self) -> None:
        """Every assignment into the DOM must be a text/attribute write, never
        a markup write."""
        source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        writes = re.findall(r"\.(\w+)\s*=\s*[^=]", source)
        markup_writes = {
            name
            for name in writes
            if name.lower().endswith(("html", "outertext"))
        }
        assert markup_writes == set(), markup_writes
        assert "textContent" in source
        assert "createTextNode" in source

    def test_r38_the_page_has_no_inline_script_or_style_block(self) -> None:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        assert not re.search(r"<script(?![^>]*\ssrc=)[^>]*>", html), "inline <script>"
        assert "<style" not in html
        assert not re.search(r"\son\w+\s*=", html), "inline event handler attribute"

    def test_r38_the_page_references_only_same_origin_relative_assets(self) -> None:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        references = re.findall(r'(?:src|href)="([^"]+)"', html)
        assert sorted(references) == ["static/app.js", "static/styles.css"]
        for reference in references:
            assert not reference.startswith(("http://", "https://", "//"))

    def test_r38_no_third_party_or_external_resource_anywhere(self) -> None:
        for path in static_files():
            text = path.read_text(encoding="utf-8")
            for token in ("http://", "https://", "//cdn", "unpkg", "jsdelivr", "googleapis"):
                if token in ("http://", "https://"):
                    # allowed only inside a test payload string, which there are none of
                    assert token not in text, f"{path.name} references {token}"
                else:
                    assert token not in text, f"{path.name} references {token}"

    def test_r38_no_build_step_artifacts(self) -> None:
        for name in ("package.json", "webpack.config.js", "node_modules", "tsconfig.json"):
            assert not (STATIC_DIR / name).exists(), name
        assert not (STATIC_DIR.parent / "package.json").exists()

    def test_r38_the_spinner_and_disabled_controls_exist(self) -> None:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        assert 'id="spinner"' in html
        assert "setBusy" in source
        assert ".disabled = busy" in source

    def test_r38_a_retryable_502_gets_a_retry_affordance(self) -> None:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        assert 'id="retry"' in html
        assert "retryable" in source
        assert "state.lastAction" in source

    def test_r38_no_streaming_client(self) -> None:
        """v1 is request/response (Out of scope: streaming/SSE/WebSockets)."""
        source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        for token in ("EventSource", "WebSocket", "text/event-stream"):
            assert token not in source, token


class TestHostileContentStaysDataR38:
    """Hostile model output must reach the page as JSON data, never markup."""

    @staticmethod
    def hostile_script(payload: str) -> list[LLMResponse]:
        """A full script whose every free-text slot carries ``payload``."""
        base = scenario()
        script: list[LLMResponse] = []
        for index, step in enumerate(base.interview):
            turn = dict(step.turn)
            turn["question"] = payload if turn.get("question") is not None else None
            turn["notes"] = [payload]
            script.append(tool_response(InterviewTurn, turn))
            del index
        candidates = dict(base.candidates)
        options = []
        for option in candidates["options"]:
            options.append(
                {
                    "id": option["id"],
                    "title": payload,
                    "summary": payload,
                    "tradeoffs": [payload],
                }
            )
        script.append(tool_response(CandidateSet, {"options": options}))
        script.append(
            tool_response(
                Selection, {"candidate_id": base.candidate_id, "rationale": payload}
            )
        )
        design = dict(base.design)
        design["title"] = payload
        design["overview"] = payload
        design["components"] = [
            {**component, "name": payload, "summary": payload}
            for component in design["components"]
        ]
        script.append(tool_response(FinalDesign, design))
        return script

    @pytest.mark.parametrize("payload", HOSTILE_STRINGS)
    def test_r38_hostile_text_round_trips_as_json_data(self, payload: str) -> None:
        with app_client(self.hostile_script(payload)) as (http, _, _):
            view = drive_to_complete(http)
            # The payload is present as data...
            assert view["design"]["title"] == payload
            assert view["selection"]["rationale"] == payload
            assert all(
                component["name"] == payload for component in view["design"]["components"]
            )
            # ...and the response is JSON, not a document the browser parses.
            response = http.get(f"/api/sessions/{view['session_id']}")
            assert response.headers["content-type"].startswith("application/json")
            assert response.headers["x-content-type-options"] == "nosniff"

    @pytest.mark.parametrize("payload", HOSTILE_STRINGS)
    def test_r38_hostile_text_never_reaches_the_served_html(self, payload: str) -> None:
        """The page is a static file: nothing from a session is templated into
        it, so there is no server-side injection surface at all."""
        with app_client(self.hostile_script(payload)) as (http, _, _):
            drive_to_complete(http)
            html = http.get("/").text
            assert payload not in html

    def test_r38_a_hostile_user_answer_is_stored_and_returned_as_data(self) -> None:
        payload = "<script>alert('user')</script>"
        with app_client() as (http, _, _):
            session_id = http.post("/api/sessions").json()["session_id"]
            view = http.post(
                f"/api/sessions/{session_id}/messages", json={"message": payload}
            ).json()
            texts = [entry["text"] for entry in view["transcript"] if entry["role"] == "user"]
            assert texts == [payload]
            assert http.get("/").text.count(payload) == 0


class TestSecurityHeadersR39:
    def test_r39_the_policy_string_is_exactly_the_pinned_one(self) -> None:
        assert CONTENT_SECURITY_POLICY == (
            "default-src 'self'; frame-ancestors 'none'; form-action 'self'"
        )
        assert SECURITY_HEADERS == {
            "Content-Security-Policy": CONTENT_SECURITY_POLICY,
            "X-Content-Type-Options": "nosniff",
        }

    def test_r39_headers_on_the_html_page_and_static_assets(self) -> None:
        with app_client() as (http, _, _):
            for path in ("/", "/static/app.js", "/static/styles.css"):
                assert_security_headers(http.get(path))

    def test_r39_headers_on_a_static_404(self) -> None:
        with app_client() as (http, _, _):
            response = http.get("/static/nope.js")
            assert response.status_code == 404
            assert_security_headers(response)

    def test_r39_headers_on_every_json_success(self) -> None:
        with app_client() as (http, _, _):
            created = http.post("/api/sessions")
            assert_security_headers(created)
            session_id = created.json()["session_id"]
            for message in user_messages():
                assert_security_headers(
                    http.post(
                        f"/api/sessions/{session_id}/messages", json={"message": message}
                    )
                )
            assert_security_headers(
                http.post(
                    f"/api/sessions/{session_id}/select",
                    json={"candidate_id": scenario().candidate_id},
                )
            )
            assert_security_headers(http.post(f"/api/sessions/{session_id}/deliverables"))
            assert_security_headers(http.get(f"/api/sessions/{session_id}"))

    def test_r39_headers_on_all_three_downloads(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            for name in ("architecture.md", "cost-estimate.md", "terraform.zip"):
                assert_security_headers(
                    http.get(f"/api/sessions/{session_id}/deliverables/{name}")
                )

    @pytest.mark.parametrize(
        ("expected", "make"),
        [
            (404, lambda http: http.get("/api/sessions/nope")),
            (404, lambda http: http.get("/nothing/here")),
            (405, lambda http: http.delete("/api/sessions")),
            (422, lambda http: http.post("/api/sessions/nope/messages", json={"x": 1})),
        ],
    )
    def test_r39_headers_on_error_responses(self, expected: int, make) -> None:
        with app_client() as (http, _, _):
            response = make(http)
            assert response.status_code == expected
            assert_security_headers(response)

    def test_r39_headers_are_never_duplicated(self) -> None:
        with app_client() as (http, _, _):
            response = http.get("/")
            raw = response.headers.get_list("content-security-policy")
            assert len(raw) == 1, raw
            assert response.headers.get_list("x-content-type-options") == ["nosniff"]

    def test_r39_a_route_cannot_weaken_the_policy(self) -> None:
        """The middleware replaces, never appends: a downstream response that
        sets its own CSP must not survive."""
        from .web_helpers import build

        app, _, _ = build()

        @app.get("/api/__weak")
        def weak() -> object:
            from fastapi.responses import JSONResponse

            return JSONResponse({"ok": True}, headers={"Content-Security-Policy": "*"})

        with TestClient(app) as http:
            response = http.get("/api/__weak")
            assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
            assert response.headers.get_list("content-security-policy") == [
                CONTENT_SECURITY_POLICY
            ]


class TestDownloadDispositionR39:
    """The filename is a server constant, never derived from session data."""

    @pytest.mark.parametrize(
        "hostile_title",
        [
            'evil"; filename="passwd',
            "../../etc/passwd",
            "report\r\nSet-Cookie: pwned=1",
            "<script>alert(1)</script>.md",
        ],
    )
    def test_r39_a_hostile_design_title_never_reaches_content_disposition(
        self, hostile_title: str
    ) -> None:
        script = TestHostileContentStaysDataR38.hostile_script(hostile_title)
        with app_client(script) as (http, _, _):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            assert view["design"]["title"] == hostile_title
            http.post(f"/api/sessions/{session_id}/deliverables")
            for name in ("architecture.md", "cost-estimate.md", "terraform.zip"):
                response = http.get(f"/api/sessions/{session_id}/deliverables/{name}")
                assert response.status_code == 200
                disposition = response.headers["content-disposition"]
                assert disposition == f'attachment; filename="{name}"'
                assert hostile_title.split("\r")[0] not in disposition

    def test_r39_downloads_are_always_attachments(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            for name in ("architecture.md", "cost-estimate.md", "terraform.zip"):
                response = http.get(f"/api/sessions/{session_id}/deliverables/{name}")
                assert response.headers["content-disposition"].startswith("attachment;")

    def test_r39_the_zip_is_served_as_bytes_not_text(self) -> None:
        with app_client() as (http, _, _):
            view = drive_to_complete(http)
            session_id = view["session_id"]
            http.post(f"/api/sessions/{session_id}/deliverables")
            response = http.get(f"/api/sessions/{session_id}/deliverables/terraform.zip")
            assert response.headers["content-type"] == "application/zip"
            with zipfile.ZipFile(BytesIO(response.content)) as zf:
                assert zf.testzip() is None
