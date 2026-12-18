"""R50-R52 (AC17): the hosted banner, the hosted headers, and ``/static/`` isolation.

Three statements about every response a hosted app can give:

* R50 — ``GET /`` is ``index.html`` with one element replaced, and a hosted
  app whose page would carry the localhost banner cannot be built;
* R51 — every response carries the two v1 headers, HSTS, ``X-Robots-Tag`` and
  exactly one ``Cache-Control``: cacheable only for a static file that was
  actually served, ``no-store`` for everything else;
* R52 — no path beginning ``/static/`` can answer with session data, which is
  what makes it safe for the edge to cache by that path pattern.

The header matrix runs over one table of response classes, and the same table
is run against a localhost app to show those headers are hosted mode's and not
the framework's (R68 d). The traversal paths are delivered as raw ASGI scopes
and as Function URL events, because the HTTP test client collapses ``..``
before sending and would test nothing.
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.types import Receive, Scope, Send

from draftsmith.web import hosted
from draftsmith.web.app import SecurityHeadersMiddleware, create_app, serve
from draftsmith.web.hosted import HostedPageError, create_hosted_app, hosted_page
from draftsmith.web.provider import DemoLLMClient, create_app_from_env
from draftsmith.web.store import InMemorySessionStore

from .dynamo_double import (
    DoubleClientError,
    InMemoryDynamoClient,
    InterleavingClient,
    ScriptedFailureClient,
    always,
)
from .hosted_helpers import (
    ANSWERS,
    CANDIDATES,
    DELIVERABLES,
    HOSTED_ELEMENT,
    HOSTED_ENVIRON,
    HOSTED_FIXED_HEADERS,
    HOSTED_ONLY_HEADERS,
    HOSTED_SENTENCE,
    LOCALHOST_ELEMENT,
    LOCALHOST_SENTENCE,
    NO_STORE,
    STATIC_CACHE,
    STATIC_DIR,
    RawResponse,
    answer,
    asgi_request,
    create_session,
    decoded_body,
    double,  # noqa: F401 - a fixture
    entry_module,
    function_url_event,
    hosted_app,
    hosted_http,
    to_complete,
    to_generated,
)

INDEX_BYTES = (STATIC_DIR / "index.html").read_bytes()

#: Marks a visitor's answer, so "no part of the session" can be searched for.
MARKER = "zq-41c7-answer-marker"


@pytest.fixture()
def entry(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    yield from entry_module(monkeypatch)


# --- R51: the header matrix ----------------------------------------------------------


@dataclass
class Sessions:
    """Session ids in the states the response classes need."""

    interviewing: str
    selecting: str
    complete: str
    generated: str


def prepare(http: TestClient) -> Sessions:
    interviewing = create_session(http)["session_id"]
    selecting = create_session(http)
    for text in ANSWERS:
        selecting = answer(http, selecting["session_id"], text)
    return Sessions(
        interviewing=interviewing,
        selecting=selecting["session_id"],
        complete=to_complete(http)["session_id"],
        generated=to_generated(http)["session_id"],
    )


def explode(*args: Any, **kwargs: Any) -> Any:
    raise RuntimeError("forced by the test")


def forced_raise(http: TestClient, ids: Sessions) -> Any:
    engine = http.app.state.context.engine  # type: ignore[attr-defined]
    original = engine.submit_message
    engine.submit_message = explode
    try:
        return http.post(f"/api/sessions/{ids.interviewing}/messages", json={"message": "x"})
    finally:
        engine.submit_message = original


def chunked_body() -> Iterator[bytes]:
    yield b'{"message": "' + b"a" * 40_000 + b'"}'


def static_304(http: TestClient, ids: Sessions) -> Any:
    etag = http.get("/static/app.js").headers["etag"]
    return http.get("/static/app.js", headers={"If-None-Match": etag})


Request = Callable[[TestClient, Sessions], Any]

#: (status, cacheable?, request). One entry per class of response AC17 names,
#: and a few it does not. ``cacheable`` is what R51 says: under ``/static/``
#: **and** 200, 206 or 304.
RESPONSE_CLASSES: dict[str, tuple[int, bool, Request]] = {
    # the page
    "page": (200, False, lambda http, ids: http.get("/")),
    "page-head": (405, False, lambda http, ids: http.head("/")),
    "page-with-query": (200, False, lambda http, ids: http.get("/?static=/static/")),
    # static files that were served
    "static-css": (200, True, lambda http, ids: http.get("/static/styles.css")),
    "static-js": (200, True, lambda http, ids: http.get("/static/app.js")),
    "static-font-inter": (
        200,
        True,
        lambda http, ids: http.get("/static/fonts/inter-latin-wght-normal.woff2"),
    ),
    "static-font-mono": (
        200,
        True,
        lambda http, ids: http.get("/static/fonts/jetbrains-mono-latin-wght-normal.woff2"),
    ),
    "static-licence": (200, True, lambda http, ids: http.get("/static/fonts/OFL-Inter.txt")),
    "static-head": (200, True, lambda http, ids: http.head("/static/app.js")),
    "static-not-modified": (304, True, static_304),
    "static-range": (
        206,
        True,
        lambda http, ids: http.get("/static/app.js", headers={"Range": "bytes=0-9"}),
    ),
    # static paths that served nothing
    "static-missing": (404, False, lambda http, ids: http.get("/static/missing.css")),
    "static-missing-font": (404, False, lambda http, ids: http.get("/static/fonts/x.woff2")),
    "static-directory": (404, False, lambda http, ids: http.get("/static/")),
    "static-subdirectory": (404, False, lambda http, ids: http.get("/static/fonts/")),
    "static-wrong-method": (405, False, lambda http, ids: http.post("/static/app.js")),
    "static-bad-range": (
        416,
        False,
        lambda http, ids: http.get("/static/app.js", headers={"Range": "bytes=99999999-"}),
    ),
    # R52 (b), third amendment: hosted mode issues no redirect, so the bare
    # mount path is a router 404. Localhost keeps v1's 307 (LOCALHOST_STATUS).
    "static-no-slash": (
        404,
        False,
        lambda http, ids: http.get("/static", follow_redirects=False),
    ),
    # R52 (a), third amendment: no HTML under /static/ in hosted mode.
    # Localhost still serves the file (LOCALHOST_STATUS).
    "static-index-html": (
        404,
        False,
        lambda http, ids: http.get("/static/index.html", follow_redirects=False),
    ),
    # API successes
    "api-create": (201, False, lambda http, ids: http.post("/api/sessions")),
    "api-get": (200, False, lambda http, ids: http.get(f"/api/sessions/{ids.interviewing}")),
    "api-message": (
        200,
        False,
        lambda http, ids: http.post(
            f"/api/sessions/{ids.interviewing}/messages", json={"message": "an answer"}
        ),
    ),
    "api-select": (
        200,
        False,
        lambda http, ids: http.post(
            f"/api/sessions/{ids.selecting}/select", json={"candidate_id": CANDIDATES[1]}
        ),
    ),
    "api-generate": (
        200,
        False,
        lambda http, ids: http.post(f"/api/sessions/{ids.complete}/deliverables"),
    ),
    # downloads
    **{
        f"download-{name}": (
            200,
            False,
            lambda http, ids, name=name: http.get(
                f"/api/sessions/{ids.generated}/deliverables/{name}"
            ),
        )
        for name in DELIVERABLES
    },
    # API errors
    "api-unknown-session": (
        404,
        False,
        lambda http, ids: http.get("/api/sessions/00000000-0000-4000-8000-000000000000"),
    ),
    "api-wrong-stage": (
        409,
        False,
        lambda http, ids: http.post(
            f"/api/sessions/{ids.complete}/messages", json={"message": "late"}
        ),
    ),
    "api-unknown-candidate": (
        409,
        False,
        lambda http, ids: http.post(
            f"/api/sessions/{ids.selecting}/select", json={"candidate_id": "nope"}
        ),
    ),
    "api-not-generated": (
        409,
        False,
        lambda http, ids: http.get(f"/api/sessions/{ids.complete}/deliverables/terraform.zip"),
    ),
    "api-unknown-deliverable": (
        404,
        False,
        lambda http, ids: http.get(f"/api/sessions/{ids.generated}/deliverables/passwd"),
    ),
    # the router
    "unknown-route": (404, False, lambda http, ids: http.get("/nope")),
    "unknown-route-under-api": (404, False, lambda http, ids: http.get("/api/nope")),
    "wrong-method-put": (405, False, lambda http, ids: http.put("/api/sessions")),
    "wrong-method-get": (405, False, lambda http, ids: http.get("/api/sessions")),
    "wrong-method-delete": (
        405,
        False,
        lambda http, ids: http.delete(f"/api/sessions/{ids.interviewing}"),
    ),
    # the body cap
    "oversize-declared": (
        413,
        False,
        lambda http, ids: http.post(
            f"/api/sessions/{ids.interviewing}/messages", json={"message": "a" * 40_000}
        ),
    ),
    "oversize-chunked": (
        413,
        False,
        lambda http, ids: http.post(
            f"/api/sessions/{ids.interviewing}/messages",
            content=chunked_body(),
            headers={"content-type": "application/json"},
        ),
    ),
    "oversize-on-create": (
        413,
        False,
        lambda http, ids: http.post("/api/sessions", content=b"a" * 40_000),
    ),
    # validation
    "invalid-wrong-type": (
        422,
        False,
        lambda http, ids: http.post(
            f"/api/sessions/{ids.interviewing}/messages", json={"message": 5}
        ),
    ),
    "invalid-extra-field": (
        422,
        False,
        lambda http, ids: http.post(
            f"/api/sessions/{ids.interviewing}/messages", json={"message": "x", "extra": 1}
        ),
    ),
    "invalid-too-long": (
        422,
        False,
        lambda http, ids: http.post(
            f"/api/sessions/{ids.interviewing}/messages", json={"message": "a" * 4001}
        ),
    ),
    "invalid-not-json": (
        422,
        False,
        lambda http, ids: http.post(
            f"/api/sessions/{ids.interviewing}/messages",
            content=b"{not json",
            headers={"content-type": "application/json"},
        ),
    ),
    # the last resort
    "forced-raise": (500, False, forced_raise),
}


#: Where a localhost app answers a class differently from a hosted one. Both
#: differences are the third amendment's hosted-only R52 rules; R68 keeps v1.
LOCALHOST_STATUS = {"static-no-slash": 307, "static-index-html": 200}

#: R52 (b): statuses a hosted response may never have.
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


def assert_hosted_headers(response: Any, *, cacheable: bool) -> None:
    """R51 on one response: the four fixed values and the one cache policy,
    each present exactly once — and, by R52 (b), never a redirect."""
    for name, value in HOSTED_FIXED_HEADERS.items():
        assert response.headers.get_list(name) == [value], (name, response.status_code)
    expected = STATIC_CACHE if cacheable else NO_STORE
    assert response.headers.get_list("cache-control") == [expected], response.status_code
    assert response.status_code not in REDIRECT_STATUSES
    assert "location" not in response.headers


class TestHostedHeaderMatrixR51:
    @pytest.fixture()
    def http(self, double: InMemoryDynamoClient) -> TestClient:  # noqa: F811
        return hosted_http(double, raise_server_exceptions=False)

    @pytest.mark.parametrize("name", sorted(RESPONSE_CLASSES))
    def test_ac17_every_response_class_carries_exactly_its_headers(
        self, http: TestClient, name: str
    ) -> None:
        status, cacheable, request = RESPONSE_CLASSES[name]
        response = request(http, prepare(http))
        assert response.status_code == status, response.text[:300]
        assert_hosted_headers(response, cacheable=cacheable)

    def test_ac17_the_matrix_covers_every_class_the_criterion_names(self) -> None:
        """AC17's list, held against the table: a class dropped from the
        table would otherwise just stop being tested."""
        statuses = {status for status, _, _ in RESPONSE_CLASSES.values()}
        assert {200, 201, 206, 304, 404, 405, 409, 413, 416, 422, 500} <= statuses
        # R52 (b): the table holds no hosted redirect; localhost holds one, so
        # the redirect check in assert_hosted_headers is shown to bite below.
        assert statuses.isdisjoint(REDIRECT_STATUSES)
        assert set(LOCALHOST_STATUS.values()) & REDIRECT_STATUSES == {307}
        cacheable = {name for name, (_, flag, _) in RESPONSE_CLASSES.items() if flag}
        assert cacheable, "no cacheable class: the public policy would be untested"
        assert all(name.startswith("static-") for name in cacheable)
        uncacheable_static = {
            name
            for name, (_, flag, _) in RESPONSE_CLASSES.items()
            if name.startswith("static-") and not flag
        }
        assert len(uncacheable_static) >= 5
        assert {f"download-{name}" for name in DELIVERABLES} <= set(RESPONSE_CLASSES)

    def test_ac17_a_lost_write_and_a_store_outage_are_not_cacheable_either(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """R53's two answers, which need a store that misbehaves."""
        steady = hosted_http(double)
        session_id = create_session(steady)["session_id"]
        racing = hosted_http(
            InterleavingClient(double, lambda: answer(steady, session_id, "the winner"))
        )
        conflict = racing.post(f"/api/sessions/{session_id}/messages", json={"message": "x"})
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "session_conflict"
        assert_hosted_headers(conflict, cacheable=False)

        failing = hosted_http(
            ScriptedFailureClient(double, always(DoubleClientError("ThrottlingException")))
        )
        for response in (
            failing.post("/api/sessions"),
            failing.get(f"/api/sessions/{session_id}"),
            failing.get(f"/api/sessions/{session_id}/deliverables/terraform.zip"),
        ):
            assert response.status_code == 503
            assert_hosted_headers(response, cacheable=False)

    def test_ac17_hosted_mode_over_an_in_memory_store_has_the_same_headers(self) -> None:
        """The headers belong to the factory, not to the store (R47: the
        browser tree runs hosted mode over ``InMemorySessionStore``)."""
        http = TestClient(create_hosted_app(InMemorySessionStore()))
        assert_hosted_headers(http.get("/"), cacheable=False)
        assert_hosted_headers(http.get("/static/app.js"), cacheable=True)
        assert_hosted_headers(http.post("/api/sessions"), cacheable=False)
        assert_hosted_headers(http.get("/static/none"), cacheable=False)


class TestLocalhostCarriesNoneOfThemR68:
    """R68 (d), and the control for the matrix above: the same requests to a
    localhost app carry none of the three hosted headers — so the matrix is
    seeing hosted mode's headers and not something Starlette adds anyway."""

    @pytest.mark.parametrize("name", sorted(RESPONSE_CLASSES))
    def test_ac26_no_localhost_response_carries_a_hosted_header(self, name: str) -> None:
        http = TestClient(
            create_app_from_env({}, InMemorySessionStore()), raise_server_exceptions=False
        )
        status, _, request = RESPONSE_CLASSES[name]
        status = LOCALHOST_STATUS.get(name, status)
        response = request(http, prepare(http))
        assert response.status_code == status, response.text[:300]
        if status in REDIRECT_STATUSES:
            with pytest.raises(AssertionError):
                assert_hosted_headers(response, cacheable=False)
        for header in HOSTED_ONLY_HEADERS:
            assert header not in response.headers, (header, response.headers[header])
        assert response.headers.get_list("content-security-policy") == [
            HOSTED_FIXED_HEADERS["content-security-policy"]
        ]
        assert response.headers.get_list("x-content-type-options") == ["nosniff"]


class TestCacheControlRuleR51:
    @pytest.mark.parametrize("status", [200, 206, 304])
    def test_r51_a_static_path_with_a_served_status_is_cacheable(self, status: int) -> None:
        assert hosted.cache_control("/static/app.js", status) == STATIC_CACHE
        assert hosted.cache_control("/static/fonts/a.woff2", status) == STATIC_CACHE

    @pytest.mark.parametrize(
        "status", [100, 201, 202, 204, 301, 302, 303, 307, 308, 400, 403, 404, 405, 416, 500, 503]
    )
    def test_r51_a_static_path_with_any_other_status_is_not(self, status: int) -> None:
        assert hosted.cache_control("/static/app.js", status) == NO_STORE

    @pytest.mark.parametrize(
        "path",
        [
            "/",
            "",
            "/static",
            "/staticfile",
            "/static.css",
            "static/app.js",
            "/STATIC/app.js",
            "/Static/app.js",
            "/api/static/app.js",
            "/api/sessions/static/",
            "//static/app.js",
            "/ static/app.js",
            "/api/sessions/x/deliverables/terraform.zip",
        ],
    )
    @pytest.mark.parametrize("status", [200, 206, 304])
    def test_r51_no_other_path_is_cacheable_whatever_the_status(
        self, path: str, status: int
    ) -> None:
        assert hosted.cache_control(path, status) == NO_STORE

    def test_r51_the_pinned_values(self) -> None:
        assert hosted.STATIC_CACHE_CONTROL == STATIC_CACHE
        assert hosted.NO_STORE == NO_STORE
        assert frozenset({200, 206, 304}) == hosted.CACHEABLE_STATUSES
        assert {name.lower(): value for name, value in hosted.HOSTED_HEADERS.items()} == (
            HOSTED_FIXED_HEADERS
        )
        assert hosted.response_headers("/static/app.js", 200) == {"Cache-Control": STATIC_CACHE}
        assert hosted.response_headers("/api/sessions", 201) == {"Cache-Control": NO_STORE}

    def test_r51_the_rule_reads_the_decoded_path(self, double: InMemoryDynamoClient) -> None:  # noqa: F811
        """Amended R51: the path is ``scope["path"]``, percent-decoded. A
        request for ``/%73tatic/app.js`` is a request for the static file, is
        answered with its bytes, and is marked as one."""
        response = asgi_request(hosted_app(double), "GET", "/%73tatic/app.js")
        assert response.status == 200
        assert response.body == (STATIC_DIR / "app.js").read_bytes()
        assert response.header_values("cache-control") == [STATIC_CACHE]


class TestHeadersReplaceNotAppendR51:
    @staticmethod
    async def noisy(scope: Scope, receive: Receive, send: Send) -> None:
        """An inner app that sets every header itself, wrongly, and twice."""
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"cache-control", b"public, max-age=31536000, immutable"),
                    (b"Cache-Control", b"private"),
                    (b"strict-transport-security", b"max-age=0"),
                    (b"x-robots-tag", b"all"),
                    (b"content-security-policy", b"default-src *"),
                    (b"X-Content-Type-Options", b"sniff"),
                    (b"x-kept", b"yes"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": b"session data"})

    @pytest.mark.parametrize(
        ("path", "cache"), [("/api/sessions/abc", NO_STORE), ("/static/app.js", STATIC_CACHE)]
    )
    def test_r51_an_inner_layers_own_headers_are_replaced(self, path: str, cache: str) -> None:
        response = asgi_request(hosted.hosted_outermost(self.noisy), "GET", path)
        for name, value in HOSTED_FIXED_HEADERS.items():
            assert response.header_values(name) == [value]
        assert response.header_values("cache-control") == [cache]
        assert response.header_values("x-kept") == ["yes"]

    def test_r51_control_without_the_layer_the_inner_headers_stand(self) -> None:
        response = asgi_request(self.noisy, "GET", "/api/sessions/abc")
        assert response.header_values("cache-control") == [
            "public, max-age=31536000, immutable",
            "private",
        ]

    @staticmethod
    async def crashing(scope: Scope, receive: Receive, send: Send) -> None:
        """An inner app that raises before it has sent anything."""
        raise RuntimeError("zq-41c7 raised before any response")

    @pytest.mark.parametrize(
        ("path", "cache"), [("/api/sessions/abc", NO_STORE), ("/static/app.js", NO_STORE)]
    )
    def test_r51_a_500_made_by_the_outside_layers_themselves_carries_the_headers(
        self, path: str, cache: str
    ) -> None:
        """R51: the headers sit at the outermost layer "so they cover
        responses the routes did not generate", the last-resort 500 included.
        Here nothing inside answers at all, so the 500 is the containment
        layer's own — and it must still be stamped, which it is only if the
        header layer is outside the containment layer and not the other way
        round. (Found by mutation: through the whole app the framework always
        answers first, and the order of the two layers cannot be seen.)"""
        response = asgi_request(hosted.hosted_outermost(self.crashing), "GET", path)
        assert response.status == 500
        assert response.body == (
            b'{"error":{"code":"internal_error","message":"internal error","retryable":false}}'
        )
        for name, value in HOSTED_FIXED_HEADERS.items():
            assert response.header_values(name) == [value]
        assert response.header_values("cache-control") == [cache]
        assert b"zq-41c7" not in response.body

    def test_r51_the_default_layer_is_still_v1s(self) -> None:
        """``per_response`` is hosted mode's hook; without it the middleware
        stamps the two R39 headers and touches nothing else."""
        response = asgi_request(SecurityHeadersMiddleware(self.noisy), "GET", "/static/app.js")
        assert response.header_values("cache-control") == [
            "public, max-age=31536000, immutable",
            "private",
        ]
        assert response.header_values("strict-transport-security") == ["max-age=0"]
        assert response.header_values("content-security-policy") == [
            HOSTED_FIXED_HEADERS["content-security-policy"]
        ]


class TestNoRouteIsAddedR51:
    def test_r51_hosted_and_localhost_apps_have_the_same_route_table(self) -> None:
        def flatten(routes: Any) -> list[tuple[str, tuple[str, ...]]]:
            """Every route, descending into an included router: depending on
            the framework version the API routes sit at the top level or one
            level down."""
            found: list[tuple[str, tuple[str, ...]]] = []
            for route in routes:
                included = getattr(route, "original_router", None)
                if included is not None:
                    found.extend(flatten(included.routes))
                else:
                    methods = tuple(sorted(getattr(route, "methods", None) or ()))
                    found.append((str(route.path), methods))
            return sorted(found)

        hosted_routes = flatten(create_hosted_app(InMemorySessionStore()).routes)
        localhost_routes = flatten(create_app(DemoLLMClient(), InMemorySessionStore()).routes)
        assert hosted_routes == localhost_routes
        assert hosted_routes == [
            ("/", ("GET",)),
            ("/api/sessions", ("POST",)),
            ("/api/sessions/{session_id}", ("GET",)),
            ("/api/sessions/{session_id}/deliverables", ("POST",)),
            ("/api/sessions/{session_id}/deliverables/{name}", ("GET",)),
            ("/api/sessions/{session_id}/messages", ("POST",)),
            ("/api/sessions/{session_id}/select", ("POST",)),
            ("/static", ()),
        ]


# --- R50: the banner -------------------------------------------------------------------


def static_copy(tmp_path: Path, index: bytes | None) -> Path:
    """A copy of the real static directory with ``index.html`` replaced
    (``None`` removes it)."""
    target = tmp_path / "static"
    shutil.copytree(STATIC_DIR, target)
    if index is None:
        (target / "index.html").unlink()
    else:
        (target / "index.html").write_bytes(index)
    return target


class TestHostedBannerR50:
    def test_ac17_the_hosted_page_carries_the_r50_text_once_and_not_the_localhost_one(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        response = hosted_http(double).get("/")
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/html; charset=utf-8"
        body = response.content
        assert body.count(HOSTED_ELEMENT.encode()) == 1
        assert body.count(HOSTED_SENTENCE.encode()) == 1
        assert b"Do not expose this port" not in body
        assert LOCALHOST_SENTENCE.encode() not in body
        assert b"Localhost demo" not in body
        assert body.count(b'class="posture"') == 1

    def test_ac17_putting_the_localhost_element_back_reproduces_the_file(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        body = hosted_http(double).get("/").content
        assert body != INDEX_BYTES
        restored = body.replace(HOSTED_ELEMENT.encode(), LOCALHOST_ELEMENT.encode())
        assert restored == INDEX_BYTES
        assert len(body) - len(INDEX_BYTES) == len(HOSTED_ELEMENT) - len(LOCALHOST_ELEMENT)

    def test_ac17_control_the_localhost_page_is_the_file_and_says_the_other_thing(self) -> None:
        """The control for "not the localhost sentence": the same searches on
        a localhost ``GET /`` find it, and do not find the hosted one."""
        body = TestClient(create_app_from_env({}, InMemorySessionStore())).get("/").content
        assert body == INDEX_BYTES
        assert body.count(LOCALHOST_ELEMENT.encode()) == 1
        assert b"Do not expose this port" in body
        assert HOSTED_SENTENCE.encode() not in body and b"Public demo" not in body

    def test_r50_the_pinned_elements(self) -> None:
        assert hosted.HOSTED_POSTURE_ELEMENT == HOSTED_ELEMENT
        assert hosted.LOCALHOST_POSTURE_ELEMENT == LOCALHOST_ELEMENT
        assert INDEX_BYTES.count(LOCALHOST_ELEMENT.encode()) == 1

    def test_r50_the_substitution_is_computed_once_when_the_app_is_built(
        self, tmp_path: Path
    ) -> None:
        directory = static_copy(tmp_path, INDEX_BYTES)
        http = TestClient(create_hosted_app(InMemorySessionStore(), static_dir=directory))
        before = http.get("/").content
        (directory / "index.html").write_bytes(b"<html>replaced after the app was built</html>")
        assert http.get("/").content == before
        assert before.count(HOSTED_ELEMENT.encode()) == 1

    def test_r50_the_static_directory_is_left_exactly_as_it_was(self) -> None:
        def snapshot() -> dict[str, str]:
            return {
                str(path.relative_to(STATIC_DIR)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(STATIC_DIR.rglob("*"))
                if path.is_file()
            }

        before = snapshot()
        http = TestClient(create_hosted_app(InMemorySessionStore()))
        http.get("/")
        assert snapshot() == before
        assert "index.html" in before

    def test_r50_a_custom_static_directory_is_used_for_the_page_and_the_files(
        self, tmp_path: Path
    ) -> None:
        """The control for the failure cases below: the temp-directory harness
        does build an app when the page is right."""
        page = INDEX_BYTES.replace(b"</body>", b"<!-- custom copy --></body>")
        directory = static_copy(tmp_path, page)
        (directory / "extra.css").write_text("body{}", encoding="utf-8")
        http = TestClient(create_hosted_app(InMemorySessionStore(), static_dir=directory))
        body = http.get("/").content
        assert b"<!-- custom copy -->" in body and HOSTED_ELEMENT.encode() in body
        assert http.get("/static/extra.css").text == "body{}"

    @pytest.mark.parametrize(
        ("name", "page"),
        [
            ("removed", INDEX_BYTES.replace(LOCALHOST_ELEMENT.encode(), b"")),
            (
                "duplicated",
                INDEX_BYTES.replace(LOCALHOST_ELEMENT.encode(), LOCALHOST_ELEMENT.encode() * 2),
            ),
            (
                "tripled-apart",
                INDEX_BYTES.replace(b"</body>", LOCALHOST_ELEMENT.encode() * 2 + b"</body>"),
            ),
            (
                "already-hosted-as-well",
                INDEX_BYTES.replace(b"</body>", HOSTED_ELEMENT.encode() + b"</body>"),
            ),
            (
                "already-hosted-instead",
                INDEX_BYTES.replace(LOCALHOST_ELEMENT.encode(), HOSTED_ELEMENT.encode()),
            ),
            (
                "reworded",
                INDEX_BYTES.replace(b"Do not expose this port.", b"Do not expose this port!"),
            ),
            (
                "another-attribute",
                INDEX_BYTES.replace(b'<p class="posture">', b'<p class="posture" id="p">'),
            ),
            ("entity-spelled-out", INDEX_BYTES.replace(b"demo &mdash;", b"demo -")),
            ("empty", b""),
            ("unrelated", b"<html><body>zq-41c7-page-sentinel</body></html>"),
        ],
    )
    def test_ac17_a_page_that_cannot_be_made_hosted_builds_no_app(
        self, tmp_path: Path, name: str, page: bytes
    ) -> None:
        directory = static_copy(tmp_path, page)
        with pytest.raises(HostedPageError) as caught:
            create_hosted_app(InMemorySessionStore(), static_dir=directory)
        assert isinstance(caught.value, ValueError)
        assert "zq-41c7-page-sentinel" not in str(caught.value)
        assert "<" not in str(caught.value), "the error text is fixed, not a quote of the page"
        with pytest.raises(HostedPageError):
            hosted_page(page)

    def test_r50_a_missing_page_is_an_os_error_and_no_app(self, tmp_path: Path) -> None:
        directory = static_copy(tmp_path, None)
        with pytest.raises(OSError) as caught:
            create_hosted_app(InMemorySessionStore(), static_dir=directory)
        assert not isinstance(caught.value, HostedPageError)

    def test_r50_control_the_localhost_factory_does_not_care(self, tmp_path: Path) -> None:
        """The banner check is hosted mode's: the same broken directory still
        builds a localhost app (R68 — v1 behaviour unchanged)."""
        directory = static_copy(tmp_path, b"<html>no posture element at all</html>")
        app = create_app(DemoLLMClient(), InMemorySessionStore(), static_dir=directory)
        assert TestClient(app).get("/").content == b"<html>no posture element at all</html>"

    def test_r50_hosted_page_changes_one_element_and_nothing_else(self) -> None:
        page = hosted_page(INDEX_BYTES)
        assert page.count(HOSTED_ELEMENT.encode()) == 1
        assert page.replace(HOSTED_ELEMENT.encode(), LOCALHOST_ELEMENT.encode()) == INDEX_BYTES
        assert hosted_page(INDEX_BYTES) == page, "pure"

    def test_ac17_no_hosted_url_serves_the_localhost_sentence(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """AC17: "Fails if ... the localhost sentence can be served by a
        hosted app." R50: such a page "must be impossible to serve". Every
        file the static mount can reach is requested; none may carry it.

        Was the strict expected-failure for BUG-12; fixed in a766fd9 (R52 (a))."""
        http = hosted_http(double)
        offenders = []
        for path in sorted(STATIC_DIR.rglob("*")):
            if not path.is_file():
                continue
            url = "/static/" + path.relative_to(STATIC_DIR).as_posix()
            response = http.get(url)
            if response.status_code == 200 and b"Do not expose this port" in response.content:
                offenders.append((url, response.headers["cache-control"]))
        assert offenders == []

    def test_ac17_the_search_above_requests_real_files(self, double: InMemoryDynamoClient) -> None:  # noqa: F811
        """Its premise: the walk requests every file in the directory, the
        static mount serves each one hosted mode may serve, and the one it
        may not is among those requested — so an empty offender list means
        the localhost page was asked for and refused, not that it was never
        asked for. "May serve" is derived from the directory with this
        test's own reading of R52 (a), not from the code under test."""
        http = hosted_http(double)
        walked = sorted(
            path.relative_to(STATIC_DIR).as_posix()
            for path in STATIC_DIR.rglob("*")
            if path.is_file()
        )
        servable = [name for name in walked if not name.lower().endswith((".html", ".htm"))]
        served = [name for name in walked if http.get("/static/" + name).status_code == 200]
        assert "index.html" in walked
        assert served == servable
        assert len(servable) == len(walked) - 1 >= 6

    def test_r68_serve_still_refuses_a_non_loopback_host_for_a_hosted_app(self) -> None:
        app = create_hosted_app(InMemorySessionStore())
        for host in ("0.0.0.0", "192.168.1.10", "::", "example.com"):
            with pytest.raises(ValueError, match="loopback"):
                serve(app, host=host)


# --- R52: /static/ never carries session data ---------------------------------------------


def traversal_paths(session_id: str) -> dict[str, str]:
    """Raw request paths that start ``/static/`` and try to reach a session."""
    target = f"api/sessions/{session_id}"
    return {
        "dot-dot": f"/static/../{target}",
        "encoded-dots": f"/static/%2e%2e/{target}",
        "encoded-dots-upper": f"/static/%2E%2E/{target}",
        "encoded-slash": f"/static/..%2f{target.replace('/', '%2f')}",
        "encoded-both": f"/static/%2e%2e%2f{target.replace('/', '%2F')}",
        "double-encoded": f"/static/%252e%252e/{target}",
        "doubled-slash": f"/static//{target}",
        "doubled-slash-then-dots": f"/static//../{target}",
        "dots-then-doubled-slash": f"/static/..//{target}",
        "through-fonts": f"/static/fonts/../../{target}",
        "backslash": f"/static/..%5c{target}",
        "dot-segment": f"/static/./../{target}",
        "deliverable": f"/static/../{target}/deliverables/architecture.md",
        "absolute": f"/static//{target}/../../{target}",
    }


TRAVERSALS = sorted(traversal_paths("x"))


def assert_no_session_data(status: int, body: bytes, session_id: str) -> None:
    assert status == 404, (status, body[:200])
    for part in (session_id.encode(), MARKER.encode(), b"transcript", b"session_id", b"stage"):
        assert part not in body, part


class TestStaticPathsNeverCarrySessionDataR52:
    @pytest.fixture()
    def live(self, double: InMemoryDynamoClient) -> tuple[Any, str]:  # noqa: F811
        """A hosted app and a generated session whose transcript holds MARKER."""
        http = hosted_http(double)
        assert MARKER not in str(to_generated(http))
        marked = create_session(http)["session_id"]
        answer(http, marked, MARKER)
        return hosted_app(double), marked

    @pytest.mark.parametrize("name", TRAVERSALS)
    def test_ac17_a_static_prefixed_path_never_reaches_a_session_in_hosted_mode(
        self, live: tuple[Any, str], name: str
    ) -> None:
        app, session_id = live
        raw_path = traversal_paths(session_id)[name]
        assert raw_path.startswith("/static/")
        response = asgi_request(app, "GET", raw_path)
        assert_no_session_data(response.status, response.body, session_id)
        assert response.header_values("cache-control") == [NO_STORE]

    def test_ac17_control_the_unprefixed_path_returns_the_session(
        self, live: tuple[Any, str]
    ) -> None:
        """The control AC17 names, through the same raw delivery: without the
        ``/static/`` prefix the session is there, id, marker and all — so the
        404s above are the prefix's doing, not a dead session or a helper
        that cannot fetch one."""
        app, session_id = live
        response = asgi_request(app, "GET", f"/api/sessions/{session_id}")
        assert response.status == 200
        assert session_id.encode() in response.body
        assert MARKER.encode() in response.body
        with pytest.raises(AssertionError):
            assert_no_session_data(response.status, response.body, session_id)

    def test_ac17_control_the_raw_delivery_does_not_normalise_the_path(
        self, live: tuple[Any, str]
    ) -> None:
        """What the HTTP test client would have done to these paths — and why
        they are not sent through it: it resolves the dot segments itself, so
        the request that arrives is simply the unprefixed one."""
        app, session_id = live
        collapsed = TestClient(app).get(f"/static/../api/sessions/{session_id}")
        assert collapsed.status_code == 200
        assert collapsed.request.url.path == f"/api/sessions/{session_id}"
        seen: list[str] = []

        async def recording(scope: Scope, receive: Receive, send: Send) -> None:
            seen.append(scope["path"])
            await app(scope, receive, send)

        asgi_request(recording, "GET", f"/static/%2e%2e/api/sessions/{session_id}")
        assert seen == [f"/static/../api/sessions/{session_id}"]

    @pytest.mark.parametrize("name", TRAVERSALS)
    def test_ac17_nor_in_localhost_mode(self, name: str) -> None:
        """R52 says "in either mode"."""
        app = create_app_from_env({}, InMemorySessionStore())
        http = TestClient(app)
        session_id = create_session(http)["session_id"]
        answer(http, session_id, MARKER)
        response = asgi_request(app, "GET", traversal_paths(session_id)[name])
        assert_no_session_data(response.status, response.body, session_id)
        control = asgi_request(app, "GET", f"/api/sessions/{session_id}")
        assert control.status == 200 and MARKER.encode() in control.body

    @pytest.mark.parametrize("name", TRAVERSALS)
    @pytest.mark.parametrize("decoded_by_the_platform", [False, True])
    def test_ac17_nor_through_a_function_url_event(
        self,
        entry: ModuleType,
        double: InMemoryDynamoClient,  # noqa: F811
        name: str,
        decoded_by_the_platform: bool,
    ) -> None:
        """The same paths as Function URL events. Whether the platform hands
        over the path decoded or as sent is live-only (AC32), so both are
        tried."""
        from urllib.parse import unquote

        handler = entry.create_handler(HOSTED_ENVIRON, double)
        http = TestClient(handler.app)
        session_id = create_session(http)["session_id"]
        answer(http, session_id, MARKER)
        raw_path = traversal_paths(session_id)[name]
        delivered = unquote(raw_path) if decoded_by_the_platform else raw_path
        result = handler(function_url_event("GET", raw_path, path=delivered), None)
        assert_no_session_data(result["statusCode"], decoded_body(result), session_id)
        assert result["headers"]["cache-control"] == NO_STORE
        control = handler(function_url_event("GET", f"/api/sessions/{session_id}"), None)
        assert control["statusCode"] == 200
        assert MARKER.encode() in decoded_body(control)

    @pytest.mark.parametrize(
        "raw_path",
        [
            "/static/../api.py",
            "/static/%2e%2e/api.py",
            "/static/../../__init__.py",
            "/static/..%2f..%2f..%2fpyproject.toml",
            "/static/fonts/../../hosted.py",
            "/static//etc/passwd",
            "/static/%2fetc%2fpasswd",
            "/static/../static/../provider.py",
        ],
    )
    def test_r52_a_static_path_never_serves_a_file_outside_the_static_directory(
        self, double: InMemoryDynamoClient, raw_path: str  # noqa: F811
    ) -> None:
        response = asgi_request(hosted_app(double), "GET", raw_path)
        assert response.status == 404
        assert b"import " not in response.body and b"root:" not in response.body
        assert response.header_values("cache-control") == [NO_STORE]

    def test_r52_a_static_path_that_resolves_inside_the_directory_serves_that_file(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        """R52 allows exactly two answers. This is the other one."""
        response = asgi_request(hosted_app(double), "GET", "/static/fonts/../app.js")
        assert response.status == 200
        assert response.body == (STATIC_DIR / "app.js").read_bytes()

    def test_r52_a_post_to_a_static_path_changes_nothing(
        self, double: InMemoryDynamoClient  # noqa: F811
    ) -> None:
        app = hosted_app(double)
        before = len(double.items)
        for raw_path in ("/static/../api/sessions", "/static/%2e%2e/api/sessions"):
            response: RawResponse = asgi_request(app, "POST", raw_path)
            assert response.status in (404, 405)
            assert b"session_id" not in response.body
        assert len(double.items) == before
