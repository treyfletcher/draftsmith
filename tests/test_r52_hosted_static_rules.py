"""R52 (a) and (b), third amendment (AC17, BUG-12, S35, S39): hosted mode's two static rules.

(a) **No HTML under ``/static/``.** In hosted mode a request that the static
handler would answer with a file whose name ends ``.html`` or ``.htm`` (any
case) is a 404 in the R36 shape. The rule is decided on the file, so every
spelling that reaches ``index.html`` is refused — and so is any HTML file
added later. Before the fix, ``/static/index.html`` served the unmodified page,
localhost banner and all (BUG-12, fixed in ``a766fd9``).

(b) **No redirects.** In hosted mode nothing is answered 301/302/303/307/308
or carries ``Location``; what the framework would redirect for a trailing
slash is a 404 in the R36 shape instead (S39, fixed in ``d5248b1``).

Both rules are hosted-only. Each test here has its localhost control, which
also shows the request really does reach the file or the redirect when the
rule is absent — so a 404 in hosted mode is the rule, not a request that
never found anything.

Spellings that ``httpx`` would normalise before sending go in as raw ASGI
scopes (``asgi_request``) or as Function URL events.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient

from draftsmith.web.app import create_app
from draftsmith.web.hosted import create_hosted_app
from draftsmith.web.provider import DemoLLMClient, create_app_from_env
from draftsmith.web.store import InMemorySessionStore

from .dynamo_double import InMemoryDynamoClient
from .hosted_helpers import (
    CANDIDATES,
    HOSTED_ENVIRON,
    HOSTED_FIXED_HEADERS,
    NO_STORE,
    STATIC_CACHE,
    STATIC_DIR,
    asgi_request,
    create_session,
    decoded_body,
    double,  # noqa: F401 - a fixture
    entry_module,
    function_url_event,
    hosted_app,
    hosted_http,
    to_generated,
)

INDEX_BYTES = (STATIC_DIR / "index.html").read_bytes()
NOT_FOUND = b'{"error":{"code":"not_found","message":"Not Found","retryable":false}}'
REDIRECTS = {301, 302, 303, 307, 308}


@pytest.fixture()
def entry(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    yield from entry_module(monkeypatch)


def is_html_name(name: str) -> bool:
    """This test's own reading of R52 (a): the file name ends ``.html`` or
    ``.htm``, compared case-insensitively. Not imported from the code."""
    return name.lower().endswith((".html", ".htm"))


def assert_refused(
    status: int, headers: dict[str, str], body: bytes, *, head: bool = False
) -> None:
    """A hosted R52 refusal: 404, the R36 ``not_found`` body, the hosted
    headers, ``no-store``, no ``Location``, nothing of the page.

    For HEAD the body is the R36 body or nothing: the app writes the same
    body as for GET (v1 behaviour), an HTTP server drops it, and the Lambda
    adapter passes it through — which the edge drops for HEAD."""
    assert status == 404, (status, body[:120])
    lowered = {name.lower(): value for name, value in headers.items()}
    assert "location" not in lowered
    assert lowered["cache-control"] == NO_STORE
    for name, value in HOSTED_FIXED_HEADERS.items():
        assert lowered[name] == value, name
    if head:
        assert body in (b"", NOT_FOUND)
    else:
        assert body == NOT_FOUND
    assert b"<!DOCTYPE" not in body and b"posture" not in body


def raw_headers(response: Any) -> dict[str, str]:
    return dict(response.headers)


# --- R52 (a): /static/index.html, however it is spelled ------------------------------------

RAW_SPELLINGS = {
    "plain": "/static/index.html",
    "dot-segment": "/static/./index.html",
    "doubled-slash": "/static//index.html",
    "through-fonts": "/static/fonts/../index.html",
    "encoded-letter": "/static/%69ndex.html",
    "encoded-dot": "/static/index%2Ehtml",
    "encoded-dot-lower": "/static/index%2ehtml",
    "all-encoded": "/static/%69%6e%64%65%78%2e%68%74%6d%6c",
    "dot-dot-back-in": "/static/../static/index.html",
}


class TestNoHtmlUnderStaticR52a:
    @pytest.mark.parametrize("name", sorted(RAW_SPELLINGS))
    def test_ac17_every_spelling_of_index_html_is_a_404_in_hosted_mode(
        self, double: InMemoryDynamoClient, name: str  # noqa: F811
    ) -> None:
        response = asgi_request(hosted_app(double), "GET", RAW_SPELLINGS[name])
        assert_refused(response.status, dict(response.headers), response.body)

    @pytest.mark.parametrize(
        "name", [name for name in sorted(RAW_SPELLINGS) if name != "dot-dot-back-in"]
    )
    def test_ac17_control_every_such_spelling_reaches_the_file_in_localhost_mode(
        self, name: str
    ) -> None:
        """The same raw requests to a localhost app are answered with the
        file's bytes — so each spelling really does resolve to ``index.html``,
        and its hosted 404 is the rule. (``/static/../static/index.html`` is
        left out: it leaves the mount, and the router 404s it in both modes.)"""
        app = create_app_from_env({}, InMemorySessionStore())
        response = asgi_request(app, "GET", RAW_SPELLINGS[name])
        assert response.status == 200
        assert response.body == INDEX_BYTES

    def test_ac17_with_a_query_string_head_and_if_none_match(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        localhost = TestClient(create_app_from_env({}, InMemorySessionStore()))
        etag = localhost.get("/static/index.html").headers["etag"]
        conditional = localhost.get("/static/index.html", headers={"If-None-Match": etag})
        assert conditional.status_code == 304, "control: the tag is the file's, and it is honoured"
        assert localhost.head("/static/index.html").status_code == 200

        http = hosted_http(double)
        for response, head in (
            (http.get("/static/index.html?v=1&static=1"), False),
            (http.get("/static/index.html?"), False),
            (http.head("/static/index.html"), True),
            (http.get("/static/index.html", headers={"If-None-Match": etag}), False),
            (http.head("/static/index.html", headers={"If-None-Match": etag}), True),
            (
                http.get(
                    "/static/index.html",
                    headers={"If-Modified-Since": "Sat, 01 Jan 2000 00:00:00 GMT"},
                ),
                False,
            ),
            (http.get("/static/index.html", headers={"Range": "bytes=0-99"}), False),
        ):
            assert_refused(response.status_code, raw_headers(response), response.content, head=head)

    @pytest.mark.parametrize("name", sorted(RAW_SPELLINGS))
    def test_ac17_and_through_a_function_url_event(
        self, entry: ModuleType, double: InMemoryDynamoClient, name: str  # noqa: F811
    ) -> None:
        from urllib.parse import unquote

        handler = entry.create_handler(HOSTED_ENVIRON, double)
        raw = RAW_SPELLINGS[name]
        for delivered in (raw, unquote(raw)):
            result = handler(function_url_event("GET", raw, path=delivered), None)
            assert_refused(result["statusCode"], result["headers"], decoded_body(result))

    def test_ac17_get_slash_is_still_the_one_url_that_serves_the_page(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        response = hosted_http(double).get("/")
        assert response.status_code == 200
        assert b'<p class="posture">Public demo' in response.content


@pytest.fixture()
def html_copy(tmp_path: Path) -> Path:
    """The real static directory plus HTML files the rule must refuse and
    look-alikes it must serve."""
    target = tmp_path / "static"
    shutil.copytree(STATIC_DIR, target)
    (target / "extra.html").write_text("<p>extra zq-html-1</p>", encoding="utf-8")
    (target / "EXTRA.HTM").write_text("<p>EXTRA zq-html-2</p>", encoding="utf-8")
    (target / "fonts" / "page.Html").write_text("<p>page zq-html-3</p>", encoding="utf-8")
    (target / "mixed.hTm").write_text("<p>mixed zq-html-4</p>", encoding="utf-8")
    (target / "page.xhtml").write_text("not html by R52 (a)", encoding="utf-8")
    (target / "notes.html.txt").write_text("text, not html", encoding="utf-8")
    (target / "html").write_text("a file called html", encoding="utf-8")
    os.symlink(target / "index.html", target / "alias.txt")
    return target


REFUSED_IN_COPY = ["extra.html", "EXTRA.HTM", "fonts/page.Html", "mixed.hTm", "index.html"]
SERVED_IN_COPY = ["styles.css", "app.js", "page.xhtml", "notes.html.txt", "html"]


class TestAnyHtmlFileR52a:
    def test_ac17_html_files_in_a_static_dir_copy_are_404_and_styles_css_is_200(
        self, html_copy: Path
    ) -> None:
        http = TestClient(create_hosted_app(InMemorySessionStore(), static_dir=html_copy))
        for name in REFUSED_IN_COPY:
            assert is_html_name(name), name
            response = http.get("/static/" + name)
            assert_refused(response.status_code, raw_headers(response), response.content)
        # The control AC17 names: the rule is not "refuse everything".
        for name in SERVED_IN_COPY:
            assert not is_html_name(name), name
            response = http.get("/static/" + name)
            assert response.status_code == 200, name
            assert response.content == (html_copy / name).read_bytes()
            assert response.headers["cache-control"] == STATIC_CACHE

    def test_ac17_the_rule_is_on_the_file_served_not_on_the_name_asked_for(
        self, html_copy: Path
    ) -> None:
        """``alias.txt`` is a link to ``index.html``: asked for by a name that
        is not HTML, it would be answered with the HTML file. R52 (a) decides
        on the file the static handler would serve, so it is refused."""
        http = TestClient(create_hosted_app(InMemorySessionStore(), static_dir=html_copy))
        response = http.get("/static/alias.txt")
        assert_refused(response.status_code, raw_headers(response), response.content)

    def test_ac17_control_localhost_serves_every_one_of_them(self, html_copy: Path) -> None:
        http = TestClient(create_app(DemoLLMClient(), InMemorySessionStore(), static_dir=html_copy))
        for name in [*REFUSED_IN_COPY, *SERVED_IN_COPY, "alias.txt"]:
            response = http.get("/static/" + name)
            assert response.status_code == 200, name
            target = (html_copy / name).resolve()
            assert response.content == target.read_bytes(), name

    def test_ac17_the_real_directory_serves_everything_but_its_html(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        http = hosted_http(double)
        for path in sorted(STATIC_DIR.rglob("*")):
            if not path.is_file():
                continue
            name = path.relative_to(STATIC_DIR).as_posix()
            response = http.get("/static/" + name)
            assert response.status_code == (404 if is_html_name(name) else 200), name

    def test_r52a_hosted_mode_over_either_store(self) -> None:
        for store in (InMemorySessionStore(), None):
            app = (
                create_hosted_app(store)
                if store is not None
                else hosted_app(InMemoryDynamoClient())
            )
            response = TestClient(app).get("/static/index.html")
            assert_refused(response.status_code, raw_headers(response), response.content)


# --- R52 (b): no redirects -------------------------------------------------------------------


def slash_requests(session_id: str) -> dict[str, tuple[str, str, dict[str, Any] | None]]:
    """Each path that differs from a route only by a trailing slash."""
    base = f"/api/sessions/{session_id}"
    return {
        "static": ("GET", "/static", None),
        "static-head": ("HEAD", "/static", None),
        "create": ("POST", "/api/sessions/", None),
        "list": ("GET", "/api/sessions/", None),
        "session": ("GET", f"{base}/", None),
        "messages": ("POST", f"{base}/messages/", {"message": "an answer"}),
        "select": ("POST", f"{base}/select/", {"candidate_id": CANDIDATES[0]}),
        "generate": ("POST", f"{base}/deliverables/", None),
        "download": ("GET", f"{base}/deliverables/architecture.md/", None),
    }


SLASH_NAMES = sorted(slash_requests("x"))


class TestNoRedirectsR52b:
    @pytest.fixture()
    def live(self, double: InMemoryDynamoClient) -> tuple[TestClient, str]:  # noqa: F811
        http = hosted_http(double)
        return http, to_generated(http)["session_id"]

    @pytest.mark.parametrize("name", SLASH_NAMES)
    def test_ac17_a_trailing_slash_miss_is_a_404_with_no_location(
        self, double: InMemoryDynamoClient, live: tuple[TestClient, str], name: str  # noqa: F811
    ) -> None:
        http, session_id = live
        before = {key: dict(value) for key, value in double.items.items()}
        method, path, payload = slash_requests(session_id)[name]
        response = http.request(method, path, json=payload, follow_redirects=False)
        assert_refused(
            response.status_code, raw_headers(response), response.content, head=method == "HEAD"
        )
        assert double.items == before, "a refused request wrote something"

    @pytest.mark.parametrize("name", SLASH_NAMES)
    def test_ac17_and_over_the_in_memory_store(self, name: str) -> None:
        http = TestClient(create_hosted_app(InMemorySessionStore()))
        session_id = create_session(http)["session_id"]
        method, path, payload = slash_requests(session_id)[name]
        response = http.request(method, path, json=payload, follow_redirects=False)
        assert_refused(
            response.status_code, raw_headers(response), response.content, head=method == "HEAD"
        )

    @pytest.mark.parametrize("name", SLASH_NAMES)
    def test_ac17_and_through_the_lambda_handler(
        self, entry: ModuleType, double: InMemoryDynamoClient, name: str  # noqa: F811
    ) -> None:
        import json

        handler = entry.create_handler(HOSTED_ENVIRON, double)
        session_id = create_session(TestClient(handler.app))["session_id"]
        method, path, payload = slash_requests(session_id)[name]
        body = None if payload is None else json.dumps(payload).encode()
        result = handler(
            function_url_event(
                method, path, body=body, headers={"content-type": "application/json"}
            ),
            None,
        )
        assert_refused(
            result["statusCode"], result["headers"], decoded_body(result), head=method == "HEAD"
        )

    @pytest.mark.parametrize(
        ("name", "location"),
        [("static", "/static/"), ("create", "/api/sessions")],
    )
    def test_ac17_control_localhost_still_redirects(self, name: str, location: str) -> None:
        """v1's behaviour, unchanged in localhost mode (R68) — and the proof
        that these requests are ones the framework does redirect, so the
        hosted 404s above are R52 (b)."""
        http = TestClient(create_app_from_env({}, InMemorySessionStore()))
        method, path, payload = slash_requests("x")[name]
        response = http.request(method, path, json=payload, follow_redirects=False)
        assert response.status_code == 307
        assert response.headers["location"].endswith(location)

    def test_ac17_control_without_the_slash_each_route_answers(
        self, live: tuple[TestClient, str]
    ) -> None:
        """The same routes without the trailing slash are reachable: the 404s
        are about the slash, not a dead session or route."""
        http, session_id = live
        base = f"/api/sessions/{session_id}"
        assert http.get(base).status_code == 200
        assert http.get(f"{base}/deliverables/architecture.md").status_code == 200
        assert http.post("/api/sessions").status_code == 201
        assert http.get("/static/app.js").status_code == 200

    def test_r52b_a_304_is_not_a_redirect_and_still_answered(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        http = hosted_http(double)
        etag = http.get("/static/app.js").headers["etag"]
        response = http.get("/static/app.js", headers={"If-None-Match": etag})
        assert response.status_code == 304
        assert "location" not in response.headers
