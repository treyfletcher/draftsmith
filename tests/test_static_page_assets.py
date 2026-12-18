"""The page's files as a closed set: what may live under ``web/static/``.

The page loads two typefaces. The R39 policy is ``default-src 'self'``, so
they cannot come from a font host: they are files in the package, served from
the page's own origin. That adds the first binary, third-party files to a
directory the R38 scans read as text, and those scans (see
``test_r38_r39_frontend_headers.py``) look only at the three top-level files.

So the rule here is: every file under ``static/`` is either one of the three
scanned page files, or one of four font-directory files whose bytes are pinned
by digest. Nothing unscanned can change without this file going red.

What this cannot show is that the fonts *render*: that is asserted in
``tests_browser/``, on ``document.fonts`` in a real engine.
"""

from __future__ import annotations

import hashlib
import re

import pytest
from fastapi.testclient import TestClient

from draftsmith.web.app import CONTENT_SECURITY_POLICY, STATIC_DIR

from .web_helpers import app_client, assert_security_headers

FONT_DIR = STATIC_DIR / "fonts"

#: The three files the R38 scans read.
PAGE_FILES = {"app.js", "index.html", "styles.css"}

#: Everything in ``static/fonts/``, by SHA-256. The .woff2 files are the Latin
#: subsets of the variable fonts from the npm packages
#: @fontsource-variable/inter 5.3.2 and @fontsource-variable/jetbrains-mono
#: 5.3.1; the .txt files are the licence each package ships.
PINNED_FONT_FILES = {
    "inter-latin-wght-normal.woff2": (
        "7607354f1c7c3affaa83d5efbc70b35528d5f4a9d2976f5537c21a5ffc9caa90"
    ),
    "jetbrains-mono-latin-wght-normal.woff2": (
        "18be452724bfdc236c074ca94a249a7f41a86752c7d04ab258ce9ed5651f6a7e"
    ),
    "OFL-Inter.txt": "3b0a5fca3d17942cde889069889dedbbbd075e9b599968c82a95f4d944e9b345",
    "OFL-JetBrainsMono.txt": "403581b69dac5cff4079205e01c6b467e56af449ecbd7247693ddb1baafa005b",
}

WOFF2_FILES = sorted(name for name in PINNED_FONT_FILES if name.endswith(".woff2"))


def stylesheet() -> str:
    """styles.css with its comments removed."""
    text = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    return re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)


def css_urls() -> list[str]:
    return [match.strip("\"' ") for match in re.findall(r"url\(([^)]*)\)", stylesheet())]


def font_face_families() -> list[str]:
    blocks = re.findall(r"@font-face\s*\{([^}]*)\}", stylesheet())
    return [re.search(r'font-family:\s*"([^"]+)"', block)[1] for block in blocks]  # type: ignore[index]


class TestTheStaticTreeIsClosed:
    def test_the_whole_tree_is_the_page_files_plus_the_pinned_fonts(self) -> None:
        tree = {
            path.relative_to(STATIC_DIR).as_posix()
            for path in STATIC_DIR.rglob("*")
            if path.is_file()
        }
        assert tree == PAGE_FILES | {f"fonts/{name}" for name in PINNED_FONT_FILES}

    def test_fonts_is_the_only_subdirectory(self) -> None:
        directories = {
            path.relative_to(STATIC_DIR).as_posix()
            for path in STATIC_DIR.rglob("*")
            if path.is_dir()
        }
        assert directories == {"fonts"}

    @pytest.mark.parametrize("name", sorted(PINNED_FONT_FILES))
    def test_every_font_directory_file_has_its_pinned_bytes(self, name: str) -> None:
        digest = hashlib.sha256((FONT_DIR / name).read_bytes()).hexdigest()
        assert digest == PINNED_FONT_FILES[name]

    def test_the_digest_check_can_tell_two_files_apart(self) -> None:
        """Its premise: four different files, four different pins. A table of
        one repeated digest, or a comparison that never ran, would also pass
        the test above."""
        assert len(set(PINNED_FONT_FILES.values())) == len(PINNED_FONT_FILES) == 4
        other = hashlib.sha256((FONT_DIR / WOFF2_FILES[0]).read_bytes() + b"\0").hexdigest()
        assert other != PINNED_FONT_FILES[WOFF2_FILES[0]]

    @pytest.mark.parametrize("name", WOFF2_FILES)
    def test_a_font_file_is_a_woff2_file(self, name: str) -> None:
        assert (FONT_DIR / name).read_bytes()[:4] == b"wOF2"

    @pytest.mark.parametrize(
        ("name", "project"),
        [("OFL-Inter.txt", "The Inter Project Authors"),
         ("OFL-JetBrainsMono.txt", "The JetBrains Mono Project Authors")],
    )
    def test_each_typeface_travels_with_its_licence(self, name: str, project: str) -> None:
        text = (FONT_DIR / name).read_text(encoding="utf-8")
        assert project in text
        assert "SIL Open Font License, Version 1.1" in text
        assert "PERMISSION & CONDITIONS" in text

    def test_the_notice_file_names_both_typefaces(self) -> None:
        notice = (STATIC_DIR.parents[2] / "NOTICE").read_text(encoding="utf-8")
        for name in WOFF2_FILES:
            assert name in notice, name
        assert "OFL-1.1" in notice


class TestTheStylesheetLoadsOnlyItsOwnFonts:
    def test_every_url_is_a_font_file_in_the_package(self) -> None:
        urls = css_urls()
        assert urls, "styles.css loads no fonts at all"
        for url in urls:
            assert re.fullmatch(r"fonts/[a-z0-9-]+\.woff2", url), url
            assert (STATIC_DIR / url).is_file(), url

    def test_every_font_file_is_loaded_and_nothing_else(self) -> None:
        """No dead weight in the package, and no file the pins do not cover."""
        assert sorted(css_urls()) == [f"fonts/{name}" for name in WOFF2_FILES]

    def test_the_stylesheet_imports_nothing(self) -> None:
        assert "@import" not in stylesheet()

    def test_each_declared_family_is_used_and_has_a_system_fallback(self) -> None:
        """A family that is declared but never named in a stack would be
        downloaded for nothing; a stack with no generic fallback would leave
        text outside the Latin subset to the browser's default."""
        css = stylesheet()
        without_faces = re.sub(r"@font-face\s*\{[^}]*\}", "", css)
        families = font_face_families()
        assert len(families) == 2
        for family in families:
            stack = re.search(rf'"{re.escape(family)}",([^;]*);', without_faces)
            assert stack, f"{family} is declared but never used"
            assert re.search(r"\b(sans-serif|monospace)\s*$", stack[1].strip()), stack[1]

    def test_the_page_itself_still_references_only_its_two_files(self) -> None:
        """The fonts are reached through the stylesheet, not preloaded."""
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        assert "fonts/" not in re.sub(r"<!--.*?-->", "", html, flags=re.DOTALL)


class TestFontsAreServedFromTheSameOrigin:
    @pytest.mark.parametrize("name", WOFF2_FILES)
    def test_a_font_is_served_whole_with_its_type_and_the_headers(self, name: str) -> None:
        with app_client() as (http, _, _):
            response = http.get(f"/static/fonts/{name}")
            assert response.status_code == 200
            assert response.headers["content-type"] == "font/woff2"
            assert response.content == (FONT_DIR / name).read_bytes()
            assert_security_headers(response)

    def test_a_missing_font_is_a_404_not_a_fallback_page(self) -> None:
        with app_client() as (http, _, _):
            response = http.get("/static/fonts/absent.woff2")
            assert response.status_code == 404
            assert_security_headers(response)

    def test_the_policy_lets_same_origin_fonts_through_and_no_others(self) -> None:
        """No ``font-src`` directive, so ``default-src 'self'`` governs fonts:
        the package's own files load and a font host would be refused. The
        policy string itself is pinned by the R39 tests."""
        assert "font-src" not in CONTENT_SECURITY_POLICY
        assert CONTENT_SECURITY_POLICY.startswith("default-src 'self'")


class TestTheScriptAndThePageAgree:
    """The script looks every element up by id at load. An id that the page
    does not have is ``null`` there and a TypeError on first use, which no
    text scan of either file alone would notice."""

    def ids_in_page(self) -> list[str]:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return re.findall(r'\sid="([^"]+)"', html)

    def ids_the_script_looks_up(self) -> list[str]:
        source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        return re.findall(r'\bel\("([^"]+)"\)', source)

    def test_the_script_looks_elements_up(self) -> None:
        assert len(self.ids_the_script_looks_up()) >= 25

    def test_every_id_the_script_looks_up_is_in_the_page(self) -> None:
        missing = sorted(set(self.ids_the_script_looks_up()) - set(self.ids_in_page()))
        assert missing == []

    def test_no_id_appears_twice_in_the_page(self) -> None:
        ids = self.ids_in_page()
        assert sorted(ids) == sorted(set(ids))

    def test_the_rail_lists_the_four_steps_in_order(self) -> None:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        assert re.findall(r'data-step="([^"]+)"', html) == [
            "interview",
            "options",
            "design",
            "deliverables",
        ]


def test_the_app_client_helper_is_the_real_app() -> None:
    """The served-font tests above go through ``app_client``; if that helper
    ever pointed at a substitute static directory they would be about nothing."""
    with app_client() as (http, _, _):
        assert isinstance(http, TestClient)
        served = http.get("/static/styles.css").text
        assert served == (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
