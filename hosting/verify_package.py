"""Check the deployment archive against R72's rules V0-V7, independently of the build.

Usage::

    python hosting/verify_package.py dist/draftsmith-lambda.zip

Exit status 0 when every rule holds; otherwise 1, with one line per violation,
each beginning with the rule it breaks (``V0:`` … ``V7:``). Exit status 2 for
a usage error or an archive that cannot be opened.

This script shares no code with ``build_package.py``. A verifier that reused
the builder's file selection would agree with the builder's mistakes, so each
rule is computed here from R72's wording and the working tree alone:

* **V0** — every member name, directory entries included, is a canonical
  relative POSIX path; no two members share a path; no member is a symbolic
  link; no member carries an Info-ZIP Unicode Path extra field (``0x7075``)
  in its central-directory or its local-header record (S49); every local
  header names its member byte for byte as the central directory does, and
  no file's path is a directory of another member's path (S50). Judged
  without extracting or decompressing anything. Checked first; the other
  rules still run, and V7 extracts nothing V0 refused.
* **V1** — the root holds ``lambda_handler.py`` and ``draftsmith/``.
* **V2** — every working-tree file under ``draftsmith/``, other than the two
  omitted adapters and bytecode, is in the archive with identical bytes, and
  the archive's ``draftsmith/`` holds nothing else.
* **V3** — neither adapter module is present, nor a top-level ``anthropic``.
* **V4** — nothing from the repository's other trees, no VCS data, no
  environment file, PEM file, Terraform state or variables file — with one
  exemption by exact path, ``botocore/cacert.pem``, which passes only while
  its content is a certificate bundle and nothing else.
* **V5** — within the Lambda zip quotas.
* **V6** — every compiled extension is for CPython 3.12 (or the stable ABI)
  on x86_64 Linux.
* **V7** — the archive actually runs: in a subprocess whose import path is the
  extracted archive and the standard library only, the handler serves the
  hosted page, a font, and a 503 from a store that always fails, and the
  Bedrock adapter cannot be imported. This needs CPython 3.12 on x86_64 Linux
  — the function's own platform — so on any other interpreter V7 reports
  itself as failed rather than passing unchecked.

V0 to V6 are pure functions over the archive's member list and bytes; V7 is
the only rule that executes anything. Whatever the archive holds, the result
is named rule lines and never a traceback: a member that cannot be read is a
violation of the rule that needed to read it (S50).

Every rule judges a member by its **stored** name — the central directory's
name bytes, cut at a NUL as every ``zipfile`` cuts them — never by
``ZipInfo.filename``. From Python 3.12 ``zipfile`` replaces ``filename`` with
the name a Unicode Path extra field holds, and 3.11 ignores that field, so
``filename`` would make the verdict depend on the interpreter (S49).
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import stat
import struct
import subprocess
import sys
import tempfile
import warnings
import zipfile
import zlib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Final

REPO_ROOT: Final = Path(__file__).resolve().parent.parent

ENTRY_NAME: Final = "lambda_handler.py"
PACKAGE_NAME: Final = "draftsmith"

#: The two modules the archive must not contain (the provider lock's artifact layer).
OMITTED_MODULES: Final = ("draftsmith/adapters/bedrock.py", "draftsmith/adapters/anthropic.py")

#: Repository trees that must not appear at the archive root (V4).
FORBIDDEN_ROOT_DIRS: Final = frozenset(
    {"tests", "tests_browser", "tests_dynamodb", "docs", "infra"}
)

#: Lambda's zip quotas (A26): 50 MB uploaded, 250 MB unzipped.
MAX_ZIP_BYTES: Final = 50 * 1024 * 1024
MAX_UNZIPPED_BYTES: Final = 250 * 1024 * 1024

#: The one PEM file V4 exempts, by exact archive path: the CA bundle botocore
#: uses for TLS when certifi is absent, as it is from the closure (R72).
EXEMPT_CA_BUNDLE: Final = "botocore/cacert.pem"
CERTIFICATE_BEGIN: Final = "-----BEGIN CERTIFICATE-----"
CERTIFICATE_END: Final = "-----END CERTIFICATE-----"

#: The only extension-module tags the function's platform can load (V6).
ALLOWED_EXTENSION_TAGS: Final = ("cpython-312-x86_64-linux-gnu", "abi3")

#: ELF identification for a 64-bit little-endian x86_64 object (V6).
ELF_MAGIC: Final = b"\x7fELF"
ELFCLASS64: Final = 2
ELFDATA2LSB: Final = 1
EM_X86_64: Final = 62

#: The R50 element, as the hosted page must carry it (V7). A literal, not an
#: import, so the verifier needs nothing from the package it is checking.
HOSTED_POSTURE_ELEMENT: Final = (
    '<p class="posture">Public demo &mdash; built-in sample model, no login. '
    "Do not enter confidential information; what you type is stored temporarily.</p>"
)
LOCALHOST_SENTENCE: Final = "Do not expose this port"

V7_TIMEOUT_SECONDS: Final = 120

#: The Info-ZIP Unicode Path extra field (S49). Python 3.12+ renames a member
#: after it and 3.11 does not, so its presence alone is a V0 violation.
UNICODE_PATH_EXTRA_ID: Final = 0x7075
#: General-purpose flag bit 11: the name is UTF-8 rather than code page 437.
UTF8_NAME_FLAG: Final = 0x800
#: A local file header's fixed part: signature, version, flags, method, time,
#: date, CRC, compressed and uncompressed size, name length, extra length.
LOCAL_HEADER: Final = struct.Struct("<4s5H3L2H")
LOCAL_HEADER_SIGNATURE: Final = b"PK\x03\x04"
#: What CPython 3.12+ refuses to open and 3.11 opens, reported the same way on
#: both so that the verdict does not depend on the interpreter (S49).
MALFORMED_UNICODE_PATH: Final = "a malformed Unicode Path extra field (0x7075)"

#: What ``zipfile`` raises on an archive it cannot read.
READ_ERRORS: Final = (
    zipfile.BadZipFile,
    zipfile.LargeZipFile,
    NotImplementedError,
    UnicodeDecodeError,
    ValueError,
    EOFError,
    OSError,
    struct.error,
)


@dataclass(frozen=True)
class Member:
    """One archive member: its name, and its bytes when the rule needs them."""

    name: str
    size: int


def violation(rule: str, message: str) -> str:
    """One report line."""
    return f"{rule}: {message}"


def member_name(info: zipfile.ZipInfo) -> str:
    """The name every rule judges after V0: the stored name, cut at its first NUL.

    That is what ``filename`` is on every interpreter unless a Unicode Path
    extra field was applied (3.12+), which V0 refuses (S49).
    """
    return info.orig_filename.split("\0", 1)[0]


def file_members(archive: zipfile.ZipFile) -> list[Member]:
    """Every non-directory member."""
    return [
        Member(name, info.file_size)
        for info in archive.infolist()
        if not (name := member_name(info)).endswith("/")
    ]


def is_bytecode(name: str) -> bool:
    path = PurePosixPath(name)
    return "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}


def expected_package_files(source_root: Path) -> dict[str, Path]:
    """``draftsmith/…`` name → working-tree file, for every file V2 requires."""
    package = source_root / PACKAGE_NAME
    expected: dict[str, Path] = {}
    for path in sorted(package.rglob("*")):
        if not path.is_file():
            continue
        name = PurePosixPath(PACKAGE_NAME, *path.relative_to(package).parts).as_posix()
        if is_bytecode(name) or name in OMITTED_MODULES:
            continue
        expected[name] = path
    return expected


def path_parts(name: str) -> tuple[str, ...]:
    """A member name's components, as the later rules read them (``()`` for ``""``)."""
    return PurePosixPath(name).parts


# --- V0 to V6: pure checks -------------------------------------------------------


def v0_name_reason(name: str) -> str | None:
    """Why one member name is not a canonical relative POSIX path, or ``None``. Pure.

    A name ending in one ``/`` is a directory entry; nothing else may end in
    ``/``, and no component may be empty, ``.`` or ``..``.
    """
    if not name:
        return "empty name"
    if name.startswith("/"):
        return "absolute path"
    if "\\" in name:
        return "backslash in name"
    if "\0" in name:
        return "NUL in name"
    if ":" in name:
        return "colon in name"
    body = name[:-1] if name.endswith("/") else name
    components = body.split("/")
    if any(component == "" for component in components):
        return "empty path component"
    if any(component in {".", ".."} for component in components):
        return "'.' or '..' path component"
    return None


def v0_entry_reason(name: str, external_attr: int, file_size: int) -> str | None:
    """Why one member breaks V0 by itself, or ``None``. Pure.

    Besides its name: a symbolic link fails, and so does a name ending ``/``
    that the entry's Unix mode or size says is a file, or a name without
    ``/`` whose mode says it is a directory.
    """
    reason = v0_name_reason(name)
    if reason is not None:
        return reason
    mode = external_attr >> 16
    if stat.S_ISLNK(mode):
        return "symbolic link"
    if name.endswith("/") and (stat.S_ISREG(mode) or file_size > 0):
        return "a file named like a directory entry"
    if not name.endswith("/") and stat.S_ISDIR(mode):
        return "a directory entry without a trailing '/'"
    return None


def extra_field_records(extra: bytes) -> tuple[list[tuple[int, bytes]], bool]:
    """A raw extra-field block walked as ``(header id, data)`` records. Pure.

    The flag is true when a record's declared length runs past the block's
    end; such a record is still listed, with the data that is there. Fewer
    than four trailing bytes cannot hold a record and are ignored, as
    ``zipfile`` ignores them.
    """
    records = []
    offset = 0
    while len(extra) - offset >= 4:
        header_id, length = struct.unpack_from("<HH", extra, offset)
        start = offset + 4
        records.append((header_id, extra[start : start + length]))
        offset = start + length
        if offset > len(extra):
            return records, True
    return records, False


def central_name_bytes(info: zipfile.ZipInfo) -> bytes:
    """The member's name exactly as its central-directory record stores it.

    ``zipfile`` decodes it as UTF-8 when flag bit 11 is set and as code page
    437 otherwise; both decodings are reversible, so encoding the stored name
    the same way gives back the bytes.
    """
    encoding = "utf-8" if info.flag_bits & UTF8_NAME_FLAG else "cp437"
    return info.orig_filename.encode(encoding)


def zipfile_refuses_unicode_path(data: bytes, name: bytes) -> bool:
    """Whether CPython 3.12+ refuses to open an archive over this ``0x7075`` field. Pure.

    It refuses a field too short for its version and CRC, and one whose
    version is 1 and whose CRC matches the stored name but whose name is not
    UTF-8; 3.11 reads past both. The verifier treats both interpreters alike.
    """
    if len(data) < 5:
        return True
    version, crc = struct.unpack_from("<BL", data)
    if version != 1 or crc != zlib.crc32(name):
        return False
    try:
        data[5:].decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


@dataclass(frozen=True)
class LocalHeader:
    """The parts of a member's raw local file header that V0 judges."""

    flag_bits: int
    name: bytes
    extra: bytes


def read_local_header(raw: BinaryIO, offset: int) -> LocalHeader | str:
    """The local file header at ``offset``, read byte for byte, or why it cannot be.

    Reads only the header: nothing is decompressed or extracted.
    """
    if offset < 0:
        return "its local header offset is outside the archive"
    raw.seek(offset)
    fixed = raw.read(LOCAL_HEADER.size)
    if len(fixed) != LOCAL_HEADER.size:
        return "its local header is truncated"
    signature, _, flag_bits, *_, name_length, extra_length = LOCAL_HEADER.unpack(fixed)
    if signature != LOCAL_HEADER_SIGNATURE:
        return "no local header at its offset"
    name = raw.read(name_length)
    extra = raw.read(extra_length)
    if len(name) != name_length or len(extra) != extra_length:
        return "its local header is truncated"
    return LocalHeader(flag_bits, name, extra)


def v0_record_reasons(info: zipfile.ZipInfo, local: LocalHeader | str) -> list[str]:
    """Why one member's raw records break V0. Pure.

    A Unicode Path extra field (``0x7075``) in either record is one reason,
    whatever name the field holds and whether or not a ``zipfile`` would
    apply it (S49). The local header's name must be the central directory's
    byte for byte, under the same encoding flag: an extractor that reads
    local headers would otherwise write another file (S50).
    """
    central, _ = extra_field_records(info.extra)
    unicode_path = any(header_id == UNICODE_PATH_EXTRA_ID for header_id, _ in central)
    reasons = []
    if isinstance(local, str):
        reasons.append(local)
    else:
        records, overrun = extra_field_records(local.extra)
        unicode_path = unicode_path or any(
            header_id == UNICODE_PATH_EXTRA_ID for header_id, _ in records
        )
        if overrun:
            reasons.append("a malformed extra field in its local header")
        if local.name != central_name_bytes(info):
            reasons.append(
                f"its local header names it {local.name!r}, not as the central directory does"
            )
        elif (local.flag_bits ^ info.flag_bits) & UTF8_NAME_FLAG:
            reasons.append(
                "its local header encodes its name differently from the central directory"
            )
    if unicode_path:
        reasons.insert(0, "Unicode Path extra field (0x7075)")
    return reasons


def check_v0_records(infos: Iterable[zipfile.ZipInfo], raw: BinaryIO) -> list[str]:
    """V0 over each member's raw central-directory and local-header records."""
    return [
        violation("V0", f"{reason}: {info.orig_filename!r}")
        for info in infos
        for reason in v0_record_reasons(info, read_local_header(raw, info.header_offset))
    ]


class UnreadableMember(Exception):
    """A member whose bytes ``zipfile`` cannot produce (corrupt, encrypted, unsupported)."""


class UnreadableArchive(Exception):
    """The archive's central directory cannot be read the same way on every interpreter."""


def unreadable_reason(error: BaseException) -> str:
    if "0x7075" in str(error):
        return MALFORMED_UNICODE_PATH
    return f"{type(error).__name__}: {error}"


def open_archive(zip_path: Path) -> zipfile.ZipFile:
    """``zip_path`` opened for reading, or :class:`UnreadableArchive` saying why not.

    An archive that CPython 3.12+ refuses for a malformed Unicode Path extra
    field is refused here on 3.11 as well, with the same reason (S49).
    """
    try:
        with warnings.catch_warnings():
            # 3.12+ warns on an empty Unicode Path name; V0 reports the field.
            warnings.simplefilter("ignore")
            archive = zipfile.ZipFile(zip_path)
    except READ_ERRORS as error:
        raise UnreadableArchive(unreadable_reason(error)) from error
    for info in archive.infolist():
        records, _ = extra_field_records(info.extra)
        if any(
            header_id == UNICODE_PATH_EXTRA_ID
            and zipfile_refuses_unicode_path(data, central_name_bytes(info))
            for header_id, data in records
        ):
            archive.close()
            raise UnreadableArchive(MALFORMED_UNICODE_PATH)
    return archive


def check_v0(infos: Iterable[zipfile.ZipInfo]) -> list[str]:
    """Every member, directory entries included, is well formed, and no path repeats.

    Names are judged as stored (``orig_filename``): ``zipfile`` cuts a name at
    its first NUL when it reads the archive, so ``filename`` alone would hide
    one. Repeats are counted on the name cut at that NUL (:func:`member_name`),
    the name extraction would use once V0 holds.
    """
    problems = []
    seen: dict[str, int] = {}
    for info in infos:
        stored = info.orig_filename
        reason = v0_entry_reason(stored, info.external_attr, info.file_size)
        if reason is not None:
            problems.append(violation("V0", f"{reason}: {stored!r}"))
        name = member_name(info)
        key = name[:-1] if name.endswith("/") else name
        seen[key] = seen.get(key, 0) + 1
    problems += [
        violation("V0", f"{count} members share the path {key!r}")
        for key, count in sorted(seen.items())
        if count > 1
    ]
    return problems + v0_prefix_problems([member_name(info) for info in infos])


def v0_prefix_problems(names: Iterable[str]) -> list[str]:
    """Files whose path is a proper prefix directory of another member's path. Pure.

    A file ``pkg/x`` beside ``pkg/x/y.py`` is refused (S50): extracting both
    needs ``pkg/x`` to be a file and a directory at once, and what an
    extractor does then depends on the order. A directory entry ``pkg/x/``
    beside its contents is how a directory is meant to be stored. A file and
    a directory entry of the same path are a repeat, reported above.
    """
    names = sorted(names)
    files = {name for name in names if not name.endswith("/")}
    under: dict[str, str] = {}
    for name in names:
        components = (name[:-1] if name.endswith("/") else name).split("/")
        for end in range(1, len(components)):
            prefix = "/".join(components[:end])
            if prefix in files:
                under.setdefault(prefix, name)
    return [
        violation("V0", f"the file {prefix!r} is also a directory of {name!r}")
        for prefix, name in sorted(under.items())
    ]


def check_v1(names: Iterable[str]) -> list[str]:
    """The entry module and the package are at the root."""
    present = set(names)
    problems = []
    if ENTRY_NAME not in present:
        problems.append(violation("V1", f"{ENTRY_NAME} is not at the archive root"))
    if f"{PACKAGE_NAME}/__init__.py" not in present:
        problems.append(violation("V1", f"{PACKAGE_NAME}/ is not at the archive root"))
    return problems


def check_v2(read: Callable[[str], bytes], names: Iterable[str], source_root: Path) -> list[str]:
    """The archive's ``draftsmith/`` is exactly the working tree's, byte for byte."""
    expected = expected_package_files(source_root)
    present = {name for name in names if path_parts(name)[:1] == (PACKAGE_NAME,)}
    problems = [
        violation("V2", f"missing {name}") for name in sorted(expected.keys() - present)
    ]
    for name in sorted(expected.keys() & present):
        try:
            same = read(name) == expected[name].read_bytes()
        except UnreadableMember as error:
            problems.append(violation("V2", f"cannot read {name}: {error}"))
            continue
        if not same:
            problems.append(violation("V2", f"differs from the working tree: {name}"))
    problems += [
        violation("V2", f"not in the working tree: {name}")
        for name in sorted(present - expected.keys())
    ]
    return problems


def check_v3(names: Iterable[str]) -> list[str]:
    """No provider adapter in any form, and no Anthropic SDK (BUG-13).

    An adapter is present when a member — file or directory entry — lies
    under ``draftsmith/adapters/`` and its third path component, up to its
    first ``.``, is ``bedrock`` or ``anthropic``: ``bedrock.py``, compiled
    ``bedrock.cpython-312-….so``, a ``bedrock/`` package and anything in it.
    Its bytecode in ``draftsmith/adapters/__pycache__/`` is the same module
    compiled, and is named too, as it was before that rule was written.
    """
    adapters = {"bedrock", "anthropic"}
    problems = []
    for name in sorted(names):
        parts = path_parts(name)
        in_adapters = parts[:2] == (PACKAGE_NAME, "adapters")
        if (in_adapters and len(parts) > 2 and parts[2].split(".", 1)[0] in adapters) or (
            in_adapters
            and parts[2:3] == ("__pycache__",)
            and len(parts) > 3
            and parts[3].split(".", 1)[0] in adapters
        ):
            problems.append(violation("V3", f"omitted adapter present: {name}"))
        top = parts[0] if parts else ""
        if top in {"anthropic", "anthropic.py"} or (
            top.startswith("anthropic-") and top.endswith(".dist-info")
        ):
            problems.append(violation("V3", f"top-level anthropic present: {name}"))
    return problems


def v4_reason(name: str) -> str | None:
    """Why one member name breaks V4, or ``None``.

    Repository trees are matched at the archive root, where the repository's
    own would land; the dependencies' packages ``boto3.docs`` and
    ``botocore.docs`` are code and are not matched. Every other pattern is
    matched against every member, wherever it is. Every comparison ignores
    case (S46), so ``KEY.PEM``, ``.ENV`` and ``Tests/`` fail like their
    lower-case spellings.
    """
    parts = tuple(part.casefold() for part in path_parts(name))
    if parts[:1] and parts[0] in FORBIDDEN_ROOT_DIRS:
        return f"repository tree {parts[0]}/"
    for part in parts:
        if part.startswith(".git"):
            return "version-control data"
        if part.startswith(".env"):
            return "environment file"
    base = parts[-1] if parts else ""
    if base.endswith(".pem"):
        return "PEM file"
    if ".tfstate" in base:
        return "Terraform state"
    if base.endswith(".tfvars"):
        return "Terraform variables file"
    return None


def ca_bundle_problem(data: bytes) -> str | None:
    """Why the exempted CA bundle is not a certificate bundle and nothing else, or ``None``. Pure.

    It must be ASCII; hold at least one complete ``CERTIFICATE`` block; have
    no ``-----BEGIN `` or ``-----END `` line of any other kind (a line that
    merely contains either marker counts); never contain ``PRIVATE KEY``;
    and have nothing outside a block but empty lines and ``#`` comments.
    """
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        return "not ASCII text"
    if "PRIVATE KEY" in text:
        return "contains PRIVATE KEY"
    inside = False
    blocks = 0
    for number, line in enumerate(text.splitlines(), 1):
        if "-----BEGIN " in line or "-----END " in line:
            if line == CERTIFICATE_BEGIN and not inside:
                inside = True
            elif line == CERTIFICATE_END and inside:
                inside = False
                blocks += 1
            else:
                return f"line {number} is not a matching CERTIFICATE marker"
        elif not inside and line and not line.startswith("#"):
            return f"line {number} is text outside a certificate block"
    if inside:
        return "a certificate block is not closed"
    if blocks == 0:
        return "no certificate block"
    return None


def check_v4(read: Callable[[str], bytes], names: Iterable[str]) -> list[str]:
    """Nothing that belongs to the repository's other trees, and nothing secret-shaped.

    The exempted CA bundle is judged on its content instead of its name. The
    exemption alone is case-sensitive: exactly ``botocore/cacert.pem``, so a
    file of that name in any other case or at any other path is an ordinary
    PEM file.
    """
    problems = []
    for name in sorted(names):
        if name == EXEMPT_CA_BUNDLE:
            try:
                reason = ca_bundle_problem(read(name))
            except UnreadableMember as error:
                reason = f"cannot be read ({error})"
            if reason is not None:
                problems.append(violation("V4", f"exempted CA bundle {reason}: {name}"))
            continue
        reason = v4_reason(name)
        if reason is not None:
            problems.append(violation("V4", f"{reason}: {name}"))
    return problems


def check_v5(
    zip_bytes: int,
    members: Iterable[Member],
    *,
    max_zip_bytes: int = MAX_ZIP_BYTES,
    max_unzipped_bytes: int = MAX_UNZIPPED_BYTES,
) -> list[str]:
    """Within Lambda's zip quotas."""
    problems = []
    if zip_bytes > max_zip_bytes:
        problems.append(
            violation("V5", f"archive is {zip_bytes} bytes; the limit is {max_zip_bytes}")
        )
    unzipped = sum(member.size for member in members)
    if unzipped > max_unzipped_bytes:
        problems.append(
            violation("V5", f"contents are {unzipped} bytes; the limit is {max_unzipped_bytes}")
        )
    return problems


def is_shared_object(name: str) -> bool:
    """Whether a member is a shared object by name: ``x.so`` or a versioned ``x.so.1``."""
    base = PurePosixPath(name).name
    return base.endswith(".so") or ".so." in base


def is_bundled_library(name: str) -> bool:
    """A non-module shared library: in an auditwheel ``*.libs`` directory, or ``lib*``."""
    path = PurePosixPath(name)
    return any(part.endswith(".libs") for part in path.parts[:-1]) or path.name.startswith("lib")


def elf_is_x86_64_linux(header: bytes) -> bool:
    """Whether the first 20 bytes of a file are a 64-bit little-endian x86_64 ELF header."""
    return (
        len(header) >= 20
        and header[:4] == ELF_MAGIC
        and header[4] == ELFCLASS64
        and header[5] == ELFDATA2LSB
        and int.from_bytes(header[18:20], "little") == EM_X86_64
    )


def extension_tag(name: str) -> str | None:
    """The Python extension tag of a ``*.<tag>.so`` base name, or ``None``. Pure.

    A tag is the component before the final ``.so`` when it begins
    ``cpython-`` or ``pypy``, or is ``abi3``. Whatever the directory and
    whatever the name begins with — ``libfast.cpython-311-….so`` is an
    extension module too (BUG-14).
    """
    pieces = PurePosixPath(name).name.split(".")
    if len(pieces) < 3 or pieces[-1] != "so":
        return None
    tag = pieces[-2]
    if tag.startswith(("cpython-", "pypy")) or tag == "abi3":
        return tag
    return None


def v6_reason(name: str, header: bytes) -> str | None:
    """Why one member breaks V6, or ``None``. ``header`` is the file's first bytes.

    ``.pyd``, ``.dylib`` and ``.dll`` fail wherever they are. Every shared
    object (``*.so``, ``*.so.<n>``) must be an x86_64 Linux ELF object. A
    tagged extension module must carry ``cpython-312-x86_64-linux-gnu`` or
    ``abi3``. An untagged shared object passes only as a bundled library —
    in a ``*.libs/`` directory or named ``lib*``; any other untagged ``*.so``
    is an extension module without a platform tag.
    """
    base = PurePosixPath(name).name
    if base.endswith((".pyd", ".dylib", ".dll")):
        return "compiled for another operating system"
    if not is_shared_object(name):
        return None
    if not elf_is_x86_64_linux(header):
        return "not an x86_64 Linux ELF object"
    tag = extension_tag(name)
    if tag is not None:
        return None if tag in ALLOWED_EXTENSION_TAGS else f"extension module tagged {tag}"
    if is_bundled_library(name):
        return None
    return "extension module without a platform tag"


def check_v6(read_header: Callable[[str], bytes], names: Iterable[str]) -> list[str]:
    """Every compiled extension loads on CPython 3.12, x86_64 Linux."""
    problems = []
    for name in sorted(names):
        base = PurePosixPath(name).name
        needs_header = is_shared_object(name) or base.endswith((".pyd", ".dylib", ".dll"))
        try:
            reason = v6_reason(name, read_header(name) if needs_header else b"")
        except UnreadableMember as error:
            reason = f"cannot read its header ({error})"
        if reason is not None:
            problems.append(violation("V6", f"{reason}: {name}"))
    return problems


def static_violations(
    zip_path: Path,
    source_root: Path = REPO_ROOT,
    *,
    max_zip_bytes: int = MAX_ZIP_BYTES,
    max_unzipped_bytes: int = MAX_UNZIPPED_BYTES,
) -> list[str]:
    """V0 to V6: everything that can be decided without running the archive."""
    try:
        opened = open_archive(zip_path)
    except UnreadableArchive as error:
        return [violation("V0", f"the central directory cannot be read: {error}")]
    with opened as archive, zip_path.open("rb") as raw:
        infos = archive.infolist()
        members = file_members(archive)
        names = [member.name for member in members]
        # V3 and V4 judge directory entries too: an adapter package or a
        # forbidden tree can be present as nothing but a directory entry.
        every_name = [member_name(info) for info in infos]
        # By stored name, the last of a repeated name winning as in zipfile.
        by_name = {member_name(info): info for info in infos}

        def read(name: str) -> bytes:
            info = by_name[name]
            try:
                return archive.read(info)
            except Exception as error:  # whatever zipfile raises, the member is refused
                raise UnreadableMember(f"{type(error).__name__}: {error}") from error

        def read_header(name: str) -> bytes:
            info = by_name[name]
            try:
                with archive.open(info) as handle:
                    return handle.read(20)
            except Exception as error:  # whatever zipfile raises, the member is refused
                raise UnreadableMember(f"{type(error).__name__}: {error}") from error

        return [
            *check_v0(infos),
            *check_v0_records(infos, raw),
            *check_v1(names),
            *check_v2(read, names, source_root),
            *check_v3(every_name),
            *check_v4(read, every_name),
            *check_v5(
                zip_path.stat().st_size,
                members,
                max_zip_bytes=max_zip_bytes,
                max_unzipped_bytes=max_unzipped_bytes,
            ),
            *check_v6(read_header, names),
        ]


# --- V7: the archive runs --------------------------------------------------------

#: Run as ``python -I -S -c V7_PROGRAM <extracted root> <font path> …``: isolated
#: mode and no ``site``, so the import path is the extracted archive (inserted
#: first) and the standard library — no site-packages, no current directory, no
#: PYTHONPATH. Prints one JSON object; judges nothing.
V7_PROGRAM: Final = r'''
import base64, hashlib, json, sys
root, fonts = sys.argv[1], sys.argv[2:]
sys.path.insert(0, root)
report = {"sys_path": list(sys.path)}

class AlwaysFails:
    def get_item(self, **request):
        raise RuntimeError("verify_package: the store is down on purpose")
    update_item = get_item
    delete_item = get_item

def event(method, path):
    return {
        "version": "2.0", "routeKey": "$default", "rawPath": path, "rawQueryString": "",
        "headers": {"host": "verify.lambda-url.us-east-1.on.aws", "x-forwarded-proto": "https",
                    "x-forwarded-port": "443", "content-length": "0"},
        "requestContext": {"http": {"method": method, "path": path, "protocol": "HTTP/1.1",
                                    "sourceIp": "192.0.2.1", "userAgent": "verify_package"},
                           "requestId": "verify", "routeKey": "$default", "stage": "$default"},
        "isBase64Encoded": False,
    }

def call(handle, method, path):
    response = handle(event(method, path), None)
    raw = response.get("body", "")
    body = base64.b64decode(raw) if response.get("isBase64Encoded") else raw.encode("utf-8")
    return {"status": response.get("statusCode"), "sha256": hashlib.sha256(body).hexdigest(),
            "text": body.decode("utf-8", "replace")}

import lambda_handler
import draftsmith, pydantic_core, mangum
modules = (lambda_handler, draftsmith, pydantic_core, mangum)
report["loaded_from"] = {module.__name__: module.__file__ for module in modules}
settings = {"DRAFTSMITH_SESSIONS_TABLE": "verify-sessions"}
handle = lambda_handler.create_handler(settings, AlwaysFails())
report["page"] = call(handle, "GET", "/")
report["fonts"] = {font: call(handle, "GET", "/static/fonts/" + font) for font in fonts}
report["create"] = call(handle, "POST", "/api/sessions")
try:
    import draftsmith.adapters.bedrock
    report["bedrock"] = "imported"
except ModuleNotFoundError:
    report["bedrock"] = "ModuleNotFoundError"
except Exception as exc:
    report["bedrock"] = type(exc).__name__
print(json.dumps(report))
'''


def v7_platform_problem() -> str | None:
    """Why this interpreter cannot run V7, or ``None``."""
    implementation = platform.python_implementation()
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    machine = platform.machine().lower()
    if (implementation, version, sys.platform, machine) != ("CPython", "3.12", "linux", "x86_64"):
        return (
            "needs CPython 3.12 on x86_64 Linux to execute the archive; this is "
            f"{implementation} {version} on {sys.platform}/{machine}"
        )
    return None


def font_digests(source_root: Path) -> dict[str, str]:
    """Working-tree ``.woff2`` name → SHA-256."""
    fonts = source_root / PACKAGE_NAME / "web" / "static" / "fonts"
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(fonts.glob("*.woff2"))
    }


#: What the subprocess's report must contain. Missing evidence is a failure,
#: not a pass: a check that passes on silence is no check (R72, 2026-12-20).
V7_REPORT_KEYS: Final = ("sys_path", "loaded_from", "page", "fonts", "create", "bedrock")


def judge_v7(report: Mapping[str, Any], root: str, expected_fonts: Mapping[str, str]) -> list[str]:
    """V7's verdict on the subprocess's report. Pure."""
    problems = [
        violation("V7", f"the report lacks {key!r}")
        for key in V7_REPORT_KEYS
        if key not in report
    ]
    for entry in report.get("sys_path", []):
        if "site-packages" in entry or "dist-packages" in entry:
            problems.append(violation("V7", f"import path is not the archive alone: {entry}"))
    for module, location in sorted(report.get("loaded_from", {}).items()):
        if not str(location).startswith(root):
            problems.append(violation("V7", f"{module} was imported from outside the archive"))
    page = report.get("page", {})
    if page.get("status") != 200:
        problems.append(violation("V7", f"GET / answered {page.get('status')}, not 200"))
    if HOSTED_POSTURE_ELEMENT not in page.get("text", ""):
        problems.append(violation("V7", "GET / does not carry the R50 banner"))
    if LOCALHOST_SENTENCE in page.get("text", ""):
        problems.append(violation("V7", "GET / carries the localhost sentence"))
    if not expected_fonts:
        problems.append(violation("V7", "the working tree has no .woff2 font to request"))
    fonts = report.get("fonts", {})
    for name, digest in sorted(expected_fonts.items()):
        served = fonts.get(name, {})
        if served.get("status") != 200 or served.get("sha256") != digest:
            problems.append(
                violation("V7", f"font {name} was not served with the working tree's bytes")
            )
    create = report.get("create", {})
    try:
        error = json.loads(create.get("text", "")).get("error", {})
    except (ValueError, AttributeError):
        error = {}
    if create.get("status") != 503 or error.get("code") != "store_unavailable":
        problems.append(
            violation(
                "V7",
                "POST /api/sessions over a failing store answered "
                f"{create.get('status')} {error.get('code')!r}, not 503 'store_unavailable'",
            )
        )
    if report.get("bedrock") != "ModuleNotFoundError":
        problems.append(
            violation(
                "V7",
                f"import draftsmith.adapters.bedrock gave {report.get('bedrock')!r}, "
                "not ModuleNotFoundError",
            )
        )
    return problems


def safe_to_extract(names: Iterable[str]) -> list[str]:
    """Members whose names would escape an extraction directory."""
    return [
        name
        for name in names
        if name.startswith(("/", "\\")) or ".." in PurePosixPath(name).parts or ":" in name
    ]


def v0_violations(zip_path: Path) -> list[str]:
    """V0 alone, read from the archive's raw records; nothing is extracted."""
    try:
        opened = open_archive(zip_path)
    except UnreadableArchive as error:
        return [violation("V0", f"the central directory cannot be read: {error}")]
    with opened as archive, zip_path.open("rb") as raw:
        infos = archive.infolist()
        return [*check_v0(infos), *check_v0_records(infos, raw)]


def check_v7(zip_path: Path, source_root: Path = REPO_ROOT) -> list[str]:
    """Extract the archive and run its handler in an isolated interpreter."""
    problem = v7_platform_problem()
    if problem is not None:
        return [violation("V7", problem)]
    expected_fonts = font_digests(source_root)
    with tempfile.TemporaryDirectory(prefix="draftsmith-verify-") as scratch:
        root = str(Path(scratch).resolve() / "archive")
        if v0_violations(zip_path):
            return [violation("V7", "refusing to extract an archive that breaks V0")]
        with zipfile.ZipFile(zip_path) as archive:
            unsafe = safe_to_extract(archive.namelist())
            if unsafe:
                return [violation("V7", f"refusing to extract unsafe member names: {unsafe[:5]}")]
            try:
                archive.extractall(root)
            except Exception as error:  # a member V0 cannot see into, e.g. a bad CRC
                return [violation("V7", f"the archive cannot be extracted: {error}")]
        completed = subprocess.run(
            [sys.executable, "-I", "-S", "-c", V7_PROGRAM, root, *expected_fonts],
            capture_output=True,
            text=True,
            timeout=V7_TIMEOUT_SECONDS,
            env={"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"},
            check=False,
        )
        if completed.returncode != 0:
            last = (completed.stderr.strip().splitlines() or ["no output"])[-1]
            return [violation("V7", f"the archive's handler did not run: {last}")]
        try:
            report = json.loads(completed.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return [violation("V7", "the archive's handler produced no report")]
        return judge_v7(report, root, expected_fonts)


# --- CLI -------------------------------------------------------------------------


def verify(zip_path: Path, source_root: Path = REPO_ROOT) -> list[str]:
    """Every rule, V0 to V7; an empty list means the archive is fit to deploy."""
    return [*static_violations(zip_path, source_root), *check_v7(zip_path, source_root)]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: verify_package.py <archive.zip>", file=sys.stderr)
        return 2
    zip_path = Path(args[0])
    if not zipfile.is_zipfile(zip_path):
        print(f"verify_package: not a readable zip archive: {zip_path}", file=sys.stderr)
        return 2
    problems = verify(zip_path)
    for line in problems:
        print(line)
    if problems:
        rules = sorted({line.split(":", 1)[0] for line in problems})
        print(f"verify_package: FAILED {', '.join(rules)} ({len(problems)} violations)")
        return 1
    print("verify_package: V0-V7 hold")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
