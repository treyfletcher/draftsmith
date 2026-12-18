"""The Workbench layout as a reader meets it: rail, work, transcript.

Same rule as ``test_chat_page.py``: every assertion is about what a real
engine computed or drew, because the page's failures have been of the kind a
reading of the script cannot see. Where a check is about absence (no overflow,
no element created from hostile text, nothing left over from the last design)
there is a sibling test showing the thing it looks for can be seen.
"""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import Page, Route, expect

from .test_chat_page import ANSWERS, answer_interview, choose, shown

FILES = ["architecture.md", "cost-estimate.md", "terraform.zip"]

RAIL = """() => [...document.querySelectorAll('#stages li')].map(li => ({
  step: li.dataset.step,
  current: li.getAttribute('aria-current') === 'step',
  done: li.classList.contains('is-done'),
  said: li.querySelector('.step-state').textContent.trim(),
  disc: getComputedStyle(li.querySelector('.step-num')).backgroundColor,
}))"""

BOX = """(selector) => {
  const box = document.querySelector(selector).getBoundingClientRect();
  return {left: box.left, right: box.right, top: box.top, bottom: box.bottom};
}"""

OVERFLOW = """() => ({
  page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
  outside: [...document.querySelectorAll('body *')]
    .filter(n => !n.classList.contains('sr-only') && n.getClientRects().length)
    .filter(n => n.getBoundingClientRect().right > document.documentElement.clientWidth + 0.5)
    .map(n => n.id || n.className || n.tagName),
})"""


def generate(page: Page) -> None:
    with page.expect_response(lambda r: r.url.endswith("/deliverables")):
        page.click("#generate")
    expect(page.locator("#ready-badge")).to_be_visible()
    expect(page.locator("#preview")).to_be_visible()


def rail(page: Page) -> list[dict[str, object]]:
    return list(page.evaluate(RAIL))


def current_and_done(page: Page) -> tuple[list[object], list[object]]:
    steps = rail(page)
    return (
        [step["step"] for step in steps if step["current"]],
        [step["step"] for step in steps if step["done"]],
    )


def preview_text(page: Page) -> str:
    return str(page.evaluate("document.getElementById('preview').textContent"))


class TestStageRail:
    def test_the_interview_is_the_first_step(self, page: Page) -> None:
        assert current_and_done(page) == (["interview"], [])

    def test_choosing_is_the_second(self, page: Page) -> None:
        answer_interview(page)
        assert current_and_done(page) == (["options"], ["interview"])

    def test_a_design_is_the_third(self, page: Page) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        assert current_and_done(page) == (["design"], ["interview", "options"])

    def test_generated_files_are_the_fourth(self, page: Page) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        generate(page)
        assert current_and_done(page) == (["deliverables"], ["interview", "options", "design"])

    def test_the_state_is_said_as_well_as_coloured(self, page: Page) -> None:
        """Done, current and still-to-come are three colours; each is also a
        word for a reader who cannot see them."""
        answer_interview(page)
        steps = rail(page)
        assert [step["said"] for step in steps] == ["(done)", "(current)", "", ""]
        assert len({step["disc"] for step in steps[:3]}) == 3
        assert steps[2]["disc"] == steps[3]["disc"]


class TestColumns:
    def test_wide_is_rail_then_work_then_transcript(self, page: Page) -> None:
        page.set_viewport_size({"width": 1280, "height": 800})
        rail_box, work, transcript = (
            page.evaluate(BOX, selector) for selector in (".rail", ".work", ".transcript-panel")
        )
        assert rail_box["right"] <= work["left"]
        assert work["right"] <= transcript["left"]
        assert abs(rail_box["top"] - transcript["top"]) < 2

    def test_narrow_is_one_column_in_reading_order(self, page: Page) -> None:
        page.set_viewport_size({"width": 390, "height": 844})
        rail_box, work, transcript = (
            page.evaluate(BOX, selector) for selector in (".rail", ".work", ".transcript-panel")
        )
        assert rail_box["bottom"] <= work["top"]
        assert work["bottom"] <= transcript["top"]
        assert abs(work["left"] - transcript["left"]) < 2

    @pytest.mark.parametrize("width", [390, 900, 1280])
    def test_no_stage_is_wider_than_the_window(self, page: Page, width: int) -> None:
        page.set_viewport_size({"width": width, "height": 800})
        seen = [page.evaluate(OVERFLOW)]
        answer_interview(page)
        seen.append(page.evaluate(OVERFLOW))
        choose(page, "Classic three-tier")
        seen.append(page.evaluate(OVERFLOW))
        generate(page)
        seen.append(page.evaluate(OVERFLOW))
        assert seen == [{"page": 0, "outside": []}] * 4

    def test_the_overflow_probe_can_see_an_overflow(self, page: Page) -> None:
        """The probe above, given a box wider than the window: both of its
        readings must move, or a clean result from it means nothing."""
        page.set_viewport_size({"width": 390, "height": 800})
        assert page.evaluate(OVERFLOW) == {"page": 0, "outside": []}
        page.evaluate(
            """() => {
              const wide = document.createElement('div');
              wide.id = 'too-wide';
              wide.style.width = '900px';
              wide.textContent = 'wider than the window';
              document.querySelector('.work').prepend(wide);
            }"""
        )
        found = page.evaluate(OVERFLOW)
        assert found["page"] > 0
        assert "too-wide" in found["outside"]


class TestTypefaces:
    def test_both_bundled_faces_load(self, page: Page) -> None:
        """The monospace face is first needed by the component table."""
        answer_interview(page)
        choose(page, "Serverless")
        loaded = page.evaluate(
            """() => document.fonts.ready.then(() =>
                 [...document.fonts].filter(f => f.status === 'loaded')
                   .map(f => f.family).sort())"""
        )
        assert [name.strip('"') for name in loaded] == [
            "Inter Variable",
            "JetBrains Mono Variable",
        ]

    @pytest.mark.parametrize(
        ("selector", "family"),
        [("#design-title", "Inter"), ("#design-components .kind", "JetBrains Mono")],
    )
    def test_text_is_drawn_in_the_bundled_face(
        self, page: Page, selector: str, family: str
    ) -> None:
        """Asked of the renderer, not of the stylesheet: which font the glyphs
        on screen came from, by the name inside the font file, and whether it
        was a downloaded face. A face that failed to load would leave the
        computed style unchanged and the text in a system font."""
        answer_interview(page)
        choose(page, "Serverless")
        page.evaluate("document.fonts.ready.then(() => true)")
        cdp = page.context.new_cdp_session(page)
        cdp.send("DOM.enable")
        cdp.send("CSS.enable")
        root = cdp.send("DOM.getDocument")["root"]["nodeId"]
        node = cdp.send("DOM.querySelector", {"nodeId": root, "selector": selector})["nodeId"]
        fonts = cdp.send("CSS.getPlatformFontsForNode", {"nodeId": node})["fonts"]
        assert fonts, "no glyphs were drawn for " + selector
        assert {font["familyName"] for font in fonts} == {family}
        assert all(font["isCustomFont"] for font in fonts)

    def test_nothing_is_fetched_from_another_origin(self, page: Page, base_url: str) -> None:
        requested: list[str] = []
        page.on("request", lambda request: requested.append(request.url))
        answer_interview(page)
        choose(page, "Serverless")
        generate(page)
        assert any(url.endswith(".woff2") for url in requested), "no font was requested"
        assert [url for url in requested if not url.startswith(base_url + "/")] == []


class TestDeliverables:
    def test_before_generation_there_is_only_the_button(self, page: Page) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        assert shown(page, "generate")
        assert not shown(page, "ready-badge")
        assert not shown(page, "downloads")
        assert not shown(page, "preview")

    def test_after_generation_the_three_files_replace_the_button(self, page: Page) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        generate(page)
        assert shown(page, "ready-badge")
        assert not shown(page, "generate")
        names = page.locator("#downloads .file-name").all_inner_texts()
        assert names == FILES

    def test_every_file_downloads_as_an_attachment(self, page: Page, base_url: str) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        generate(page)
        links = page.locator("#downloads a").all()
        assert [link.get_attribute("download") for link in links] == FILES
        for link in links:
            response = page.request.get(base_url + str(link.get_attribute("href")))
            assert response.status == 200
            assert response.headers["content-disposition"].startswith("attachment")
            assert len(response.body()) > 100

    def test_the_cost_estimate_opens_by_itself(self, page: Page) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        generate(page)
        text = preview_text(page)
        assert text.startswith("# Monthly cost estimate")
        assert "**Total: 3.68 USD per month**" in text
        marked = page.locator("#downloads .is-previewing").all()
        assert [item.get_attribute("data-file") for item in marked] == ["cost-estimate.md"]
        pressed = page.locator('#downloads button[aria-pressed="true"]').all_inner_texts()
        assert pressed == ["Previewing"]

    def test_previewing_another_file_shows_that_file(self, page: Page, base_url: str) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        generate(page)
        before = preview_text(page)
        item = page.locator('#downloads [data-file="architecture.md"]')
        with page.expect_response(lambda r: r.url.endswith("/architecture.md")):
            item.get_by_role("button").click()
        expect(item).to_have_class("file is-previewing")
        after = preview_text(page)
        assert after != before
        served = page.request.get(base_url + str(item.locator("a").get_attribute("href")))
        assert after == served.text()
        marked = page.locator("#downloads .is-previewing").all()
        assert [node.get_attribute("data-file") for node in marked] == ["architecture.md"]

    def test_the_archive_offers_no_preview(self, page: Page) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        generate(page)
        assert page.locator("#downloads button").count() == 2
        assert page.locator('#downloads [data-file="terraform.zip"] button').count() == 0


class TestApproachPanel:
    @pytest.mark.parametrize(
        ("picked", "other"),
        [("Serverless", "Classic three-tier"), ("Classic three-tier", "Serverless")],
    )
    def test_it_shows_both_options_and_marks_the_one_picked(
        self, page: Page, picked: str, other: str
    ) -> None:
        answer_interview(page)
        choose(page, picked)
        assert shown(page, "approach")
        cards = page.locator("#approach-list .candidate")
        assert cards.count() == 2
        chosen = page.locator("#approach-list .candidate.is-chosen")
        assert chosen.count() == 1
        assert picked in chosen.inner_text()
        assert "Chosen" in chosen.inner_text()
        muted = page.locator("#approach-list .candidate.is-muted")
        assert muted.count() == 1
        assert other in muted.inner_text()
        assert "Chosen" not in muted.inner_text()

    def test_it_gives_the_reason_and_offers_no_second_choice(self, page: Page) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        assert len(page.inner_text("#approach-rationale")) > 40
        assert page.get_by_role("button", name="Choose this approach").count() == 0

    def test_it_is_absent_until_there_is_a_choice(self, page: Page) -> None:
        assert not shown(page, "approach")
        answer_interview(page)
        assert not shown(page, "approach")
        assert page.get_by_role("button", name="Choose this approach").count() == 2


class TestNewDesign:
    def test_it_starts_the_interview_over(self, page: Page) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        generate(page)
        with page.expect_response(lambda r: r.url.endswith("/api/sessions")):
            page.click("#new-design")
        expect(page.locator("#status")).to_have_text("Stage: INTERVIEW")
        assert current_and_done(page) == (["interview"], [])
        assert page.locator("#transcript li").count() == 1
        for panel in ("candidates", "design", "deliverables", "approach", "preview"):
            assert not shown(page, panel), panel
        assert preview_text(page) == ""
        assert shown(page, "message-form")

    def test_nothing_of_the_last_design_follows_into_the_next(self, page: Page) -> None:
        answer_interview(page)
        choose(page, "Serverless")
        generate(page)
        with page.expect_response(lambda r: r.url.endswith("/api/sessions")):
            page.click("#new-design")
        expect(page.locator("#status")).to_have_text("Stage: INTERVIEW")
        answer_interview(page)
        choose(page, "Classic three-tier")
        assert "Classic three-tier" in page.locator("#approach-list .is-chosen").inner_text()
        assert "ec2_instance" in page.inner_text("#design-components")
        assert shown(page, "generate")
        assert not shown(page, "ready-badge")
        assert not shown(page, "preview")
        assert page.locator("#downloads li").count() == 0

    def test_it_cannot_be_pressed_while_a_request_is_in_flight(self, page: Page) -> None:
        held: list[Route] = []
        page.route("**/messages", lambda route: held.append(route))
        page.fill("#message", ANSWERS[0])
        page.click("#send")
        expect(page.locator("#spinner")).to_be_visible()
        assert page.locator("#new-design").is_disabled()
        held[0].continue_()
        expect(page.locator("#new-design")).to_be_enabled()
        page.unroute("**/messages")


MARKUP = (
    "<img src=x onerror=\"document.title='changed'\">"
    "<script>document.title='changed'</script><svg onload=\"document.title='changed'\">"
)
UNBROKEN = "W" * 400


def hostile_view(stage: str) -> dict[str, object]:
    """A session view no honest server sends: markup and 400-character words
    in every slot the page draws."""
    candidate = {
        "id": "x",
        "title": MARKUP + UNBROKEN,
        "summary": MARKUP + UNBROKEN,
        "tradeoffs": [MARKUP, UNBROKEN],
    }
    complete = stage == "COMPLETE"
    return {
        "session_id": "11111111-1111-4111-8111-111111111111",
        "stage": stage,
        "transcript": [
            {"role": "assistant", "text": MARKUP + UNBROKEN},
            {"role": "user", "text": UNBROKEN + MARKUP},
        ],
        "question": MARKUP + UNBROKEN if stage == "INTERVIEW" else None,
        "candidates": [candidate, {**candidate, "id": "y"}] if stage == "SELECTION" else None,
        "selection": {"candidate_id": "x", "rationale": MARKUP + UNBROKEN} if complete else None,
        "design": {
            "title": MARKUP + UNBROKEN,
            "overview": UNBROKEN + MARKUP,
            "region": UNBROKEN[:120],
            "components": [{"name": UNBROKEN, "kind": MARKUP + UNBROKEN, "summary": MARKUP}],
        }
        if complete
        else None,
        "deliverables": FILES if complete else None,
        "deliverables_ready": False,
    }


def load_view(page: Page, view: dict[str, object]) -> None:
    """Hand the page a view of the test's choosing through 'New design'."""
    page.route(
        "**/api/sessions",
        lambda route: route.fulfill(
            status=201, content_type="application/json", body=json.dumps(view)
        ),
    )
    page.click("#new-design")
    # The stage alone is not proof the view arrived: the page may already be
    # at that stage. The first turn of the transcript is the view's own.
    expect(page.locator("#transcript li").first).to_contain_text("<img src=x")
    expect(page.locator("#status")).to_have_text(f"Stage: {view['stage']}")
    page.unroute("**/api/sessions")


class TestHostileContentIsOnlyText:
    """R38 in a real engine: the offline suite shows no markup sink is written
    in the script; this shows none is reached."""

    @pytest.mark.parametrize("stage", ["INTERVIEW", "SELECTION", "COMPLETE"])
    def test_markup_in_a_view_creates_no_element_and_runs_nothing(
        self, page: Page, stage: str
    ) -> None:
        before = page.evaluate("document.querySelectorAll('*').length")
        assert before > 50
        load_view(page, hostile_view(stage))
        made = page.evaluate(
            "document.querySelectorAll('.workbench img, .workbench script, .workbench svg').length"
        )
        assert made == 0
        assert page.title() == "draftsmith"
        assert "<img src=x" in page.inner_text(".workbench")

    @pytest.mark.parametrize("stage", ["INTERVIEW", "SELECTION", "COMPLETE"])
    @pytest.mark.parametrize("width", [390, 1280])
    def test_an_unbreakable_word_does_not_widen_the_page(
        self, page: Page, stage: str, width: int
    ) -> None:
        page.set_viewport_size({"width": width, "height": 800})
        load_view(page, hostile_view(stage))
        assert UNBROKEN[:40] in page.inner_text(".workbench").replace("\n", "")
        assert page.evaluate(OVERFLOW) == {"page": 0, "outside": []}
