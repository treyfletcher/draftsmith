"""R66, offline: what can be said about the signed-payload header without a browser.

The behaviour — that every POST the page sends carries the SHA-256 of the
bytes it sends, and that without Web Crypto it sends nothing — is asserted in
a real engine, in ``tests_browser/test_hosted_page.py``, against the bytes
the server received. A reading of the script cannot show that and this file
does not pretend to.

What is checked here is the server's half of R66, which needs no browser:
"the server neither requires nor reads the header". And, labelled as what
they are, three constants checked against constants, so that the offline
suite names the header where the next person to edit ``app.js`` is standing.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from draftsmith.web.hosted import create_hosted_app
from draftsmith.web.provider import create_app_from_env
from draftsmith.web.store import InMemorySessionStore

from .dynamo_double import InMemoryDynamoClient
from .hosted_helpers import HOSTING_DIR, PACKAGE, STATIC_DIR, hosted_http

HEADER = "x-amz-content-sha256"
EMPTY_DIGEST = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
BODY = b'{"message": "a document search API"}'

HEADER_VALUES = {
    "absent": None,
    "correct": hashlib.sha256(BODY).hexdigest(),
    "wrong": "0" * 64,
    "empty-digest-on-a-body": EMPTY_DIGEST,
    "upper-case": hashlib.sha256(BODY).hexdigest().upper(),
    "garbage": "not a digest at all; DROP TABLE",
    "unsigned": "UNSIGNED-PAYLOAD",
    "empty": "",
}


def apps() -> dict[str, TestClient]:
    return {
        "hosted-over-dynamo": hosted_http(InMemoryDynamoClient()),
        "hosted-in-memory": TestClient(create_hosted_app(InMemorySessionStore())),
        "localhost": TestClient(create_app_from_env({}, InMemorySessionStore())),
    }



def server_files(package: Path, hosting: Path) -> list[Path]:
    """The server's Python: the package and the entry module (R66, 2026-12-21)."""
    return sorted([*package.rglob("*.py"), hosting / "lambda_handler.py"])


def header_mentions(files: list[Path]) -> list[str]:
    """Names of the files whose text mentions the signed-payload header, any case."""
    return sorted(
        path.name for path in files if "amz-content" in path.read_text(encoding="utf-8").lower()
    )


class TestTheServerNeitherRequiresNorReadsTheHeader:
    @pytest.mark.parametrize("mode", ["hosted-over-dynamo", "hosted-in-memory", "localhost"])
    @pytest.mark.parametrize("name", sorted(HEADER_VALUES))
    def test_r66_a_post_is_answered_the_same_whatever_the_header_says(
        self, mode: str, name: str
    ) -> None:
        http = apps()[mode]
        value = HEADER_VALUES[name]
        headers = {"content-type": "application/json"}
        if value is not None:
            headers[HEADER] = value
        created = http.post("/api/sessions", headers=headers)
        assert created.status_code == 201
        session_id = created.json()["session_id"]
        answered = http.post(f"/api/sessions/{session_id}/messages", content=BODY, headers=headers)
        assert answered.status_code == 200
        reference = apps()[mode]
        reference_id = reference.post("/api/sessions").json()["session_id"]
        expected = reference.post(
            f"/api/sessions/{reference_id}/messages",
            content=BODY,
            headers={"content-type": "application/json"},
        )
        assert answered.text.replace(session_id, "<id>") == expected.text.replace(
            reference_id, "<id>"
        )

    def test_r66_no_shipped_python_mentions_the_header(self) -> None:
        """"Nor reads": the name appears in no module of the server, in code
        or in prose. The server is the code the archive carries — the
        ``draftsmith`` package and ``hosting/lambda_handler.py`` (R66,
        clarified 2026-12-21); ``hosting/smoke.py`` is a client of the public
        URL and must send the header, so it is out of scope by name."""
        files = server_files(PACKAGE, HOSTING_DIR)
        assert len(files) >= 30
        assert all(path.is_file() for path in files)
        assert header_mentions(files) == []

    def test_r66_the_search_above_can_find_the_header_where_it_is(self) -> None:
        assert "amz-content" in (STATIC_DIR / "app.js").read_text(encoding="utf-8").lower()

    def test_r66_control_the_scan_finds_the_header_in_each_place_it_covers(
        self, tmp_path: Path
    ) -> None:
        """The scan's scope and matching, on a stand-in tree: a module deep in
        the package and the entry module are each seen, in any case."""
        package = tmp_path / "draftsmith"
        hosting = tmp_path / "hosting"
        (package / "web").mkdir(parents=True)
        hosting.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "web" / "reader.py").write_text(
            'NAME = "X-Amz-Content-SHA256"\n', encoding="utf-8"
        )
        (hosting / "lambda_handler.py").write_text(
            "# reads x-amz-content-sha256\n", encoding="utf-8"
        )
        (hosting / "smoke.py").write_text('H = "x-amz-content-sha256"\n', encoding="utf-8")
        files = server_files(package, hosting)
        assert header_mentions(files) == ["lambda_handler.py", "reader.py"]
        assert hosting / "smoke.py" not in files

    def test_r66_control_smoke_py_names_the_header_and_is_out_of_scope(self) -> None:
        smoke = HOSTING_DIR / "smoke.py"
        assert header_mentions([smoke]) == ["smoke.py"]
        assert smoke not in server_files(PACKAGE, HOSTING_DIR)


class TestTheScriptNamesWhatR66Names:
    """Constants checked against constants. They cannot show the page
    behaves; ``tests_browser/`` does that."""

    @pytest.fixture(scope="class")
    def script(self) -> str:
        source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        return re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)

    def test_r66_the_header_is_set_in_exactly_one_place(self, script: str) -> None:
        assert script.count(f'"{HEADER}"') == 1
        assert script.lower().count("amz-content") == 1

    def test_r66_the_digest_is_web_cryptos_sha_256(self, script: str) -> None:
        assert re.search(r'crypto\.subtle\.digest\(\s*"SHA-256"', script)
        assert "TextEncoder" in script

    def test_r66_there_is_no_fallback_and_no_unsigned_marker(self, script: str) -> None:
        assert script.count('"no_web_crypto"') == 1
        for fallback in ("UNSIGNED-PAYLOAD", "sha256(", "createHash", "msCrypto", "webkitSubtle"):
            assert fallback not in script, fallback

    def test_r66_nothing_was_added_to_the_static_directory(self) -> None:
        files = sorted(
            path.relative_to(STATIC_DIR).as_posix()
            for path in STATIC_DIR.rglob("*")
            if path.is_file()
        )
        assert files == [
            "app.js",
            "fonts/OFL-Inter.txt",
            "fonts/OFL-JetBrainsMono.txt",
            "fonts/inter-latin-wght-normal.woff2",
            "fonts/jetbrains-mono-latin-wght-normal.woff2",
            "index.html",
            "styles.css",
        ]
