"""The chat page as a reader meets it: stylesheet applied, script running.

Every assertion here is about *computed* state in a real engine. The bugs this
file was written for were invisible to anything that only read the script: the
script set ``hidden`` correctly and the stylesheet's own ``display`` rules
overrode it.

Waiting is done with ``expect(...)``, which polls from the driver. The page is
served with ``default-src 'self'``, which forbids in-page ``eval``, and
``wait_for_function`` polls by evaluating in the page: it only appears to work
when its condition is already true on the first look.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, Route, expect

ANSWERS = ("a document search API", "a few hundred users", "us-east-1")

IS_SHOWN = """(id) => {
  const node = document.getElementById(id);
  const style = getComputedStyle(node);
  const box = node.getBoundingClientRect();
  return style.display !== 'none' && style.visibility !== 'hidden' && box.height > 0;
}"""


def shown(page: Page, element_id: str) -> bool:
    return bool(page.evaluate(IS_SHOWN, element_id))


def stage(page: Page) -> str:
    return str(page.inner_text("#status")).removeprefix("Stage: ")


def answer_interview(page: Page) -> None:
    for text in ANSWERS:
        page.fill("#message", text)
        with page.expect_response(lambda r: r.url.endswith("/messages")):
            page.click("#send")
        expect(page.locator("#send")).to_be_enabled()
    expect(page.locator("#status")).to_have_text("Stage: SELECTION")


def choose(page: Page, candidate_title: str) -> None:
    card = page.locator(".candidate", has_text=candidate_title)
    with page.expect_response(lambda r: r.url.endswith("/select")):
        card.get_by_role("button", name="Choose this approach").click()
    expect(page.locator("#status")).to_have_text("Stage: COMPLETE")
    expect(page.locator("#generate")).to_be_enabled()


class TestHiddenMeansNotShown:
    """`hidden` is how the script hides things; the stylesheet must honour it."""

    def test_every_hidden_element_computes_to_display_none(self, page: Page) -> None:
        offenders = page.evaluate(
            """() => [...document.querySelectorAll('[hidden]')]
                 .filter(n => getComputedStyle(n).display !== 'none')
                 .map(n => n.id || n.className || n.tagName)"""
        )
        assert offenders == []

    def test_the_page_has_hidden_elements_to_check(self, page: Page) -> None:
        """The premise of the test above: an empty set would pass it vacuously."""
        assert page.evaluate("document.querySelectorAll('[hidden]').length") >= 4

    def test_a_shown_element_is_still_shown(self, page: Page) -> None:
        """The other arm: a rule that hid everything would pass the first test."""
        assert shown(page, "message-form")
        assert shown(page, "transcript")


class TestSpinner:
    def test_idle_at_the_start_shows_no_spinner(self, page: Page) -> None:
        assert stage(page) == "INTERVIEW"
        assert not shown(page, "spinner")

    def test_the_spinner_appears_while_a_request_is_in_flight(self, page: Page) -> None:
        """Without this arm, 'never shown' would satisfy every other test here.

        The request is held open rather than slowed down, so the in-flight
        window is as long as the assertion needs and no sleep is involved.
        """
        held: list[Route] = []
        page.route("**/messages", lambda route: held.append(route))
        page.fill("#message", ANSWERS[0])
        page.click("#send")
        expect(page.locator("#spinner")).to_be_visible()
        assert shown(page, "spinner")
        assert page.locator("#send").is_disabled()
        held[0].continue_()
        expect(page.locator("#send")).to_be_enabled()
        page.unroute("**/messages")
        assert not shown(page, "spinner")

    def test_idle_at_selection_shows_no_spinner(self, page: Page) -> None:
        answer_interview(page)
        assert not shown(page, "spinner")

    def test_idle_at_complete_shows_no_spinner(self, page: Page) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        assert not shown(page, "spinner")


class TestComposer:
    """The answer box is an INTERVIEW control and belongs to no other stage."""

    def test_it_is_offered_during_the_interview(self, page: Page) -> None:
        assert shown(page, "message-form")

    def test_it_is_gone_at_selection(self, page: Page) -> None:
        answer_interview(page)
        assert not shown(page, "message-form")

    def test_it_is_gone_at_complete(self, page: Page) -> None:
        answer_interview(page)
        choose(page, "Classic three-tier")
        assert not shown(page, "message-form")

    def test_no_stage_conflict_is_reachable_from_the_page(self, page: Page) -> None:
        """The server answers a late message with 409; the page must not be able
        to send one. Asserted on the wire, not on the DOM."""
        conflicts: list[int] = []
        page.on("response", lambda r: conflicts.append(r.status) if r.status == 409 else None)
        answer_interview(page)
        assert page.locator("#send").is_visible() is False
        choose(page, "Serverless")
        assert page.locator("#send").is_visible() is False
        assert conflicts == []


class TestTheChoiceIsCarriedThrough:
    """Picking an approach must change what is designed."""

    @pytest.mark.parametrize(
        ("candidate", "expected_kind", "forbidden_kind"),
        [
            ("Serverless", "lambda_function", "ec2_instance"),
            ("Classic three-tier", "ec2_instance", "lambda_function"),
        ],
    )
    def test_the_design_matches_the_chosen_candidate(
        self, page: Page, candidate: str, expected_kind: str, forbidden_kind: str
    ) -> None:
        answer_interview(page)
        choose(page, candidate)
        components = page.inner_text("#design-components")
        assert len(page.locator("#design-components tr").all()) >= 4
        assert expected_kind in components
        assert forbidden_kind not in components

    def test_the_two_choices_produce_different_designs(self, page: Page, base_url: str) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        first = page.inner_text("#design")
        other = page.context.new_page()
        other.goto(base_url + "/", wait_until="networkidle")
        expect(other.locator("#status")).to_have_text("Stage: INTERVIEW")
        answer_interview(other)
        choose(other, "Classic three-tier")
        assert other.inner_text("#design") != first
