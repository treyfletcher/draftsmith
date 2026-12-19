"""Fixtures for the browser tree: a real server, a real Chromium page.

Two rules this file enforces, because a browser suite that quietly runs less
than it appears to is the failure this tree exists to prevent:

* a collection floor — the tree may not shrink below ``COLLECTION_FLOOR``;
* no skips, for any reason — a missing browser is an error, never a skip.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator

import pytest
import uvicorn
from playwright.sync_api import Browser, Page, expect, sync_playwright

from draftsmith.web.provider import create_app_from_env
from draftsmith.web.store import InMemorySessionStore

#: The fewest tests this tree may collect. Raise it when tests are added.
COLLECTION_FLOOR = 74


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    mine = [item for item in items if "tests_browser" in str(item.fspath)]
    if mine and len(mine) < COLLECTION_FLOOR and not config.getoption("-k"):
        raise pytest.UsageError(
            f"tests_browser collected {len(mine)} tests; the floor is {COLLECTION_FLOOR}"
        )


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Iterator[None]:
    outcome = yield
    report = outcome.get_result()  # type: ignore[attr-defined]
    if report.skipped and "tests_browser" in str(item.fspath):
        report.outcome = "failed"
        report.longrepr = "tests_browser allows no skips: " + str(report.longrepr)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="session")
def base_url() -> Iterator[str]:
    """The demo app (no credentials, no network) on a free localhost port."""
    port = _free_port()
    app = create_app_from_env({}, InMemorySessionStore())
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("the draftsmith server did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch()
        yield instance
        instance.close()


@pytest.fixture()
def page(browser: Browser, base_url: str) -> Iterator[Page]:
    context = browser.new_context()
    tab = context.new_page()
    problems: list[str] = []
    tab.on("pageerror", lambda error: problems.append(f"pageerror: {error}"))
    # A resource the policy refuses (a font from another origin, an inline
    # style) is reported on the console, not as a page error.
    tab.on(
        "console",
        lambda message: problems.append(f"console: {message.text}")
        if message.type == "error"
        else None,
    )
    tab.goto(base_url + "/", wait_until="networkidle")
    expect(tab.locator("#status")).to_have_text("Stage: INTERVIEW")
    yield tab
    context.close()
    assert problems == [], problems
