"""Hosted mode in a real engine (R66, R67; AC25).

The hosted page differs from the localhost one in a single element and in the
headers it is served with, and the script gained one behaviour: every POST
states the SHA-256 of the bytes it sends. All three are things only a browser
can show — what the reader sees, whether the page still works under the
hosted headers, and what actually leaves the page.

The hosted app is ``create_hosted_app(InMemorySessionStore())`` served by the
unchanged ``serve()`` on ``127.0.0.1``. Around it sits one ASGI layer of the
test's own that writes down, for every POST, the header the server received
and the bytes it received — so "the digest of the body the browser actually
sent" is checked against what crossed the wire, not against what the page
believes it sent. Playwright's own view of each request is compared with it.

Same rules as the rest of this tree. Waiting is done with ``expect(...)``:
the policy forbids in-page ``eval``, so ``wait_for_function`` only appears to
work. A test that expects a failed request accounts for the console error it
causes, by name, and every other console or page error fails the test.
"""

from __future__ import annotations

import hashlib
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Request, Route, expect

from draftsmith.web.app import serve
from draftsmith.web.hosted import create_hosted_app
from draftsmith.web.store import InMemorySessionStore

from .test_chat_page import choose, shown
from .test_workbench import FILES, OVERFLOW, generate, preview_text

HOSTED_TEXT = (
    "Public demo \u2014 built-in sample model, no login. "
    "Do not enter confidential information; what you type is stored temporarily."
)
LOCALHOST_TEXT = "Localhost demo \u2014 no authentication. Do not expose this port."
EMPTY_DIGEST = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
HEADER = "x-amz-content-sha256"

#: Three answers; the first is not ASCII, so a digest taken over characters,
#: or over a differently encoded string, would not match the bytes.
ANSWERS = (
    "na\u00efve caf\u00e9 search \U0001f600 \u65e5\u672c\u8a9e",
    "a few hundred users",
    "us-east-1",
)


@dataclass
class ReceivedPost:
    """One POST as the server got it."""

    path: str
    header: str | None
    body: bytes

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.body).hexdigest()


class Wire:
    """The test's own ASGI layer: records every POST the server receives."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.posts: list[ReceivedPost] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        headers = {
            name.decode("latin-1").lower(): value.decode("latin-1")
            for name, value in scope["headers"]
        }
        chunks: list[bytes] = []
        complete = False

        async def recording_receive() -> Any:
            nonlocal complete
            message = await receive()
            if message["type"] == "http.request":
                chunks.append(message.get("body", b""))
                complete = complete or not message.get("more_body", False)
            return message

        try:
            await self.app(scope, recording_receive, send)
        finally:
            # A route that takes no body never reads one; drain it so the
            # record is of what was sent, not of what was read.
            while not complete:
                message = await receive()
                if message["type"] != "http.request":
                    break
                chunks.append(message.get("body", b""))
                complete = not message.get("more_body", False)
            self.posts.append(ReceivedPost(scope["path"], headers.get(HEADER), b"".join(chunks)))


def mismatches(posts: list[ReceivedPost]) -> list[str]:
    """The detector: POSTs whose header is missing or is not the digest of
    the bytes that arrived."""
    return [post.path for post in posts if post.header != post.digest]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@dataclass
class HostedServer:
    url: str
    wire: Wire


@pytest.fixture(scope="session")
def hosted_server() -> HostedServer:
    """The hosted app on a free loopback port, through the unchanged ``serve()``.

    ``serve()`` blocks and hands back no handle, so it runs in a daemon thread
    for the life of the session. Readiness is an HTTP answer, with a bound.
    """
    port = _free_port()
    wire = Wire(create_hosted_app(InMemorySessionStore(max_sessions=10_000)))
    thread = threading.Thread(
        target=serve, args=(wire,), kwargs={"host": "127.0.0.1", "port": port}, daemon=True
    )
    thread.start()
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 15
    while True:
        try:
            with urllib.request.urlopen(url + "/static/styles.css", timeout=1) as response:
                if response.status == 200:
                    break
        except (urllib.error.URLError, OSError):
            pass
        if time.monotonic() > deadline:
            raise RuntimeError("the hosted draftsmith server did not start")
        time.sleep(0.05)
    return HostedServer(url=url, wire=wire)


@dataclass
class Tab:
    """A page, every request it made, and every problem it reported."""

    page: Page
    url: str
    wire: Wire
    requests: list[Request] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    wire_start: int = 0

    def posts(self) -> list[Request]:
        return [request for request in self.requests if request.method == "POST"]

    def received(self) -> list[ReceivedPost]:
        return self.wire.posts[self.wire_start :]


def open_tab(browser: Browser, server: HostedServer, *, init_script: str | None = None) -> Tab:
    """A fresh context and page with the recorders attached *before* the
    first navigation — the page's first POST is sent while it loads."""
    context = browser.new_context(accept_downloads=True)
    if init_script is not None:
        context.add_init_script(init_script)
    page = context.new_page()
    tab = Tab(page=page, url=server.url, wire=server.wire, wire_start=len(server.wire.posts))
    # Handlers must be real functions: a bound built-in cannot be registered.
    page.on("request", lambda request: tab.requests.append(request))
    page.on("pageerror", lambda error: tab.problems.append(f"pageerror: {error}"))
    page.on(
        "console",
        lambda message: tab.problems.append(f"console: {message.text}")
        if message.type == "error"
        else None,
    )
    page.goto(server.url + "/", wait_until="networkidle")
    return tab


@pytest.fixture()
def hosted(browser: Browser, hosted_server: HostedServer) -> Iterator[Tab]:
    """The hosted page, loaded and at its first question. Any console or
    page error the test did not remove from ``problems`` fails it."""
    tab = open_tab(browser, hosted_server)
    expect(tab.page.locator("#status")).to_have_text("Stage: INTERVIEW")
    yield tab
    tab.page.context.close()
    assert tab.problems == [], tab.problems


def answer_interview(page: Page) -> None:
    for text in ANSWERS:
        page.fill("#message", text)
        with page.expect_response(lambda r: r.url.endswith("/messages")):
            page.click("#send")
        expect(page.locator("#send")).to_be_enabled()
    expect(page.locator("#status")).to_have_text("Stage: SELECTION")


def complete_walk(tab: Tab) -> None:
    """Three answers, a choice, generation — the six POSTs of R67."""
    answer_interview(tab.page)
    choose(tab.page, "Serverless")
    generate(tab.page)


def header_of(request: Request) -> str | None:
    return request.header_value(HEADER)


class TestTheBanner:
    def test_the_hosted_page_shows_the_r50_text(self, hosted: Tab) -> None:
        posture = hosted.page.locator("p.posture")
        expect(posture).to_have_count(1)
        expect(posture).to_be_visible()
        assert posture.inner_text() == HOSTED_TEXT

    def test_the_hosted_page_does_not_show_the_localhost_sentence(self, hosted: Tab) -> None:
        text = hosted.page.inner_text("body")
        assert "Do not expose this port" not in text
        assert "Localhost demo" not in text
        assert "Do not expose this port" not in hosted.page.content()

    def test_the_localhost_page_still_shows_the_localhost_sentence(self, page: Page) -> None:
        posture = page.locator("p.posture")
        expect(posture).to_have_count(1)
        expect(posture).to_be_visible()
        assert posture.inner_text() == LOCALHOST_TEXT

    def test_the_localhost_page_does_not_show_the_hosted_sentence(self, page: Page) -> None:
        text = page.inner_text("body")
        assert "Public demo" not in text
        assert "stored temporarily" not in text
        assert "Public demo" not in page.content()

    def test_the_two_pages_differ_in_that_element_and_nowhere_else(
        self, hosted: Tab, page: Page
    ) -> None:
        """Drawn by a real engine from both servers: same structure, same
        stylesheet, same script; one paragraph's text differs."""
        outline = """() => [...document.querySelectorAll('body *')]
            .filter(n => !n.closest('#transcript') && !n.closest('#message-label'))
            .map(n => n.tagName + '#' + n.id + '.' + n.className
                 + (n.children.length ? '' : '=' + n.textContent.trim()))"""
        there, here = hosted.page.evaluate(outline), page.evaluate(outline)
        assert len(there) == len(here) > 60
        differing = [(a, b) for a, b in zip(there, here, strict=True) if a != b]
        assert differing == [(f"P#.posture={HOSTED_TEXT}", f"P#.posture={LOCALHOST_TEXT}")]

    @pytest.mark.parametrize("width", [390, 900, 1280])
    def test_the_hosted_banner_does_not_widen_the_page(self, hosted: Tab, width: int) -> None:
        """The hosted sentence is twice as long as the localhost one. Checked
        with the tree's own overflow probe, whose ability to see an overflow
        ``test_workbench.py`` demonstrates."""
        hosted.page.set_viewport_size({"width": width, "height": 800})
        seen = [hosted.page.evaluate(OVERFLOW)]
        answer_interview(hosted.page)
        seen.append(hosted.page.evaluate(OVERFLOW))
        choose(hosted.page, "Classic three-tier")
        seen.append(hosted.page.evaluate(OVERFLOW))
        generate(hosted.page)
        seen.append(hosted.page.evaluate(OVERFLOW))
        assert seen == [{"page": 0, "outside": []}] * 4

    def test_the_hosted_banner_wraps_inside_the_window_when_narrow(self, hosted: Tab) -> None:
        """The premise of the test above at 390: the sentence does not fit on
        one line there, so "no overflow" is the banner wrapping, not a banner
        that happened to be short enough."""
        hosted.page.set_viewport_size({"width": 390, "height": 800})
        box = hosted.page.locator("p.posture").bounding_box()
        assert box is not None
        line_height = float(
            hosted.page.evaluate(
                "parseFloat(getComputedStyle(document.querySelector('p.posture')).lineHeight)"
                " || parseFloat(getComputedStyle(document.querySelector('p.posture')).fontSize)"
                " * 1.2"
            )
        )
        assert box["height"] > line_height * 1.5, (box, line_height)
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390.5


class TestTheHostedWalk:
    def test_a_complete_walk_succeeds_with_no_console_or_page_error(self, hosted: Tab) -> None:
        """Three answers, a choice, generation, a preview and all three
        downloads. The fixture fails the test on any console or page error."""
        complete_walk(hosted)
        page = hosted.page
        assert shown(page, "ready-badge")
        assert page.locator("#downloads .file-name").all_inner_texts() == FILES
        # a preview: the cost estimate opens by itself, then another is asked for
        assert preview_text(page).startswith("# Monthly cost estimate")
        item = page.locator('#downloads [data-file="architecture.md"]')
        with page.expect_response(lambda r: r.url.endswith("/architecture.md")) as preview:
            item.get_by_role("button").click()
        expect(item).to_have_class("file is-previewing")
        assert preview.value.status == 200
        assert preview_text(page).startswith("# ")
        # all three downloads, by clicking the links a reader would click
        saved: dict[str, bytes] = {}
        for name in FILES:
            link = page.locator(f'#downloads [data-file="{name}"] a')
            with page.expect_download() as download:
                link.click()
            assert download.value.suggested_filename == name
            with open(download.value.path(), "rb") as handle:
                saved[name] = handle.read()
        assert saved["terraform.zip"][:2] == b"PK"
        assert saved["architecture.md"].decode("utf-8") == preview_text(page)
        assert all(len(content) > 100 for content in saved.values())
        assert page.title() == "draftsmith"

    def test_the_walk_is_served_with_the_hosted_headers(self, hosted: Tab) -> None:
        """The page worked *under* the hosted headers: every response the
        browser got during the walk carried them."""
        responses: list[Any] = []
        hosted.page.on("response", lambda response: responses.append(response))
        complete_walk(hosted)
        link = hosted.page.locator('#downloads [data-file="terraform.zip"] a')
        download = hosted.page.request.get(hosted.url + str(link.get_attribute("href")))
        static = hosted.page.request.get(hosted.url + "/static/app.js")
        assert len(responses) >= 5
        policies = set()
        for response in [*responses, download, static]:
            headers = response.headers
            assert headers["strict-transport-security"] == "max-age=31536000", response.url
            assert headers["x-robots-tag"] == "noindex, nofollow", response.url
            is_static = response.url.startswith(hosted.url + "/static/")
            expected = "public, max-age=300, s-maxage=86400" if is_static else "no-store"
            assert headers["cache-control"] == expected, response.url
            policies.add(expected)
        assert len(policies) == 2, "the walk saw both a cacheable and an uncacheable response"

    def test_the_transcript_shows_what_was_typed(self, hosted: Tab) -> None:
        answer_interview(hosted.page)
        said = hosted.page.locator("#transcript .turn-user .text").all_inner_texts()
        assert said == list(ANSWERS)


class TestEveryPostCarriesItsDigest:
    def test_six_posts_each_with_the_digest_of_the_bytes_the_server_received(
        self, hosted: Tab
    ) -> None:
        complete_walk(hosted)
        received = hosted.received()
        assert [post.path.rsplit("/", 1)[-1] for post in received] == [
            "sessions",
            "messages",
            "messages",
            "messages",
            "select",
            "deliverables",
        ]
        assert mismatches(received) == []
        for post in received:
            assert post.header is not None and len(post.header) == 64
            assert post.header == post.header.lower()
            assert post.header == hashlib.sha256(post.body).hexdigest(), post.path

    def test_the_two_posts_without_a_body_carry_the_empty_digest(self, hosted: Tab) -> None:
        complete_walk(hosted)
        received = hosted.received()
        bodiless = [post for post in received if post.path.endswith(("/sessions", "/deliverables"))]
        assert len(bodiless) == 2
        for post in bodiless:
            assert post.body == b""
            assert post.header == EMPTY_DIGEST
        assert hashlib.sha256(b"").hexdigest() == EMPTY_DIGEST

    def test_the_four_posts_with_a_body_carry_the_digest_of_its_utf8_bytes(
        self, hosted: Tab
    ) -> None:
        complete_walk(hosted)
        with_body = [post for post in hosted.received() if post.body]
        assert len(with_body) == 4
        first = with_body[0]
        assert json.loads(first.body.decode("utf-8")) == {"message": ANSWERS[0]}
        assert first.header == hashlib.sha256(first.body).hexdigest()
        # Premise: for this answer, bytes and characters differ — so a digest
        # of the JSON text taken any other way would not have matched.
        text = first.body.decode("utf-8")
        assert len(first.body) > len(text)
        assert first.header != hashlib.sha256(text.encode("utf-16-le")).hexdigest()
        escaped = json.dumps({"message": ANSWERS[0]}).encode("ascii")
        assert first.header != hashlib.sha256(escaped).hexdigest()
        assert json.loads(with_body[3].body) == {"candidate_id": "serverless"}

    def test_what_the_browser_reports_sending_is_what_the_server_received(
        self, hosted: Tab
    ) -> None:
        complete_walk(hosted)
        posts, received = hosted.posts(), hosted.received()
        assert len(posts) == len(received) == 6
        for request, arrived in zip(posts, received, strict=True):
            assert request.url.endswith(arrived.path)
            assert header_of(request) == arrived.header
            sent = request.post_data_buffer
            assert (sent or b"") == arrived.body
            assert header_of(request) == hashlib.sha256(sent or b"").hexdigest()
        assert [request.post_data_buffer for request in posts if not request.post_data_buffer] == [
            None,
            None,
        ]

    def test_the_detector_reports_a_body_that_is_not_what_was_digested(self, hosted: Tab) -> None:
        """The control. One message is altered in flight — the header left as
        the page computed it, the body replaced — and the same detector that
        found nothing in the tests above names that request."""

        def tamper(route: Route) -> None:
            route.continue_(post_data=json.dumps({"message": "replaced in flight"}))

        hosted.page.route("**/messages", tamper)
        hosted.page.fill("#message", ANSWERS[0])
        with hosted.page.expect_response(lambda r: r.url.endswith("/messages")):
            hosted.page.click("#send")
        expect(hosted.page.locator("#send")).to_be_enabled()
        hosted.page.unroute("**/messages")
        received = hosted.received()
        assert [post.path.rsplit("/", 1)[-1] for post in received] == ["sessions", "messages"]
        assert json.loads(received[1].body) == {"message": "replaced in flight"}
        assert mismatches(received) == [received[1].path]
        assert mismatches(received[:1]) == []

    def test_a_retried_request_carries_the_digest_again(self, hosted: Tab) -> None:
        """The retry button re-sends the identical request; it is a POST like
        any other. The first attempt is answered 502 by the test, which the
        browser reports on its console — that one error is expected, is
        checked, and is removed; anything else still fails the test."""
        failed_once: list[Route] = []

        def fail_first(route: Route) -> None:
            if failed_once:
                route.continue_()
                return
            failed_once.append(route)
            route.fulfill(
                status=502,
                content_type="application/json",
                body=json.dumps(
                    {"error": {"code": "stage_error", "message": "try again", "retryable": True}}
                ),
            )

        hosted.page.route("**/messages", fail_first)
        hosted.page.fill("#message", ANSWERS[0])
        hosted.page.click("#send")
        expect(hosted.page.locator("#error-message")).to_contain_text("stage_error (502)")
        expect(hosted.page.locator("#retry")).to_be_visible()
        with hosted.page.expect_response(lambda r: r.url.endswith("/messages") and r.status == 200):
            hosted.page.click("#retry")
        expect(hosted.page.locator("#send")).to_be_enabled()
        hosted.page.unroute("**/messages")
        attempts = [request for request in hosted.posts() if request.url.endswith("/messages")]
        assert len(attempts) == 2
        assert header_of(attempts[0]) == header_of(attempts[1])
        resent = attempts[1].post_data_buffer or b""
        assert header_of(attempts[1]) == hashlib.sha256(resent).hexdigest()
        assert mismatches(hosted.received()) == []
        assert len(hosted.problems) == 1 and "502" in hosted.problems[0], hosted.problems
        hosted.problems.clear()

    def test_the_localhost_page_sends_the_header_too(
        self, browser: Browser, base_url: str
    ) -> None:
        """R66 is one script for both modes: the header is sent on every
        POST, hosted or not."""
        context = browser.new_context()
        page = context.new_page()
        posts: list[Request] = []
        page.on(
            "request",
            lambda request: posts.append(request) if request.method == "POST" else None,
        )
        page.goto(base_url + "/", wait_until="networkidle")
        expect(page.locator("#status")).to_have_text("Stage: INTERVIEW")
        page.fill("#message", ANSWERS[0])
        with page.expect_response(lambda r: r.url.endswith("/messages")):
            page.click("#send")
        expect(page.locator("#send")).to_be_enabled()
        assert len(posts) == 2
        assert header_of(posts[0]) == EMPTY_DIGEST
        assert header_of(posts[1]) == hashlib.sha256(posts[1].post_data_buffer or b"").hexdigest()
        context.close()

    def test_a_get_is_not_given_the_header(self, hosted: Tab) -> None:
        """R66 says POST. The previews and the static files are GETs."""
        complete_walk(hosted)
        gets = [request for request in hosted.requests if request.method == "GET"]
        assert len(gets) >= 4
        assert [request.url for request in gets if header_of(request) is not None] == []


#: Two ways a page finds itself without Web Crypto. On a real insecure origin
#: ``crypto`` exists and ``crypto.subtle`` does not; an old engine has neither.
WITHOUT_WEB_CRYPTO = {
    "no-subtle": (
        "Object.defineProperty(Crypto.prototype, 'subtle', "
        "{get: function () { return undefined; }, configurable: true});"
    ),
    "no-crypto": (
        "Object.defineProperty(window, 'crypto', "
        "{get: function () { return undefined; }, configurable: true});"
    ),
}


class TestWithoutWebCrypto:
    @pytest.mark.parametrize("removed", sorted(WITHOUT_WEB_CRYPTO))
    def test_the_error_box_says_no_web_crypto_and_no_post_is_sent(
        self, browser: Browser, hosted_server: HostedServer, removed: str
    ) -> None:
        """Web Crypto is removed before the page's script runs. There is no
        fallback: an unsigned POST would be refused opaquely at the edge, so
        the page says why and sends nothing."""
        tab = open_tab(browser, hosted_server, init_script=WITHOUT_WEB_CRYPTO[removed])
        page = tab.page
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#error-message")).to_contain_text("no_web_crypto")
        assert shown(page, "error")
        assert not shown(page, "retry"), "not retryable: sending it again cannot help"
        assert not shown(page, "spinner")
        # Asking again sends nothing either.
        page.click("#new-design")
        expect(page.locator("#error-message")).to_contain_text("no_web_crypto")
        page.wait_for_load_state("networkidle")
        assert tab.posts() == []
        assert tab.received() == []
        # Premise: the page did load and run, and the removal did take effect.
        assert any(request.url.endswith("/static/app.js") for request in tab.requests)
        assert page.evaluate("!(window.crypto && window.crypto.subtle)") is True
        assert page.locator("p.posture").inner_text() == HOSTED_TEXT
        page.context.close()
        assert tab.problems == [], tab.problems

    def test_control_with_web_crypto_the_same_page_does_send_its_post(
        self, browser: Browser, hosted_server: HostedServer
    ) -> None:
        """The other arm, through the same helper and an init script that
        removes nothing: the first POST leaves the page and arrives signed."""
        tab = open_tab(browser, hosted_server, init_script="window.__untouched = true;")
        expect(tab.page.locator("#status")).to_have_text("Stage: INTERVIEW")
        assert tab.page.evaluate("window.__untouched === true && !!window.crypto.subtle") is True
        assert len(tab.posts()) == 1
        assert [post.header for post in tab.received()] == [EMPTY_DIGEST]
        assert not shown(tab.page, "error")
        tab.page.context.close()
        assert tab.problems == [], tab.problems
