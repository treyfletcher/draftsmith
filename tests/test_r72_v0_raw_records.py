"""R72 V0 over the archive's raw records (AC27 as amended 2026-12-21; S49, S50).

Written by the reviewer of increment 7, after merge. ``zipfile`` reads a
member's name from the central directory and, from Python 3.12, renames it
after an Info-ZIP Unicode Path extra field (``0x7075``) that 3.11 ignores; it
also accepts a local header whose name differs in bytes but not once decoded,
and it extracts a file ``pkg/x`` and a member ``pkg/x/y.py`` into one tree in
an order-dependent way. V0 therefore reads the raw records itself — the
central directory's extra field, and the local header at ``header_offset`` —
and judges every name by its stored bytes, without extracting or
decompressing anything.

The same assertions run under every interpreter in CI's matrix (3.11 and
3.12); each S49 test also states which ``zipfile`` behaviour the interpreter
running it has, so a green matrix shows the verdict is the same under both.
"""

from __future__ import annotations

import importlib
import struct
import subprocess
import sys
import zipfile
import zlib
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from tests.test_r70_r73_package import (
    DIR_MODE,
    FILE_MODE,
    HOSTING_DIR,
    SOURCE_FILES,
    compliant_members,
    entry,
    stub_archive,
    write_entries,
)

#: ``zipfile`` applies a Unicode Path extra field from 3.12 on (S49's premise).
APPLIES_UNICODE_PATH = sys.version_info >= (3, 12)


@pytest.fixture()
def verifier(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    monkeypatch.syspath_prepend(str(HOSTING_DIR))
    module = importlib.import_module("verify_package")
    assert Path(str(module.__file__)).resolve() == (HOSTING_DIR / "verify_package.py").resolve()
    yield module


@pytest.fixture()
def source(tmp_path: Path) -> Path:
    root = tmp_path / "source"
    for name, data in SOURCE_FILES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


def unicode_path_field(
    stored: str, held: bytes, *, version: int = 1, crc: int | None = None
) -> bytes:
    """A ``0x7075`` record for a member stored as ``stored`` whose field holds ``held``."""
    checksum = zlib.crc32(stored.encode("ascii")) if crc is None else crc
    data = struct.pack("<BL", version, checksum) + held
    return struct.pack("<HH", 0x7075, len(data)) + data


#: A harmless extra field of the kind Info-ZIP writes (extended timestamp).
TIMESTAMP_FIELD = struct.pack("<HHB", 0x5455, 5, 1) + struct.pack("<L", 1_767_225_600)


def with_extra(path: Path, name: str, field: bytes, where: str) -> Path:
    """Append member ``name`` carrying ``field`` in its local header, its
    central-directory record, or both. ``zipfile`` writes one extra block to
    both records, so the field is written as a same-length placeholder and
    the chosen occurrences are rewritten in place."""
    placeholder = struct.pack("<H", 0xCAFE) + field[2:]
    with zipfile.ZipFile(path, "a") as archive:
        info = entry(name, FILE_MODE)
        info.extra = placeholder
        archive.writestr(info, b"X = 1\n")
    data = path.read_bytes()
    assert data.count(placeholder) == 2, "one local and one central record"
    local = data.index(placeholder)
    central = data.index(placeholder, local + 1)
    out = bytearray(data)
    for offset in {"local": [local], "central": [central], "both": [local, central]}[where]:
        out[offset : offset + len(field)] = field
    path.write_bytes(bytes(out))
    return path


def base_archive(
    tmp_path: Path, source: Path, extra: list[tuple[Any, bytes]] | None = None
) -> Path:
    return write_entries(tmp_path / "archive.zip", compliant_members(source), extra or [])


def v0_lines(found: list[str]) -> list[str]:
    return [line for line in found if line.startswith("V0")]


def rules(lines: list[str]) -> set[str]:
    return {line.split(":", 1)[0] for line in lines}


def run_cli(archive: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(HOSTING_DIR / "verify_package.py"), str(archive)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


# --- S49: the Unicode Path extra field ------------------------------------------------------------

#: What a field may hold: a different canonical name, a traversal, the same
#: name, an empty name, a name under the package, and a name with a CRC that
#: matches nothing (no ``zipfile`` applies that one).
HELD = {
    "other-name": (b"pkg/b.py", None),
    "traversal": (b"../escape.py", None),
    "same-name": (b"pkg/a.py", None),
    "empty": (b"", None),
    "into-the-package": (b"draftsmith/__init__.py", None),
    "crc-mismatch": (b"pkg/b.py", 0),
}


class TestS49UnicodePathField:
    @pytest.mark.parametrize("where", ["central", "local", "both"])
    @pytest.mark.parametrize("held", list(HELD))
    def test_ac27_s49_a_unicode_path_field_is_one_v0_line_naming_the_stored_name(
        self, verifier: ModuleType, tmp_path: Path, source: Path, where: str, held: str
    ) -> None:
        name, crc = HELD[held]
        archive = with_extra(
            base_archive(tmp_path, source),
            "pkg/a.py",
            unicode_path_field("pkg/a.py", name, crc=crc),
            where,
        )
        assert verifier.static_violations(archive, source) == [
            "V0: Unicode Path extra field (0x7075): 'pkg/a.py'"
        ]

    def test_ac27_s49_premise_this_interpreters_zipfile_reads_the_member_as_shown(
        self, tmp_path: Path, source: Path
    ) -> None:
        """Why V0 cannot rely on ``ZipInfo.filename``: under 3.12+ the member
        above reads as the field's name, under 3.11 as the stored one. CI runs
        this file under both, and the test above asserts the same verdict."""
        archive = with_extra(
            base_archive(tmp_path, source),
            "pkg/a.py",
            unicode_path_field("pkg/a.py", b"../escape.py"),
            "central",
        )
        with zipfile.ZipFile(archive) as opened:
            (info,) = [i for i in opened.infolist() if i.orig_filename == "pkg/a.py"]
        assert info.filename == ("../escape.py" if APPLIES_UNICODE_PATH else "pkg/a.py")

    def test_ac27_s49_the_field_hides_nothing_from_the_later_rules(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        """A field naming a package module over a member stored as ``.env``:
        V4 still judges the stored name, on every interpreter."""
        archive = with_extra(
            base_archive(tmp_path, source),
            "pkg/.env",
            unicode_path_field("pkg/.env", b"pkg/fine.py"),
            "both",
        )
        assert verifier.static_violations(archive, source) == [
            "V0: Unicode Path extra field (0x7075): 'pkg/.env'",
            "V4: environment file: pkg/.env",
        ]

    @pytest.mark.parametrize(
        "field",
        [
            struct.pack("<HH", 0x7075, 3) + b"\x01\x00\x00",
            unicode_path_field("pkg/a.py", b"\xff\xfe"),
        ],
        ids=["too-short", "not-utf8"],
    )
    def test_ac27_s49_a_malformed_field_is_refused_alike_on_every_interpreter(
        self, verifier: ModuleType, tmp_path: Path, source: Path, field: bytes
    ) -> None:
        """3.12+ refuses to open these archives and 3.11 opens them; the
        verifier gives the one same line on both, and V7 extracts nothing."""
        archive = with_extra(base_archive(tmp_path, source), "pkg/a.py", field, "central")
        line = (
            "V0: the central directory cannot be read: "
            "a malformed Unicode Path extra field (0x7075)"
        )
        assert verifier.static_violations(archive, source) == [line]
        assert verifier.v0_violations(archive) == [line]

    def test_ac27_s49_the_cli_exits_1_with_the_v0_line_and_no_traceback(
        self, tmp_path: Path, source: Path
    ) -> None:
        for name, field in [
            ("ok.zip", unicode_path_field("pkg/a.py", b"pkg/b.py")),
            ("bad.zip", unicode_path_field("pkg/a.py", b"\xff")),
        ]:
            archive = base_archive(tmp_path, source)
            archive = archive.rename(tmp_path / name)
            with_extra(archive, "pkg/a.py", field, "both")
            completed = run_cli(archive)
            assert completed.returncode == 1, completed.stdout + completed.stderr
            assert "Traceback" not in completed.stderr, completed.stderr
            assert any(
                line.startswith("V0: ") and "0x7075" in line
                for line in completed.stdout.splitlines()
            ), completed.stdout

    def test_ac27_s49_v7_extracts_nothing_carrying_the_field(
        self, verifier: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(verifier, "v7_platform_problem", lambda: None)
        stub = stub_archive(verifier, tmp_path)
        assert verifier.check_v7(stub) == [], "the control: the stub archive runs"
        with_extra(
            stub, "pkg/a.py", unicode_path_field("pkg/a.py", b"lambda_handler.py"), "central"
        )
        assert verifier.check_v7(stub) == ["V7: refusing to extract an archive that breaks V0"]

    @pytest.mark.parametrize("where", ["central", "local", "both"])
    def test_ac27_s49_control_another_extra_field_passes(
        self, verifier: ModuleType, tmp_path: Path, source: Path, where: str
    ) -> None:
        archive = with_extra(base_archive(tmp_path, source), "pkg/a.py", TIMESTAMP_FIELD, where)
        assert verifier.static_violations(archive, source) == []

    def test_s49_the_walk_reads_records_not_bytes(self, verifier: ModuleType) -> None:
        """``0x7075`` as the data of another record is not a record; as the
        id of the second record it is."""
        hidden = struct.pack("<HH", 0x5455, 4) + struct.pack("<HH", 0x7075, 0)
        records, overrun = verifier.extra_field_records(hidden)
        assert [header_id for header_id, _ in records] == [0x5455]
        assert not overrun
        second = TIMESTAMP_FIELD + unicode_path_field("a", b"b")
        assert [i for i, _ in verifier.extra_field_records(second)[0]] == [0x5455, 0x7075]
        assert verifier.extra_field_records(struct.pack("<HH", 0x7075, 9) + b"\x01")[1] is True


# --- S50: local-header names, file-and-directory paths, no traceback ------------------------------


def record_offsets(path: Path, name: str) -> tuple[int, int]:
    """The offsets of member ``name``'s local header and central-directory record."""
    data = path.read_bytes()
    with zipfile.ZipFile(path) as opened:
        (local,) = [i.header_offset for i in opened.infolist() if i.orig_filename == name]
    encoded = name.encode("ascii")
    central = [
        offset
        for offset in range(len(data))
        if data.startswith(b"PK\x01\x02", offset)
        and data[offset + 46 : offset + 46 + len(encoded)] == encoded
        and struct.unpack_from("<H", data, offset + 28)[0] == len(encoded)
    ]
    assert len(central) == 1, central
    return local, central[0]


def patch(path: Path, offset: int, new: bytes) -> Path:
    data = bytearray(path.read_bytes())
    data[offset : offset + len(new)] = new
    path.write_bytes(bytes(data))
    return path


def rename_locally(path: Path, name: str, local_name: str) -> Path:
    """Rewrite member ``name``'s local-header name to ``local_name`` (same length)."""
    assert len(name) == len(local_name)
    local, _ = record_offsets(path, name)
    return patch(path, local + 30, local_name.encode("ascii"))


def set_method(path: Path, name: str, method: int) -> Path:
    """Give member ``name`` a compression method in both records (99: AES, unsupported)."""
    local, central = record_offsets(path, name)
    patch(path, local + 8, struct.pack("<H", method))
    return patch(path, central + 10, struct.pack("<H", method))


class TestS50LocalHeaderName:
    @pytest.mark.parametrize(
        ("member", "local_name", "read_by"),
        [
            ("pkg/a.py", "pkg/b.py", None),
            ("pkg/a.py", "../a.pyc", None),
            ("draftsmith/__init__.py", "draftsmith/__INIT__.py", "V2"),
            ("botocore/cacert.pem", "botocore/cacert.PEM", "V4"),
            ("cryptolike/_rust.abi3.so", "cryptolike/_rust.abi3.SO", "V6"),
        ],
        ids=["unread-member", "traversal", "read-by-v2", "read-by-v4", "read-by-v6"],
    )
    def test_ac27_s50_a_local_name_that_differs_is_a_v0_line_and_no_traceback(
        self,
        verifier: ModuleType,
        tmp_path: Path,
        source: Path,
        member: str,
        local_name: str,
        read_by: str | None,
    ) -> None:
        """The three members V2, V4 and V6 read: ``zipfile`` raises on each
        when it opens it, which used to end the verifier in a traceback."""
        archive = base_archive(tmp_path, source, [(entry("pkg/a.py", FILE_MODE), b"A = 1\n")])
        assert verifier.static_violations(archive, source) == [], "the control"
        rename_locally(archive, member, local_name)
        found = verifier.static_violations(archive, source)
        expected = (
            f"V0: its local header names it {local_name.encode()!r}, "
            f"not as the central directory does: {member!r}"
        )
        assert v0_lines(found) == [expected], found
        if read_by is None:
            assert found == [expected]
        else:
            others = [line for line in found if not line.startswith("V0")]
            assert [line.split(":", 1)[0] for line in others] == [read_by], found
            assert member in others[0] and "BadZipFile" in others[0], others
        completed = run_cli(archive)
        assert completed.returncode == 1, completed.stdout + completed.stderr
        assert "Traceback" not in completed.stderr, completed.stderr
        assert expected in completed.stdout.splitlines(), completed.stdout

    def test_ac27_s50_the_same_bytes_under_another_encoding_flag_differ(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        """``zipfile`` compares decoded names, so an ASCII name with the UTF-8
        flag set in one record only passes it; V0 compares what each record
        declares."""
        archive = base_archive(tmp_path, source, [(entry("pkg/a.py", FILE_MODE), b"A = 1\n")])
        local, _ = record_offsets(archive, "pkg/a.py")
        (flags,) = struct.unpack_from("<H", archive.read_bytes(), local + 6)
        patch(archive, local + 6, struct.pack("<H", flags | 0x800))
        with zipfile.ZipFile(archive) as opened:
            assert opened.read("pkg/a.py") == b"A = 1\n", "the premise: zipfile accepts it"
        assert verifier.static_violations(archive, source) == [
            "V0: its local header encodes its name differently from the central directory: "
            "'pkg/a.py'"
        ]

    def test_ac27_s50_no_local_header_at_the_offset_is_a_v0_line(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        archive = base_archive(tmp_path, source)
        local, _ = record_offsets(archive, "draftsmith/__init__.py")
        patch(archive, local, b"XX")
        found = verifier.static_violations(archive, source)
        assert "V0: no local header at its offset: 'draftsmith/__init__.py'" in found, found
        assert rules(found) == {"V0", "V2"}, found
        assert "Traceback" not in run_cli(archive).stderr

    def test_ac27_s50_v0_reads_no_member_data(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        """Every member stored with a method ``zipfile`` cannot decompress:
        V0 still judges all of them, from the headers alone, and finds
        nothing; the rules that read data name each member they could not."""
        archive = base_archive(tmp_path, source)
        with zipfile.ZipFile(archive) as opened:
            names = [info.orig_filename for info in opened.infolist()]
        for name in names:
            set_method(archive, name, 99)
        with zipfile.ZipFile(archive) as opened, pytest.raises(NotImplementedError):
            opened.read(names[0])
        assert verifier.v0_violations(archive) == []
        found = verifier.static_violations(archive, source)
        assert rules(found) == {"V2", "V4", "V6"}, found
        assert all("cannot read" in line or "cannot be read" in line for line in found), found
        completed = run_cli(archive)
        assert completed.returncode == 1 and "Traceback" not in completed.stderr

    def test_ac27_s50_v7_reports_a_member_that_cannot_be_extracted(
        self, verifier: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Well-formed headers, corrupt data: V0 holds, and V7 says it cannot
        extract instead of raising."""
        monkeypatch.setattr(verifier, "v7_platform_problem", lambda: None)
        stub = stub_archive(verifier, tmp_path)
        local, _ = record_offsets(stub, "lambda_handler.py")
        data = stub.read_bytes()
        (name_length, extra_length) = struct.unpack_from("<HH", data, local + 26)
        start = local + 30 + name_length + extra_length
        patch(stub, start, bytes([data[start] ^ 0xFF]))
        assert verifier.v0_violations(stub) == []
        (line,) = verifier.check_v7(stub)
        assert line.startswith("V7: the archive cannot be extracted: "), line


class TestS50FileAndDirectory:
    @pytest.mark.parametrize(
        ("extra", "expected"),
        [
            (
                [(entry("pkg/x", FILE_MODE), b"a"), (entry("pkg/x/y.py", FILE_MODE), b"b")],
                "V0: the file 'pkg/x' is also a directory of 'pkg/x/y.py'",
            ),
            (
                [(entry("pkg/x/y.py", FILE_MODE), b"b"), (entry("pkg/x", FILE_MODE), b"a")],
                "V0: the file 'pkg/x' is also a directory of 'pkg/x/y.py'",
            ),
            (
                [(entry("pkg/x", FILE_MODE), b"a"), (entry("pkg/x/deep/er.py", FILE_MODE), b"b")],
                "V0: the file 'pkg/x' is also a directory of 'pkg/x/deep/er.py'",
            ),
            (
                [(entry("pkg/x", FILE_MODE), b"a"), (entry("pkg/x/z/", DIR_MODE), b"")],
                "V0: the file 'pkg/x' is also a directory of 'pkg/x/z/'",
            ),
            (
                [(entry("lambda_handler.py/x", FILE_MODE), b"b")],
                "V0: the file 'lambda_handler.py' is also a directory of 'lambda_handler.py/x'",
            ),
        ],
        ids=["file-first", "file-last", "deeper", "directory-entry-below", "the-entry-module"],
    )
    def test_ac27_s50_a_file_that_is_a_prefix_directory_is_refused(
        self, verifier: ModuleType, tmp_path: Path, source: Path, extra: Any, expected: str
    ) -> None:
        archive = base_archive(tmp_path, source, extra)
        found = verifier.static_violations(archive, source)
        assert v0_lines(found) == [expected], found
        completed = run_cli(archive)
        assert completed.returncode == 1, completed.stdout + completed.stderr
        assert "Traceback" not in completed.stderr, completed.stderr
        assert expected in completed.stdout.splitlines(), completed.stdout

    @pytest.mark.parametrize(
        "extra",
        [
            [(entry("pkg/x/", DIR_MODE), b""), (entry("pkg/x/y.py", FILE_MODE), b"b")],
            [(entry("pkg/x/y.py", FILE_MODE), b"b"), (entry("pkg/x/", DIR_MODE), b"")],
            [(entry("pkg/x.py", FILE_MODE), b"a"), (entry("pkg/x/y.py", FILE_MODE), b"b")],
            [(entry("pkg/xy", FILE_MODE), b"a"), (entry("pkg/x/y.py", FILE_MODE), b"b")],
        ],
        ids=["directory-entry", "directory-entry-last", "sibling-module", "shared-stem"],
    )
    def test_ac27_s50_control_a_directory_entry_beside_its_contents_passes(
        self, verifier: ModuleType, tmp_path: Path, source: Path, extra: Any
    ) -> None:
        assert verifier.static_violations(base_archive(tmp_path, source, extra), source) == []

    def test_s50_the_rule_is_pure_over_names(self, verifier: ModuleType) -> None:
        assert verifier.v0_prefix_problems(["a/b/c", "a/b", "a/"]) == [
            "V0: the file 'a/b' is also a directory of 'a/b/c'"
        ]
        assert verifier.v0_prefix_problems(["a/", "a/b/", "a/b/c"]) == []
        assert verifier.v0_prefix_problems([]) == []
