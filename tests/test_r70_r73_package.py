"""R70-R72 (AC27): the lock, the builder's pure parts, and the verifier on synthetic archives.

The real archive needs PyPI and V7 needs CPython 3.12 on x86_64 Linux; both
run in CI's ``package`` job (guarded in ``test_infra_package_ci_wiring.py``).
Here every rule is driven offline: small archives are written to a temp
directory, each compliant except for the one thing a test changes, and every
failing case is checked to fail *for its rule* — the line names it — while
the compliant control passes. V7's subprocess is run against a stub archive
whose modules stand in for the real ones, so its isolation and its judgement
are exercised without the real dependencies.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import importlib
import io
import itertools
import re
import stat
import subprocess
import sys
import tomllib
import warnings
import zipfile
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
HOSTING_DIR = REPO_ROOT / "hosting"
LOCK = HOSTING_DIR / "requirements.lock"


@pytest.fixture()
def verifier(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    """``hosting/verify_package.py`` under its own name (``hosting/`` is not a package)."""
    monkeypatch.syspath_prepend(str(HOSTING_DIR))
    module = importlib.import_module("verify_package")
    assert Path(str(module.__file__)).resolve() == (HOSTING_DIR / "verify_package.py").resolve()
    yield module


@pytest.fixture()
def builder(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    monkeypatch.syspath_prepend(str(HOSTING_DIR))
    module = importlib.import_module("build_package")
    assert Path(str(module.__file__)).resolve() == (HOSTING_DIR / "build_package.py").resolve()
    yield module


# --- Synthetic material ---------------------------------------------------------------------------

#: An x86_64, 64-bit little-endian ELF header (first 20 bytes) and padding.
ELF_X86_64 = b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 8 + b"\x03\x00" + b"\x3e\x00" + b"\x00" * 44
ELF_AARCH64 = ELF_X86_64[:18] + (183).to_bytes(2, "little") + ELF_X86_64[20:]
ELF_32BIT = ELF_X86_64[:4] + b"\x01" + ELF_X86_64[5:]
ELF_BIG_ENDIAN = ELF_X86_64[:5] + b"\x02" + ELF_X86_64[6:]
MACH_O = b"\xcf\xfa\xed\xfe" + b"\x00" * 60

CERTIFICATE = (
    "-----BEGIN CERTIFICATE-----\n"
    "MIIBszCCAVmgAwIBAgIUQ2VydGlmaWNhdGVPbmx5MAoGCCqGSM49BAMCMBMxETAPBgNV\n"
    "BAMMCGRyYWZ0c21pdGgwHhcNMjYwMTAxMDAwMDAwWhcNMzYwMTAxMDAwMDAwWjATMREw\n"
    "-----END CERTIFICATE-----\n"
)
CA_BUNDLE = (
    '# Issuer: CN=Example Root CA\n# Label: "Example Root CA"\n' + CERTIFICATE + "\n"
    "# Issuer: CN=Second Root\n" + CERTIFICATE
)
PRIVATE_KEY = (
    "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\n-----END PRIVATE KEY-----\n"
)

SOURCE_FILES = {
    "draftsmith/__init__.py": b'"""draftsmith."""\n',
    "draftsmith/adapters/__init__.py": b"",
    "draftsmith/adapters/sample.py": b"SAMPLE = True\n",
    "draftsmith/adapters/bedrock.py": b"import boto3\n",
    "draftsmith/adapters/anthropic.py": b"import anthropic\n",
    "draftsmith/web/static/index.html": b"<!doctype html><title>draftsmith</title>\n",
    "draftsmith/web/static/fonts/inter.woff2": b"wOF2" + bytes(range(64)),
    "draftsmith/web/static/fonts/OFL-Inter.txt": b"SIL Open Font License\n",
    "draftsmith/__pycache__/__init__.cpython-312.pyc": b"\x00bytecode",
}


@pytest.fixture()
def source(tmp_path: Path) -> Path:
    """A small working tree: the package, both adapters, and a bytecode cache."""
    root = tmp_path / "source"
    for name, data in SOURCE_FILES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


def compliant_members(source: Path) -> dict[str, bytes]:
    """What a correct build of ``source`` plus a representative closure would hold."""
    members = {"lambda_handler.py": b"def handler(event, context):\n    return {}\n"}
    for path in sorted((source / "draftsmith").rglob("*")):
        name = path.relative_to(source).as_posix()
        if (
            path.is_file()
            and "__pycache__" not in name
            and not name.endswith(("adapters/bedrock.py", "adapters/anthropic.py"))
        ):
            members[name] = path.read_bytes()
    members.update(
        {
            "botocore/__init__.py": b"",
            "botocore/cacert.pem": CA_BUNDLE.encode("ascii"),
            "boto3/__init__.py": b"",
            "boto3/docs/__init__.py": b"",
            "boto3/docs/x.py": b"DOC = 1\n",
            "botocore/docs/bcdoc/style.py": b"",
            "pydantic_core/__init__.py": b"",
            "pydantic_core/_pydantic_core.cpython-312-x86_64-linux-gnu.so": ELF_X86_64,
            "cryptolike/_rust.abi3.so": ELF_X86_64,
            "cryptolike.libs/libssl-1a2b3c.so.3": ELF_X86_64,
            "mangum-0.22.0.dist-info/METADATA": b"Name: mangum\n",
        }
    )
    return members


def write_zip(path: Path, members: dict[str, bytes], *, directories: tuple[str, ...] = ()) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
        for name in directories:
            archive.writestr(zipfile.ZipInfo(name), b"")
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def violations(
    verifier: ModuleType, tmp_path: Path, source: Path, members: dict[str, bytes], **limits: Any
) -> list[str]:
    archive = write_zip(tmp_path / "archive.zip", members)
    return verifier.static_violations(archive, source, **limits)


def rules(lines: list[str]) -> set[str]:
    return {line.split(":", 1)[0] for line in lines}


# --- The control ----------------------------------------------------------------------------------


class TestCompliantArchive:
    def test_ac27_a_compliant_archive_passes_v1_to_v6(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        assert violations(verifier, tmp_path, source, compliant_members(source)) == []

    def test_ac27_the_working_tree_itself_packaged_passes_v1_to_v6(
        self, verifier: ModuleType, tmp_path: Path
    ) -> None:
        members = {"lambda_handler.py": (HOSTING_DIR / "lambda_handler.py").read_bytes()}
        for name, path in verifier.expected_package_files(REPO_ROOT).items():
            members[name] = path.read_bytes()
        archive = write_zip(tmp_path / "real.zip", members)
        assert verifier.static_violations(archive, REPO_ROOT) == []

    def test_r71_the_verifier_and_builder_omit_the_same_two_modules(
        self, verifier: ModuleType, builder: ModuleType
    ) -> None:
        assert (
            set(verifier.OMITTED_MODULES)
            == set(builder.OMITTED_MODULES)
            == {
                "draftsmith/adapters/bedrock.py",
                "draftsmith/adapters/anthropic.py",
            }
        )

    def test_r72_the_verifier_shares_no_code_with_the_builder(self) -> None:
        tree = ast.parse((HOSTING_DIR / "verify_package.py").read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
        assert imported, "the scan found the verifier's imports"
        assert "zipfile" in imported
        assert not imported & {"build_package", "draftsmith", "lambda_handler"}


# --- The AC27 failing cases, each named by its rule -----------------------------------------------


def drop(name: str) -> Any:
    def change(members: dict[str, bytes]) -> None:
        del members[name]

    return change


def put(name: str, data: bytes = b"x\n") -> Any:
    def change(members: dict[str, bytes]) -> None:
        members[name] = data

    return change


def alter(name: str) -> Any:
    def change(members: dict[str, bytes]) -> None:
        data = bytearray(members[name])
        data[-1] ^= 0x01
        members[name] = bytes(data)

    return change


FAILING = {
    # AC27's named cases
    "adapter-bedrock-present": (
        put("draftsmith/adapters/bedrock.py", b"import boto3\n"),
        {"V3", "V2"},
    ),
    "adapter-anthropic-present": (put("draftsmith/adapters/anthropic.py"), {"V3", "V2"}),
    "font-missing": (drop("draftsmith/web/static/fonts/inter.woff2"), {"V2"}),
    "font-altered-one-byte": (alter("draftsmith/web/static/fonts/inter.woff2"), {"V2"}),
    "licence-missing": (drop("draftsmith/web/static/fonts/OFL-Inter.txt"), {"V2"}),
    "extra-file-in-package": (put("draftsmith/web/static/extra.js"), {"V2"}),
    "env-member": (put(".env", b"SECRET=1\n"), {"V4"}),
    "tests-member": (put("tests/test_x.py"), {"V4"}),
    "wrong-platform-extension": (
        put("pydantic_core/_pydantic_core.cpython-312-x86_64-linux-gnu.so", ELF_AARCH64),
        {"V6"},
    ),
    # V1
    "no-entry-module": (drop("lambda_handler.py"), {"V1"}),
    "no-package-init": (drop("draftsmith/__init__.py"), {"V1", "V2"}),
    "entry-module-nested": (
        lambda m: m.update({"hosting/lambda_handler.py": m.pop("lambda_handler.py")}),
        {"V1"},
    ),
    # V2
    "bytecode-in-package": (put("draftsmith/__pycache__/__init__.cpython-312.pyc"), {"V2"}),
    "html-altered": (alter("draftsmith/web/static/index.html"), {"V2"}),
    # V3
    "compiled-adapter": (
        put("draftsmith/adapters/bedrock.cpython-312-x86_64-linux-gnu.so", ELF_X86_64),
        {"V3", "V2"},
    ),
    "adapter-bytecode": (
        put("draftsmith/adapters/__pycache__/bedrock.cpython-312.pyc"),
        {"V3", "V2"},
    ),
    "anthropic-sdk": (put("anthropic/__init__.py"), {"V3"}),
    "anthropic-module": (put("anthropic.py"), {"V3"}),
    "anthropic-dist-info": (put("anthropic-0.40.0.dist-info/METADATA"), {"V3"}),
    # V4: root trees
    "tests_browser-member": (put("tests_browser/conftest.py"), {"V4"}),
    "tests_dynamodb-member": (put("tests_dynamodb/conftest.py"), {"V4"}),
    "docs-member": (put("docs/x.md"), {"V4"}),
    "infra-member": (put("infra/demo/main.tf"), {"V4"}),
    # V4: at any depth
    "env-nested": (put("botocore/data/.env"), {"V4"}),
    "env-local": (put(".env.local"), {"V4"}),
    "envrc": (put("pkg/.envrc"), {"V4"}),
    "git-dir-root": (put(".git/config"), {"V4"}),
    "git-dir-nested": (put("mangum/.git/HEAD"), {"V4"}),
    "gitignore": (put("boto3/.gitignore"), {"V4"}),
    "pem-elsewhere": (put("certs/key.pem", CA_BUNDLE.encode()), {"V4"}),
    "cacert-other-path": (put("cacert.pem", CA_BUNDLE.encode()), {"V4"}),
    "cacert-other-package": (put("certifi/cacert.pem", CA_BUNDLE.encode()), {"V4"}),
    "tfstate": (put("x/terraform.tfstate"), {"V4"}),
    "tfstate-backup": (put("terraform.tfstate.backup"), {"V4"}),
    "tfvars": (put("prod.tfvars"), {"V4"}),
    # V4: the exemption judged on content
    "cacert-private-key": (put("botocore/cacert.pem", (CA_BUNDLE + PRIVATE_KEY).encode()), {"V4"}),
    "cacert-rsa-key": (
        put(
            "botocore/cacert.pem",
            (CA_BUNDLE + PRIVATE_KEY.replace("PRIVATE", "RSA PRIVATE")).encode(),
        ),
        {"V4"},
    ),
    "cacert-other-begin": (
        put(
            "botocore/cacert.pem",
            (
                CA_BUNDLE + "-----BEGIN EC PARAMETERS-----\nBggq\n-----END EC PARAMETERS-----\n"
            ).encode(),
        ),
        {"V4"},
    ),
    "cacert-text-outside": (
        put("botocore/cacert.pem", (CA_BUNDLE + "AWS_SECRET=abc\n").encode()),
        {"V4"},
    ),
    "cacert-key-words-in-comment": (
        put("botocore/cacert.pem", ("# PRIVATE KEY\n" + CA_BUNDLE).encode()),
        {"V4"},
    ),
    "cacert-empty": (put("botocore/cacert.pem", b""), {"V4"}),
    "cacert-comments-only": (put("botocore/cacert.pem", b"# nothing\n"), {"V4"}),
    "cacert-unclosed": (
        put("botocore/cacert.pem", CERTIFICATE.rsplit("-----END", 1)[0].encode()),
        {"V4"},
    ),
    "cacert-not-ascii": (
        put("botocore/cacert.pem", ("# Ä\n" + CERTIFICATE).encode("utf-8")),
        {"V4"},
    ),
    "cacert-nested-begin": (
        put("botocore/cacert.pem", ("-----BEGIN CERTIFICATE-----\n" + CERTIFICATE).encode()),
        {"V4"},
    ),
    "cacert-marker-with-suffix": (
        put(
            "botocore/cacert.pem",
            CERTIFICATE.replace("CERTIFICATE-----\n", "CERTIFICATE----- x\n", 1).encode(),
        ),
        {"V4"},
    ),
    # V6
    "extension-cp311": (put("fastlib/_speed.cpython-311-x86_64-linux-gnu.so", ELF_X86_64), {"V6"}),
    "extension-musl": (put("fastlib/_speed.cpython-312-x86_64-linux-musl.so", ELF_X86_64), {"V6"}),
    "extension-aarch64-tag": (
        put("fastlib/_speed.cpython-312-aarch64-linux-gnu.so", ELF_X86_64),
        {"V6"},
    ),
    "extension-untagged": (put("fastlib/_speed.so", ELF_X86_64), {"V6"}),
    "extension-32-bit": (put("fastlib/_speed.cpython-312-x86_64-linux-gnu.so", ELF_32BIT), {"V6"}),
    "extension-big-endian": (
        put("fastlib/_speed.cpython-312-x86_64-linux-gnu.so", ELF_BIG_ENDIAN),
        {"V6"},
    ),
    "extension-macho": (put("fastlib/_speed.cpython-312-darwin.so", MACH_O), {"V6"}),
    "extension-pyd": (put("fastlib/_speed.cp312-win_amd64.pyd", b"MZ"), {"V6"}),
    "dylib": (put("fastlib/libz.dylib", MACH_O), {"V6"}),
    "dll": (put("fastlib/z.dll", b"MZ"), {"V6"}),
    "bundled-library-wrong-machine": (
        put("cryptolike.libs/libssl-1a2b3c.so.3", ELF_AARCH64),
        {"V6"},
    ),
    "truncated-elf": (
        put("fastlib/_speed.cpython-312-x86_64-linux-gnu.so", ELF_X86_64[:10]),
        {"V6"},
    ),
}


class TestEachRuleFailsForItsReasonAC27:
    @pytest.mark.parametrize("case", list(FAILING))
    def test_ac27_the_violating_archive_fails_naming_its_rule(
        self, verifier: ModuleType, tmp_path: Path, source: Path, case: str
    ) -> None:
        change, expected = FAILING[case]
        members = compliant_members(source)
        change(members)
        found = violations(verifier, tmp_path, source, members)
        assert rules(found) == expected, found
        assert all(re.match(r"^V[1-7]: \S", line) for line in found)

    def test_ac27_each_missing_package_data_file_is_named(
        self, verifier: ModuleType, tmp_path: Path
    ) -> None:
        """'Fails if package data can be dropped unnoticed': each R72 data file is named."""
        data = [
            "draftsmith/web/static/index.html",
            "draftsmith/web/static/app.js",
            "draftsmith/web/static/styles.css",
            "draftsmith/web/static/fonts/inter-latin-wght-normal.woff2",
            "draftsmith/web/static/fonts/jetbrains-mono-latin-wght-normal.woff2",
            "draftsmith/web/static/fonts/OFL-Inter.txt",
            "draftsmith/web/static/fonts/OFL-JetBrainsMono.txt",
            "draftsmith/stages/prompts/interview.md",
            "draftsmith/stages/prompts/candidates.md",
            "draftsmith/stages/prompts/selection.md",
            "draftsmith/stages/prompts/design.md",
            "draftsmith/pricing/data/pricing_snapshot.json",
        ]
        expected = verifier.expected_package_files(REPO_ROOT)
        assert set(data) <= set(expected)
        members = {"lambda_handler.py": b""}
        members.update({name: path.read_bytes() for name, path in expected.items()})
        for name in data:
            kept = {k: v for k, v in members.items() if k != name}
            archive = write_zip(tmp_path / "dropped.zip", kept)
            assert verifier.static_violations(archive, REPO_ROOT) == [f"V2: missing {name}"]


PASSING = {
    "boto3-docs-code": put("boto3/docs/x.py"),
    "botocore-docs-code": put("botocore/docs/method.py"),
    "nested-tests-dir": put("anyio/tests/x.py"),
    "nested-infra-dir": put("somepkg/infra/x.py"),
    "abi3-extension": put("pkg/_x.abi3.so", ELF_X86_64),
    "bundled-library-in-libs": put("pkg.libs/libffi-abc123.so.8.1.0", ELF_X86_64),
    "bundled-library-lib-prefix": put("pkg/libgcc_s.so.1", ELF_X86_64),
    "cacert-crlf": put("botocore/cacert.pem", CA_BUNDLE.replace("\n", "\r\n").encode()),
    "cacert-single-block": put("botocore/cacert.pem", CERTIFICATE.encode()),
    "envelope-module": put("pkg/envelope.py"),
    "gitlike-name-in-file": put("pkg/digit.py"),
    "pem-in-name-only": put("pkg/pemfile.py"),
    "uppercase-pem": put("pkg/README.PEM.txt"),
    # V3 is about draftsmith's two adapters, not about any module of that name
    "another-packages-bedrock-adapter": put("llmkit/adapters/bedrock.py"),
    "another-packages-anthropic-adapter": put("llmkit/adapters/anthropic.py"),
    "a-module-named-like-the-sdk": put("llmkit/anthropic.py"),
    # V2's package is the members whose *first* component is draftsmith (2026-12-20)
    "a-draftsmith-directory-inside-another-package": put("vendored/draftsmith/x.py"),
}


class TestLegitimateClosureContentPasses:
    @pytest.mark.parametrize("case", list(PASSING))
    def test_ac27_legitimate_content_passes(
        self, verifier: ModuleType, tmp_path: Path, source: Path, case: str
    ) -> None:
        members = compliant_members(source)
        PASSING[case](members)
        assert violations(verifier, tmp_path, source, members) == []

    def test_r72_directory_entries_are_not_files(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        """Archives written by ``zip -r`` carry an entry per directory. They
        are not files of the package (V2) and hold no bytes to judge."""
        directories = ("draftsmith/", "draftsmith/web/", "draftsmith/web/static/", "boto3/docs/")
        archive = write_zip(
            tmp_path / "with-directories.zip", compliant_members(source), directories=directories
        )
        with zipfile.ZipFile(archive) as opened:
            assert sum(info.is_dir() for info in opened.infolist()) == len(directories)
        assert verifier.static_violations(archive, source) == []

    def test_ac27_a_root_docs_member_fails_where_boto3_docs_passes(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        members = compliant_members(source)
        assert "boto3/docs/x.py" in members
        assert violations(verifier, tmp_path, source, members) == []
        members["docs/x.md"] = b"# x\n"
        assert violations(verifier, tmp_path, source, members) == [
            "V4: repository tree docs/: docs/x.md"
        ]


# --- Suspected holes, reported as bugs ------------------------------------------------------------


class TestVerifierHoles:
    """BUG-13, BUG-14 and BUG-15, fixed in ``5bf9256``, ``d395ffd`` and
    ``68f6f4a``. Each was a strict expected failure until then; the bodies
    are unchanged but for BUG-15's, which now also requires V0 (S45)."""

    @pytest.mark.parametrize(
        "name",
        ["draftsmith/adapters/bedrock/__init__.py", "draftsmith/adapters/anthropic/client.py"],
    )
    def test_bug13_v3_names_an_adapter_package(self, verifier: ModuleType, name: str) -> None:
        assert verifier.check_v3([name]) != []

    def test_bug13_control_v3_names_the_adapter_module(self, verifier: ModuleType) -> None:
        assert verifier.check_v3(["draftsmith/adapters/bedrock.py"]) != []
        assert verifier.check_v3(["draftsmith/adapters/bedrockish.py"]) == []

    @pytest.mark.parametrize(
        "name",
        [
            "pkg/libfast.cpython-311-x86_64-linux-gnu.so",
            "pkg/libfast.cpython-313-x86_64-linux-gnu.so",
            "pkg/libfast.cpython-312-x86_64-linux-musl.so",
        ],
    )
    def test_bug14_v6_checks_the_tag_of_a_lib_named_extension(
        self, verifier: ModuleType, name: str
    ) -> None:
        assert verifier.v6_reason(name, ELF_X86_64) is not None

    def test_bug14_control_the_same_tag_fails_without_the_prefix(
        self, verifier: ModuleType
    ) -> None:
        assert (
            verifier.v6_reason("pkg/fast.cpython-311-x86_64-linux-gnu.so", ELF_X86_64) is not None
        )
        assert verifier.v6_reason("pkg/libfast.so.1", ELF_X86_64) is None
        assert verifier.v6_reason("pkg/libfast.cpython-312-x86_64-linux-gnu.so", ELF_X86_64) is None

    @pytest.mark.parametrize(
        "name",
        ["./draftsmith/extra.py", "./draftsmith/__init__.py", "./draftsmith/web/static/index.html"],
        ids=["extra-file", "replaces-a-module", "replaces-the-page"],
    )
    def test_bug15_v2_sees_a_package_file_spelled_with_a_leading_dot_slash(
        self, verifier: ModuleType, tmp_path: Path, source: Path, name: str
    ) -> None:
        members = compliant_members(source)
        members[name] = b"REPLACED = True\n"
        found = violations(verifier, tmp_path, source, members)
        assert {"V0", "V2"} <= rules(found), found
        assert f"V0: '.' or '..' path component: {name!r}" in found
        assert f"V2: not in the working tree: {name}" in found

    def test_bug15_control_the_plain_spelling_is_seen_and_the_dotted_one_lands_in_the_package(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        """The premise of BUG-15, each half shown: V2 does see the same extra
        file under its plain name; and the dotted member is not a harmless
        oddity — extracted, it *is* ``draftsmith/__init__.py``, with bytes V2
        never compared."""
        members = compliant_members(source)
        members["draftsmith/extra.py"] = b"REPLACED = True\n"
        assert violations(verifier, tmp_path, source, members) == [
            "V2: not in the working tree: draftsmith/extra.py"
        ]
        members = compliant_members(source)
        members["./draftsmith/__init__.py"] = b"REPLACED = True\n"
        archive = write_zip(tmp_path / "dotted.zip", members)
        assert verifier.safe_to_extract(members) == [], "the old name check alone let it by"
        with zipfile.ZipFile(archive) as opened:
            opened.extractall(tmp_path / "extracted")
        extracted = (tmp_path / "extracted" / "draftsmith" / "__init__.py").read_bytes()
        assert extracted == b"REPLACED = True\n"
        assert extracted != (source / "draftsmith" / "__init__.py").read_bytes()

    def test_r72_the_other_rules_do_read_a_dotted_spelling(self, verifier: ModuleType) -> None:
        """V1, V3, V4 and V6 go through path components, so the same spelling
        does not get past them; only V2's prefix test is literal."""
        assert verifier.check_v3(["./draftsmith/adapters/bedrock.py"]) != []
        assert verifier.check_v3(["./anthropic/__init__.py"]) != []
        assert verifier.v4_reason("./tests/x.py") is not None
        assert verifier.v4_reason("./pkg/.env") is not None
        assert verifier.v6_reason("./pkg/x.cpython-311-x86_64-linux-gnu.so", ELF_X86_64)
        assert verifier.check_v1(["./lambda_handler.py", "./draftsmith/__init__.py"]) != []


# --- The 2026-12-20 rules: V0, and V2-V4, V6, V7 as amended ---------------------------------------

#: Unix modes for the high half of ``external_attr``.
FILE_MODE = stat.S_IFREG | 0o644
DIR_MODE = stat.S_IFDIR | 0o755
LINK_MODE = stat.S_IFLNK | 0o777


def entry(name: str, mode: int | None = None) -> zipfile.ZipInfo:
    """A member with an explicit Unix mode (``None``: no mode at all, as some tools write)."""
    info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.external_attr = 0 if mode is None else mode << 16
    return info


def write_entries(path: Path, members: dict[str, bytes], extra: list[tuple[Any, bytes]]) -> Path:
    """``members`` written as ordinary files, then ``extra`` — names or ``ZipInfo`` —
    exactly as given, repeats included."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # zipfile warns on a repeated name; that is the point
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
            for name, data in members.items():
                archive.writestr(name, data)
            for item, data in extra:
                archive.writestr(item, data)
    return path


def stored_with_nul(path: Path, placeholder: str, stored: bytes) -> Path:
    """Rewrite one member's stored name, in its local and central headers, to
    ``stored`` (same length) — the way to put a NUL in a name, which zipfile
    will not write."""
    old = placeholder.encode("ascii")
    assert len(old) == len(stored)
    data = path.read_bytes()
    assert data.count(old) == 2, "one local and one central header"
    path.write_bytes(data.replace(old, stored))
    return path


#: (malformed name, its canonical spelling, the V0 reason) — the AC27 list.
MALFORMED = {
    "dot-slash": ("./draftsmith/x.py", "draftsmith/x.py", "'.' or '..' path component"),
    "dot-component": ("draftsmith/./x.py", "draftsmith/x.py", "'.' or '..' path component"),
    "double-slash": ("draftsmith//x.py", "draftsmith/x.py", "empty path component"),
    "dot-dot": ("draftsmith/../x.py", "x.py", "'.' or '..' path component"),
    "absolute": ("/abs.py", "abs.py", "absolute path"),
    "backslash": ("pkg\\x.py", "pkg/x.py", "backslash in name"),
    "drive-letter": ("C:x.py", "Cx.py", "colon in name"),
    "slash-dot-slash-at-end": ("pkg/x/./", "pkg/x/", "'.' or '..' path component"),
    "two-trailing-slashes": ("pkg/x//", "pkg/x/", "empty path component"),
}


class TestV0WellFormedNames:
    """R72 V0 (2026-12-20, S45): every member name canonical, none repeated,
    no symbolic link; reported as V0 while the other rules still run."""

    @pytest.fixture()
    def tree(self, source: Path) -> Path:
        """The synthetic working tree with one more module, so that the
        canonical spelling ``draftsmith/x.py`` is a file the package has."""
        (source / "draftsmith" / "x.py").write_bytes(b"X = 1\n")
        return source

    @pytest.mark.parametrize("case", list(MALFORMED))
    def test_ac27_v0_rejects_each_malformed_spelling_and_passes_the_canonical_one(
        self, verifier: ModuleType, tmp_path: Path, tree: Path, case: str
    ) -> None:
        malformed, canonical, reason = MALFORMED[case]
        members = compliant_members(tree)
        if canonical == "draftsmith/x.py":
            members.pop(canonical)  # the case's own member is added below, spelled each way
        data = b"X = 1\n"
        directory = canonical.endswith("/")
        good = write_entries(
            tmp_path / "good.zip",
            members,
            [(entry(canonical, DIR_MODE if directory else FILE_MODE), b"" if directory else data)],
        )
        assert verifier.static_violations(good, tree) == []
        bad = write_entries(
            tmp_path / "bad.zip",
            members,
            [(entry(malformed, DIR_MODE if directory else FILE_MODE), b"" if directory else data)],
        )
        found = verifier.static_violations(bad, tree)
        assert f"V0: {reason}: {malformed!r}" in found, found

    def test_ac27_v0_judges_the_stored_name_so_a_nul_is_seen(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        """A-n13. zipfile cuts a name at its NUL when it reads it: the member
        below reads as ``pkg/x``, which is canonical. The stored name is not."""
        archive = write_entries(
            tmp_path / "nul.zip", compliant_members(source), [(entry("pkg/xA.py", FILE_MODE), b"")]
        )
        stored_with_nul(archive, "pkg/xA.py", b"pkg/x\0.py")
        with zipfile.ZipFile(archive) as opened:
            (info,) = [i for i in opened.infolist() if i.orig_filename.startswith("pkg/x")]
        assert info.filename == "pkg/x" and info.orig_filename == "pkg/x\0.py"
        assert verifier.v0_name_reason(info.filename) is None, "the premise: the read name is fine"
        assert verifier.static_violations(archive, source) == ["V0: NUL in name: 'pkg/x\\x00.py'"]

    def test_ac27_v0_counts_a_nul_name_with_the_name_it_reads_as(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        """A-n13's other half: repeats are counted on the name extraction
        uses, so ``pkg/x\\0.py`` beside a real ``pkg/x`` is a repeat as well."""
        archive = write_entries(
            tmp_path / "nul2.zip",
            compliant_members(source),
            [(entry("pkg/x", FILE_MODE), b"real"), (entry("pkg/xA.py", FILE_MODE), b"other")],
        )
        stored_with_nul(archive, "pkg/xA.py", b"pkg/x\0.py")
        found = verifier.static_violations(archive, source)
        assert "V0: 2 members share the path 'pkg/x'" in found, found

    @pytest.mark.parametrize(
        ("extra", "line"),
        [
            (
                [(entry("pkg/dup.py", FILE_MODE), b"a"), (entry("pkg/dup.py", FILE_MODE), b"b")],
                "V0: 2 members share the path 'pkg/dup.py'",
            ),
            (
                [(entry("pkg/x", FILE_MODE), b"a"), (entry("pkg/x/", DIR_MODE), b"")],
                "V0: 2 members share the path 'pkg/x'",
            ),
            (
                [(entry("pkg/x/", DIR_MODE), b""), (entry("pkg/x/", DIR_MODE), b"")],
                "V0: 2 members share the path 'pkg/x'",
            ),
            (
                [(entry("pkg/link", LINK_MODE), b"../draftsmith/__init__.py")],
                "V0: symbolic link: 'pkg/link'",
            ),
            (
                [(entry("draftsmith/__init__.py", FILE_MODE), b"REPLACED = True\n")],
                "V0: 2 members share the path 'draftsmith/__init__.py'",
            ),
        ],
        ids=[
            "two-files",
            "file-and-directory",
            "two-directories",
            "symlink",
            "repeated-package-file",
        ],
    )
    def test_ac27_v0_rejects_repeats_and_symbolic_links(
        self, verifier: ModuleType, tmp_path: Path, source: Path, extra: Any, line: str
    ) -> None:
        archive = write_entries(tmp_path / "bad.zip", compliant_members(source), extra)
        found = verifier.static_violations(archive, source)
        assert line in found, found
        assert [f for f in found if f.startswith("V0")] == [line]

    @pytest.mark.parametrize(
        "extra",
        [
            [(entry("pkg/dup.py", FILE_MODE), b"a")],
            [(entry("pkg/x/", DIR_MODE), b""), (entry("pkg/x/y.py", FILE_MODE), b"a")],
            [(entry("pkg/link", FILE_MODE), b"../draftsmith/__init__.py")],
            [(entry("pkg/no-mode.py"), b"a"), (entry("pkg/no-mode-dir/"), b"")],
        ],
        ids=["one-file", "directory-and-its-file", "same-member-as-a-file", "no-unix-mode"],
    )
    def test_ac27_v0_control_the_canonical_counterparts_pass(
        self, verifier: ModuleType, tmp_path: Path, source: Path, extra: Any
    ) -> None:
        archive = write_entries(tmp_path / "good.zip", compliant_members(source), extra)
        assert verifier.static_violations(archive, source) == []

    @pytest.mark.parametrize(
        ("info", "data", "reason"),
        [
            (entry("pkg/x/", FILE_MODE), b"", "a file named like a directory entry"),
            (entry("pkg/x/", DIR_MODE), b"payload", "a file named like a directory entry"),
            (entry("pkg/x/"), b"payload", "a file named like a directory entry"),
            (entry("pkg/x", DIR_MODE), b"", "a directory entry without a trailing '/'"),
        ],
        ids=["slash-but-file-mode", "slash-but-content", "slash-no-mode-but-content", "dir-mode"],
    )
    def test_ac27_v0_a_directory_entry_is_what_its_name_and_its_mode_agree_on(
        self,
        verifier: ModuleType,
        tmp_path: Path,
        source: Path,
        info: zipfile.ZipInfo,
        data: bytes,
        reason: str,
    ) -> None:
        """A-n13's reading of "only a directory entry may end in /": the
        entry's Unix mode and size must agree with its name. Extractors
        disagree on an entry whose name and mode disagree, so it is refused."""
        archive = write_entries(tmp_path / "bad.zip", compliant_members(source), [(info, data)])
        found = verifier.static_violations(archive, source)
        assert [f for f in found if f.startswith("V0")] == [f"V0: {reason}: {info.filename!r}"]

    def test_ac27_v0_reports_and_the_other_rules_still_run(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        members = compliant_members(source)
        members[".env"] = b"SECRET=1\n"
        archive = write_entries(
            tmp_path / "both.zip", members, [(entry("/abs.py", FILE_MODE), b"")]
        )
        assert rules(verifier.static_violations(archive, source)) == {"V0", "V4"}

    def test_r72_v7_extracts_nothing_v0_refused(
        self, any_platform: ModuleType, tmp_path: Path
    ) -> None:
        stub = stub_archive(any_platform, tmp_path)
        with zipfile.ZipFile(stub, "a") as archive:
            archive.writestr("./draftsmith/extra_module.py", b"X = 1\n")
        assert any_platform.check_v7(stub) == ["V7: refusing to extract an archive that breaks V0"]

    def test_ac27_bug15_the_package_with_the_two_dotted_members_appended_is_rejected(
        self, verifier: ModuleType, tmp_path: Path
    ) -> None:
        """AC27's BUG-15 case on the working tree itself packaged (the real
        archive needs PyPI; the same two members appended to it were refused
        by hand — see the test report)."""
        members = {"lambda_handler.py": (HOSTING_DIR / "lambda_handler.py").read_bytes()}
        for name, path in verifier.expected_package_files(REPO_ROOT).items():
            members[name] = path.read_bytes()
        archive = write_zip(tmp_path / "real.zip", members)
        assert verifier.static_violations(archive, REPO_ROOT) == []
        changed = (REPO_ROOT / "draftsmith" / "__init__.py").read_bytes() + b"\nX = 1\n"
        with zipfile.ZipFile(archive, "a") as appended:
            appended.writestr("./draftsmith/__init__.py", changed)
            appended.writestr("./draftsmith/extra_module.py", b"X = 1\n")
        found = verifier.static_violations(archive, REPO_ROOT)
        assert found == [
            "V0: '.' or '..' path component: './draftsmith/__init__.py'",
            "V0: '.' or '..' path component: './draftsmith/extra_module.py'",
            "V2: not in the working tree: ./draftsmith/__init__.py",
            "V2: not in the working tree: ./draftsmith/extra_module.py",
        ]


class TestRulesAsAmendedOn20261220:
    @pytest.mark.parametrize(
        ("extra", "expected"),
        [
            ([(entry("tests/", DIR_MODE), b"")], "V4: repository tree tests/: tests/"),
            ([(entry(".git/", DIR_MODE), b"")], "V4: version-control data: .git/"),
            ([(entry("Tests/", DIR_MODE), b"")], "V4: repository tree tests/: Tests/"),
            ([(entry("pkg/.ENV/", DIR_MODE), b"")], "V4: environment file: pkg/.ENV/"),
        ],
        ids=["tests", "git", "Tests", "env-directory"],
    )
    def test_ac27_v4_judges_empty_directory_entries(
        self, verifier: ModuleType, tmp_path: Path, source: Path, extra: Any, expected: str
    ) -> None:
        archive = write_entries(tmp_path / "dirs.zip", compliant_members(source), extra)
        assert verifier.static_violations(archive, source) == [expected]

    def test_ac27_v4_control_nested_tree_names_as_directory_entries_pass(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        extra = [(entry(name, DIR_MODE), b"") for name in ("boto3/docs/", "anyio/tests/", "x/")]
        archive = write_entries(tmp_path / "dirs.zip", compliant_members(source), extra)
        assert verifier.static_violations(archive, source) == []

    @pytest.mark.parametrize(
        ("name", "reason"),
        [
            ("pkg/KEY.PEM", "PEM file"),
            ("pkg/.ENV", "environment file"),
            ("prod.TFVARS", "Terraform variables file"),
            ("Docs/x.md", "repository tree docs/"),
            ("INFRA/demo/main.tf", "repository tree infra/"),
            ("Tests_Browser/x.py", "repository tree tests_browser/"),
            ("pkg/.GIT/config", "version-control data"),
            ("pkg/.GitIgnore", "version-control data"),
            ("TERRAFORM.TFSTATE.BACKUP", "Terraform state"),
            ("botocore/CACERT.PEM", "PEM file"),
            ("Botocore/cacert.pem", "PEM file"),
        ],
    )
    def test_ac27_v4_is_case_insensitive_and_the_exemption_is_exact(
        self, verifier: ModuleType, tmp_path: Path, source: Path, name: str, reason: str
    ) -> None:
        """S46. ``botocore/CACERT.PEM`` holds the certificate-only bundle that
        passes at ``botocore/cacert.pem``; it is judged as an ordinary PEM file."""
        members = compliant_members(source)
        members[name] = CA_BUNDLE.encode("ascii")
        assert violations(verifier, tmp_path, source, members) == [f"V4: {reason}: {name}"]

    @pytest.mark.parametrize(
        ("extra", "expected"),
        [
            (
                [(entry("draftsmith/adapters/bedrock/__init__.py", FILE_MODE), b"import boto3\n")],
                {"V2", "V3"},
            ),
            ([(entry("draftsmith/adapters/anthropic/", DIR_MODE), b"")], {"V3"}),
            ([(entry("draftsmith/adapters/bedrock/", DIR_MODE), b"")], {"V3"}),
            (
                [(entry("draftsmith/adapters/anthropic/client.py", FILE_MODE), b"")],
                {"V2", "V3"},
            ),
        ],
        ids=["bedrock-package", "anthropic-directory-entry", "bedrock-directory-entry", "nested"],
    )
    def test_ac27_v3_names_an_adapter_in_any_form(
        self, verifier: ModuleType, tmp_path: Path, source: Path, extra: Any, expected: set[str]
    ) -> None:
        archive = write_entries(tmp_path / "adapter.zip", compliant_members(source), extra)
        found = verifier.static_violations(archive, source)
        assert rules(found) == expected, found
        (name,) = [name for name, _ in [(e.filename, d) for e, d in extra]]
        assert f"V3: omitted adapter present: {name}" in found

    @pytest.mark.parametrize(
        ("name", "named"),
        [
            # A-n14: the adapter's bytecode, one level further down, is named
            ("draftsmith/adapters/__pycache__/bedrock.cpython-312.pyc", True),
            ("draftsmith/adapters/__pycache__/anthropic.cpython-312.opt-1.pyc", True),
            ("draftsmith/adapters/bedrock.pyc", True),
            # and nothing else of the same shape
            ("draftsmith/adapters/__pycache__/sample.cpython-312.pyc", False),
            ("draftsmith/adapters/__pycache__/", False),
            ("draftsmith/adapters/__pycache__/x/bedrock.pyc", False),
            ("draftsmith/adapters/sample/bedrock.py", False),
            ("draftsmith/adapters/bedrockish.py", False),
            ("draftsmith/bedrock.py", False),
            ("pkg/adapters/__pycache__/bedrock.cpython-312.pyc", False),
        ],
    )
    def test_r72_v3_names_adapter_bytecode_and_nothing_beside_it(
        self, verifier: ModuleType, name: str, named: bool
    ) -> None:
        """A-n14, accepted: stricter than the ruled text by exactly the
        adapter's bytecode under ``adapters/__pycache__/``. A compliant
        archive never holds that file (V2 refuses it as well), so this
        refuses nothing the ruling would let through."""
        assert (verifier.check_v3([name]) != []) is named

    @pytest.mark.parametrize(
        ("name", "header", "ok"),
        [
            ("pkg/libfast.cpython-311-x86_64-linux-gnu.so", ELF_X86_64, False),
            ("pkg/libfast.cpython-312-x86_64-linux-gnu.so", ELF_X86_64, True),
            ("pkg/x.libs/libz-1a2b.so.1", ELF_X86_64, True),
            ("pkg/libz.so", ELF_X86_64, True),
            ("pkg/fast.so", ELF_X86_64, False),
            ("pkg/x.libs/fast.cpython-311-x86_64-linux-gnu.so", ELF_X86_64, False),
            ("pkg/libfast.abi3.so", ELF_X86_64, True),
            ("pkg/libfast.pypy310-pp73-x86_64-linux-gnu.so", ELF_X86_64, False),
            ("pkg/libz.so", ELF_AARCH64, False),
            ("pkg/x.libs/libz-1a2b.so.1", ELF_AARCH64, False),
        ],
    )
    def test_ac27_v6_judges_every_tagged_extension_by_its_tag(
        self,
        verifier: ModuleType,
        tmp_path: Path,
        source: Path,
        name: str,
        header: bytes,
        ok: bool,
    ) -> None:
        """BUG-14 as ruled: a ``.<tag>.so`` is an extension module whatever
        its directory and prefix; an untagged one passes only as a bundled
        library; every shared object is an x86_64 ELF."""
        members = compliant_members(source)
        members[name] = header
        found = violations(verifier, tmp_path, source, members)
        assert (found == []) is ok, found
        assert ok or rules(found) == {"V6"}

    @pytest.mark.parametrize(
        "key", ["sys_path", "loaded_from", "page", "fonts", "create", "bedrock"]
    )
    def test_ac27_v7_a_report_missing_any_evidence_is_a_violation(
        self, verifier: ModuleType, key: str
    ) -> None:
        fonts = {"a.woff2": "1" * 64}
        report = good_report(verifier, "/r", fonts)
        assert verifier.judge_v7(report, "/r", fonts) == []
        del report[key]
        found = verifier.judge_v7(report, "/r", fonts)
        assert f"V7: the report lacks {key!r}" in found, found

    @pytest.mark.parametrize("key", ["sys_path", "loaded_from"])
    def test_r72_v7_empty_evidence_is_not_missing_evidence(
        self, verifier: ModuleType, key: str
    ) -> None:
        """An empty import path or module list is a report with nothing
        wrong in it, which the subprocess cannot produce; what is pinned is
        that only *absence* is a violation (R72's wording), so the two are not
        confused by a later refactor."""
        fonts = {"a.woff2": "1" * 64}
        report = good_report(verifier, "/r", fonts)
        report[key] = [] if key == "sys_path" else {}
        assert verifier.judge_v7(report, "/r", fonts) == []


# --- V4's helpers and V5, V6 directly -------------------------------------------------------------


class TestPureRules:
    def test_r72_the_ca_bundle_rule_accepts_a_bundle(self, verifier: ModuleType) -> None:
        assert verifier.ca_bundle_problem(CA_BUNDLE.encode()) is None
        assert verifier.ca_bundle_problem(("\n# x\n\n" + CERTIFICATE + "\n\n").encode()) is None

    def test_r72_the_exemption_is_by_exact_path(self, verifier: ModuleType) -> None:
        def read(name: str) -> bytes:
            return CA_BUNDLE.encode()

        assert verifier.check_v4(read, ["botocore/cacert.pem"]) == []
        for name in (
            "x/botocore/cacert.pem",
            "Botocore/cacert.pem",
            "./botocore/cacert.pem",
        ):
            assert verifier.check_v4(read, [name]) != [], name

    def test_r72_the_exemption_reads_the_exempted_member(self, verifier: ModuleType) -> None:
        seen: list[str] = []

        def read(name: str) -> bytes:
            seen.append(name)
            return PRIVATE_KEY.encode()

        assert verifier.check_v4(read, ["botocore/cacert.pem"]) != []
        assert seen == ["botocore/cacert.pem"]

    @pytest.mark.parametrize(
        ("zip_bytes", "unzipped", "expected"),
        [
            (100, 1000, set()),
            (101, 1000, {"archive"}),
            (100, 1001, {"contents"}),
            (101, 1001, {"archive", "contents"}),
        ],
    )
    def test_r72_v5_limits_are_inclusive_ceilings(
        self, verifier: ModuleType, zip_bytes: int, unzipped: int, expected: set[str]
    ) -> None:
        members = [verifier.Member("a", unzipped - 1), verifier.Member("b", 1)]
        found = verifier.check_v5(zip_bytes, members, max_zip_bytes=100, max_unzipped_bytes=1000)
        assert {line.split()[1] for line in found} == expected
        assert all(line.startswith("V5: ") for line in found)

    def test_r72_v5_defaults_are_the_lambda_quotas(self, verifier: ModuleType) -> None:
        assert verifier.MAX_ZIP_BYTES == 50 * 1024 * 1024
        assert verifier.MAX_UNZIPPED_BYTES == 250 * 1024 * 1024
        member = [verifier.Member("big", 250 * 1024 * 1024 + 1)]
        assert verifier.check_v5(1, member) != []
        assert verifier.check_v5(50 * 1024 * 1024 + 1, []) != []
        assert verifier.check_v5(50 * 1024 * 1024, [verifier.Member("x", 250 * 1024 * 1024)]) == []

    def test_ac27_an_oversize_archive_fails_v5_through_the_limit_parameters(
        self, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        members = compliant_members(source)
        members["pkg/big.bin"] = bytes(4096)
        archive = write_zip(tmp_path / "big.zip", members)
        total = sum(len(v) for v in members.values())
        assert verifier.static_violations(archive, source, max_unzipped_bytes=total) == []
        found = verifier.static_violations(archive, source, max_unzipped_bytes=total - 1)
        assert rules(found) == {"V5"}
        size = archive.stat().st_size
        assert rules(verifier.static_violations(archive, source, max_zip_bytes=size - 1)) == {"V5"}

    def test_r72_the_elf_check(self, verifier: ModuleType) -> None:
        assert verifier.elf_is_x86_64_linux(ELF_X86_64[:20])
        for header in (ELF_AARCH64, ELF_32BIT, ELF_BIG_ENDIAN, MACH_O, b"", ELF_X86_64[:19]):
            assert not verifier.elf_is_x86_64_linux(header)

    def test_r72_v6_reads_headers_only_of_compiled_files(self, verifier: ModuleType) -> None:
        asked: list[str] = []

        def read_header(name: str) -> bytes:
            asked.append(name)
            return ELF_X86_64[:20]

        names = ["a.py", "b/_x.cpython-312-x86_64-linux-gnu.so", "c.txt", "d.libs/libz.so.1"]
        assert verifier.check_v6(read_header, names) == []
        assert sorted(asked) == ["b/_x.cpython-312-x86_64-linux-gnu.so", "d.libs/libz.so.1"]


# --- V7 -------------------------------------------------------------------------------------------

STUB_HANDLER = """
import base64, json, os
import draftsmith, pydantic_core, mangum

ROOT = os.path.dirname(os.path.abspath(__file__))
POSTURE = {posture!r}

def create_handler(settings, store):
    assert settings == {{"DRAFTSMITH_SESSIONS_TABLE": "verify-sessions"}}
    def handle(event, context):
        method = event["requestContext"]["http"]["method"]
        path = event["rawPath"]
        if method == "GET" and path == "/":
            return {{"statusCode": 200, "body": "<html>" + POSTURE + "</html>"}}
        if method == "GET" and path.startswith("/static/fonts/"):
            name = path.rsplit("/", 1)[1]
            with open(os.path.join(ROOT, "draftsmith/web/static/fonts", name), "rb") as handle:
                data = handle.read()
            return {{"statusCode": 200, "isBase64Encoded": True,
                     "body": base64.b64encode(data).decode()}}
        if method == "POST" and path == "/api/sessions":
            try:
                store.get_item(TableName="t", Key={{}})
            except RuntimeError:
                return {{"statusCode": 503,
                         "body": json.dumps({{"error": {{"code": "store_unavailable"}}}})}}
        return {{"statusCode": 404, "body": ""}}
    return handle
"""


def stub_archive(
    verifier: ModuleType, tmp_path: Path, changes: dict[str, bytes | None] | None = None
) -> Path:
    """An archive whose handler and three imported packages are stand-ins that
    behave as V7 expects of the real ones."""
    members: dict[str, bytes] = {
        "lambda_handler.py": STUB_HANDLER.format(posture=verifier.HOSTED_POSTURE_ELEMENT).encode(),
        "draftsmith/__init__.py": b"",
        "draftsmith/adapters/__init__.py": b"",
        "pydantic_core/__init__.py": b"",
        "mangum/__init__.py": b"",
    }
    for name in verifier.font_digests(REPO_ROOT):
        members[f"draftsmith/web/static/fonts/{name}"] = (
            REPO_ROOT / "draftsmith/web/static/fonts" / name
        ).read_bytes()
    for name, data in (changes or {}).items():
        if data is None:
            members.pop(name, None)
        else:
            members[name] = data
    return write_zip(tmp_path / "stub.zip", members)


@pytest.fixture()
def any_platform(verifier: ModuleType, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Run V7's subprocess with this interpreter: the stub archive is pure Python."""
    monkeypatch.setattr(verifier, "v7_platform_problem", lambda: None)
    return verifier


class TestV7:
    def test_r72_v7_passes_a_stub_archive_that_behaves(
        self, any_platform: ModuleType, tmp_path: Path
    ) -> None:
        assert any_platform.check_v7(stub_archive(any_platform, tmp_path)) == []

    def test_r72_v7_imports_from_the_archive_alone(
        self, any_platform: ModuleType, tmp_path: Path
    ) -> None:
        """pytest is importable here; inside V7's subprocess it must not be."""
        handler = STUB_HANDLER.format(posture=any_platform.HOSTED_POSTURE_ELEMENT)
        archive = stub_archive(
            any_platform, tmp_path, {"lambda_handler.py": ("import pytest\n" + handler).encode()}
        )
        found = any_platform.check_v7(archive)
        assert len(found) == 1 and "did not run" in found[0] and "pytest" in found[0]

    def test_r72_v7_fails_when_the_bedrock_adapter_imports(
        self, any_platform: ModuleType, tmp_path: Path
    ) -> None:
        archive = stub_archive(any_platform, tmp_path, {"draftsmith/adapters/bedrock.py": b""})
        found = any_platform.check_v7(archive)
        assert found == [
            "V7: import draftsmith.adapters.bedrock gave 'imported', not ModuleNotFoundError"
        ]

    def test_r72_v7_fails_when_a_font_differs(
        self, any_platform: ModuleType, tmp_path: Path
    ) -> None:
        name = next(iter(any_platform.font_digests(REPO_ROOT)))
        archive = stub_archive(
            any_platform, tmp_path, {f"draftsmith/web/static/fonts/{name}": b"wOF2"}
        )
        assert any_platform.check_v7(archive) == [
            f"V7: font {name} was not served with the working tree's bytes"
        ]

    def test_r72_v7_reports_a_missing_dependency(
        self, any_platform: ModuleType, tmp_path: Path
    ) -> None:
        archive = stub_archive(any_platform, tmp_path, {"mangum/__init__.py": None})
        found = any_platform.check_v7(archive)
        assert len(found) == 1 and "did not run" in found[0] and "mangum" in found[0]

    def test_r72_v7_refuses_unsafe_member_names(
        self, any_platform: ModuleType, tmp_path: Path
    ) -> None:
        archive = write_zip(tmp_path / "unsafe.zip", {"../escape.py": b""})
        found = any_platform.check_v7(archive)
        assert len(found) == 1 and found[0].startswith("V7: refusing to extract")
        assert not (tmp_path / "escape.py").exists()

    def test_r72_v7_reports_itself_failed_off_platform(
        self, verifier: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(verifier.platform, "machine", lambda: "aarch64")
        problem = verifier.v7_platform_problem()
        assert problem is not None and "aarch64" in problem
        found = verifier.check_v7(stub_archive(verifier, tmp_path))
        assert len(found) == 1 and found[0].startswith("V7: needs CPython 3.12 on x86_64 Linux")

    def test_r72_safe_to_extract(self, verifier: ModuleType) -> None:
        assert verifier.safe_to_extract(["a/b.py", "a..b/c", "x.py"]) == []
        assert verifier.safe_to_extract(["/abs", "\\win", "a/../b", "c:/x"]) == [
            "/abs",
            "\\win",
            "a/../b",
            "c:/x",
        ]


class TestV7Isolation:
    """V7's claim is about *where the code came from*: "a subprocess whose
    import path is the extracted archive alone". These run the real
    subprocess and read the report it sends back."""

    @pytest.fixture()
    def decoy(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        """A module that exists only in the current directory and on
        ``PYTHONPATH`` — the two places an unisolated interpreter looks."""
        directory = tmp_path / "decoy"
        directory.mkdir()
        (directory / "decoy_marker.py").write_text("FOUND = True\n", encoding="utf-8")
        monkeypatch.chdir(directory)
        monkeypatch.setenv("PYTHONPATH", str(directory))
        return directory

    def reported(
        self, verifier: ModuleType, monkeypatch: pytest.MonkeyPatch, archive: Path
    ) -> tuple[list[str], dict[str, Any], str]:
        seen: dict[str, Any] = {}
        judge = verifier.judge_v7

        def spy(report: dict[str, Any], root: str, fonts: dict[str, str]) -> list[str]:
            seen.update(report=report, root=root)
            return list(judge(report, root, fonts))

        monkeypatch.setattr(verifier, "judge_v7", spy)
        found = verifier.check_v7(archive)
        return found, seen.get("report", {}), seen.get("root", "")

    def test_r72_v7s_import_path_is_the_archive_and_the_standard_library(
        self,
        any_platform: ModuleType,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        decoy: Path,
    ) -> None:
        found, report, root = self.reported(
            any_platform, monkeypatch, stub_archive(any_platform, tmp_path)
        )
        assert found == []
        path = report["sys_path"]
        assert path[0] == root and Path(root).name == "archive"
        assert "" not in path and "." not in path
        assert str(decoy) not in path and str(REPO_ROOT) not in path
        assert not [entry for entry in path if "site-packages" in entry or "dist-packages" in entry]
        stdlib = Path(sys.base_prefix).resolve()
        for entry in path[1:]:
            assert Path(entry).resolve().is_relative_to(stdlib), entry

    def test_r72_v7_reports_where_each_of_the_four_modules_came_from(
        self, any_platform: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The judge can only refuse a module from outside the archive if the
        subprocess says where each one was loaded from."""
        found, report, root = self.reported(
            any_platform, monkeypatch, stub_archive(any_platform, tmp_path)
        )
        assert found == []
        loaded = report["loaded_from"]
        assert sorted(loaded) == ["draftsmith", "lambda_handler", "mangum", "pydantic_core"]
        assert all(Path(location).is_relative_to(root) for location in loaded.values())
        assert set(report) >= {"sys_path", "loaded_from", "page", "fonts", "create", "bedrock"}

    def test_r72_v7_cannot_import_from_the_current_directory_or_pythonpath(
        self,
        any_platform: ModuleType,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        decoy: Path,
    ) -> None:
        handler = STUB_HANDLER.format(posture=any_platform.HOSTED_POSTURE_ELEMENT)
        archive = stub_archive(
            any_platform,
            tmp_path,
            {"lambda_handler.py": ("import decoy_marker\n" + handler).encode()},
        )
        completed = subprocess.run(
            [sys.executable, "-c", "import decoy_marker; print(decoy_marker.FOUND)"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.stdout.strip() == "True", "the premise: the decoy is importable here"
        found = any_platform.check_v7(archive)
        assert len(found) == 1 and "did not run" in found[0] and "decoy_marker" in found[0]

    def test_r72_v7_does_not_pass_the_callers_environment_on(
        self, any_platform: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A hosted app refuses to start when a provider is named (R49); the
        archive must be judged as Lambda would run it, not as this shell is
        configured — and no credential of the caller's may reach archive code."""
        monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "caller-secret")
        monkeypatch.setenv("DRAFTSMITH_PROVIDER", "bedrock")
        handler = STUB_HANDLER.format(posture=any_platform.HOSTED_POSTURE_ELEMENT)
        leak = (
            "import os\n"
            "LEAKED = [k for k in os.environ if k.startswith(('AWS_', 'DRAFTSMITH_'))]\n"
            "assert not LEAKED, LEAKED\n"
        )
        archive = stub_archive(
            any_platform, tmp_path, {"lambda_handler.py": (leak + handler).encode()}
        )
        assert any_platform.check_v7(archive) == []


def good_report(verifier: ModuleType, root: str, fonts: dict[str, str]) -> dict[str, Any]:
    return {
        "sys_path": [root, "/usr/lib/python312.zip", "/usr/lib/python3.12"],
        "loaded_from": {
            "lambda_handler": f"{root}/lambda_handler.py",
            "draftsmith": f"{root}/draftsmith/__init__.py",
        },
        "page": {"status": 200, "text": f"<main>{verifier.HOSTED_POSTURE_ELEMENT}</main>"},
        "fonts": {name: {"status": 200, "sha256": digest} for name, digest in fonts.items()},
        "create": {"status": 503, "text": '{"error": {"code": "store_unavailable"}}'},
        "bedrock": "ModuleNotFoundError",
    }


JUDGE_BREAKS = {
    "site-packages-on-path": lambda r: r["sys_path"].append("/usr/lib/python3.12/site-packages"),
    "dist-packages-on-path": lambda r: r["sys_path"].append("/usr/lib/python3/dist-packages"),
    "module-from-outside": lambda r: r["loaded_from"].update(
        mangum="/usr/lib/x/mangum/__init__.py"
    ),
    "page-500": lambda r: r["page"].update(status=500),
    "page-without-banner": lambda r: r["page"].update(text="<main></main>"),
    "page-with-localhost-sentence": lambda r: r["page"].update(
        text=r["page"]["text"] + "Do not expose this port"
    ),
    "font-missing": lambda r: r["fonts"].clear(),
    "font-wrong-digest": lambda r: next(iter(r["fonts"].values())).update(sha256="0" * 64),
    "font-404": lambda r: next(iter(r["fonts"].values())).update(status=404),
    "create-500": lambda r: r["create"].update(status=500),
    "create-wrong-code": lambda r: r["create"].update(text='{"error": {"code": "internal"}}'),
    "create-not-json": lambda r: r["create"].update(text="oops"),
    "bedrock-imported": lambda r: r.update(bedrock="imported"),
    "bedrock-other-error": lambda r: r.update(bedrock="ImportError"),
    "bedrock-missing": lambda r: r.pop("bedrock"),
}


class TestJudgeV7:
    FONTS: ClassVar[dict[str, str]] = {"a.woff2": "1" * 64, "b.woff2": "2" * 64}

    def test_r72_a_good_report_passes(self, verifier: ModuleType) -> None:
        assert (
            verifier.judge_v7(
                good_report(verifier, "/tmp/r/archive", self.FONTS), "/tmp/r/archive", self.FONTS
            )
            == []
        )

    @pytest.mark.parametrize("case", list(JUDGE_BREAKS))
    def test_r72_each_broken_report_fails_v7(self, verifier: ModuleType, case: str) -> None:
        report = good_report(verifier, "/tmp/r/archive", self.FONTS)
        JUDGE_BREAKS[case](report)
        found = verifier.judge_v7(report, "/tmp/r/archive", self.FONTS)
        assert found and all(line.startswith("V7: ") for line in found)

    def test_r72_no_fonts_in_the_tree_is_itself_a_failure(self, verifier: ModuleType) -> None:
        assert verifier.judge_v7(good_report(verifier, "/r", {}), "/r", {}) != []

    def test_r72_the_font_digests_are_the_working_trees(self, verifier: ModuleType) -> None:
        digests = verifier.font_digests(REPO_ROOT)
        fonts = REPO_ROOT / "draftsmith/web/static/fonts"
        assert sorted(digests) == sorted(p.name for p in fonts.glob("*.woff2"))
        assert len(digests) == 2
        for name, digest in digests.items():
            assert digest == hashlib.sha256((fonts / name).read_bytes()).hexdigest()


# --- The command line -----------------------------------------------------------------------------


class TestMain:
    def test_r72_usage_and_unreadable_archive_exit_2(
        self, verifier: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert verifier.main([]) == 2
        assert verifier.main(["a.zip", "b.zip"]) == 2
        not_zip = tmp_path / "x.zip"
        not_zip.write_bytes(b"not a zip")
        assert verifier.main([str(not_zip)]) == 2
        assert verifier.main([str(tmp_path / "missing.zip")]) == 2
        assert "usage" in capsys.readouterr().err

    def test_r72_violations_exit_1_naming_each_rule(
        self,
        verifier: ModuleType,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        archive = write_zip(tmp_path / "a.zip", {"x.txt": b""})
        monkeypatch.setattr(verifier, "verify", lambda path: ["V3: a", "V1: b", "V3: c"])
        assert verifier.main([str(archive)]) == 1
        out = capsys.readouterr().out.splitlines()
        assert out == ["V3: a", "V1: b", "V3: c", "verify_package: FAILED V1, V3 (3 violations)"]

    def test_r72_a_clean_archive_exits_0(
        self, verifier: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        archive = write_zip(tmp_path / "a.zip", {"x.txt": b""})
        monkeypatch.setattr(verifier, "verify", lambda path: [])
        assert verifier.main([str(archive)]) == 0

    def test_r72_verify_runs_all_seven_rules(
        self, verifier: ModuleType, tmp_path: Path, source: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An archive empty of everything fails V1 and V2 statically and V7 by running."""
        archive = write_zip(tmp_path / "a.zip", {"x.txt": b""})
        monkeypatch.setattr(verifier, "v7_platform_problem", lambda: None)
        found = verifier.verify(archive, source)
        assert {"V1", "V2", "V7"} <= rules(found)


# --- R70: the lock --------------------------------------------------------------------------------


def lock_requirements(text: str) -> list[tuple[str, str, list[str]]]:
    """``(name, version, hashes)`` per requirement; raises on any other kind of line."""
    logical: list[str] = []
    current = ""
    for line in text.splitlines():
        stripped = line.strip()
        if not current and (not stripped or stripped.startswith("#")):
            continue
        current += " " + stripped.removesuffix("\\").strip()
        if not stripped.endswith("\\"):
            logical.append(current.strip())
            current = ""
    assert current == "", "a continuation runs off the end"
    requirements = []
    for entry in logical:
        tokens = entry.split()
        match = re.fullmatch(r"([a-z0-9][a-z0-9-]*)==([0-9][0-9a-zA-Z.+!-]*)", tokens[0])
        if match is None:
            raise AssertionError(f"not a pinned requirement: {entry[:80]}")
        hashes = []
        for token in tokens[1:]:
            hashed = re.fullmatch(r"--hash=sha256:([0-9a-f]{64})", token)
            if hashed is None:
                raise AssertionError(f"{match.group(1)}: unexpected token {token[:40]}")
            hashes.append(hashed.group(1))
        requirements.append((match.group(1), match.group(2), hashes))
    return requirements


def direct_dependencies() -> dict[str, str]:
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    found = {}
    for spec in [*project["dependencies"], *project["optional-dependencies"]["hosted"]]:
        name, constraint = re.fullmatch(r"([A-Za-z0-9_.-]+)\s*(.*)", spec).groups()  # type: ignore[union-attr]
        found[re.sub(r"[-_.]+", "-", name).lower()] = constraint
    return found


def satisfies(version: str, constraint: str) -> bool:
    def key(text: str) -> tuple[int, ...]:
        return tuple(int(part) for part in text.split("."))

    operations = {">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "==": lambda a, b: a == b}
    for clause in filter(None, (c.strip() for c in constraint.split(","))):
        operator, bound = re.fullmatch(r"(>=|<|==)\s*([0-9.]+)", clause).groups()  # type: ignore[union-attr]
        width = max(len(key(version)), len(key(bound)))
        left = key(version) + (0,) * (width - len(key(version)))
        right = key(bound) + (0,) * (width - len(key(bound)))
        if not operations[operator](left, right):
            return False
    return True


#: Distributions the function's lock must not hold: the model SDK (the
#: provider lock's artifact layer), the development tools, and certifi (whose
#: absence is the reason V4 exempts botocore's CA bundle, R72).
LOCK_FORBIDDEN_NAMES = (
    "anthropic",
    "pytest",
    "ruff",
    "mypy",
    "httpx",
    "python-hcl2",
    "moto",
    "certifi",
)
LOCK_FORBIDDEN_TEXT = (
    r"\bgit\+",
    r"https?://",
    r"file:",
    r"(^|\s)-e\s",
    r"(^|\s)\.\.?/",
    r"--index-url",
    r"--extra-index-url",
    r"--find-links",
    r"--trusted-host",
    r"\s@\s",
)


def lock_name_problems(names: list[str]) -> list[str]:
    return [name for name in LOCK_FORBIDDEN_NAMES if name in names]


def lock_text_problems(text: str) -> list[str]:
    """R70: no VCS, URL or local-path entry, and no option that changes where
    pip looks. Comment lines are excluded: the header records a command."""
    body = "\n".join(line for line in text.splitlines() if not line.strip().startswith("#"))
    return [pattern for pattern in LOCK_FORBIDDEN_TEXT if re.search(pattern, body, re.MULTILINE)]


class TestLockR70:
    @pytest.fixture(scope="class")
    def requirements(self) -> list[tuple[str, str, list[str]]]:
        return lock_requirements(LOCK.read_text(encoding="utf-8"))

    def test_r70_every_line_is_pinned_and_hashed(self, requirements: list[Any]) -> None:
        assert requirements
        for name, _, hashes in requirements:
            assert hashes, name
            assert len(hashes) == len(set(hashes)), name
        names = [name for name, _, _ in requirements]
        assert names == sorted(set(names))

    def test_ac27_at_least_the_direct_dependencies_each_within_its_specifier(
        self, requirements: list[Any]
    ) -> None:
        pinned = {name: version for name, version, _ in requirements}
        direct = direct_dependencies()
        assert set(direct) == {"pydantic", "fastapi", "uvicorn", "mangum", "boto3"}
        assert len(pinned) >= len(direct)
        for name, constraint in direct.items():
            assert name in pinned, name
            assert satisfies(pinned[name], constraint), (name, pinned[name], constraint)

    def test_r70_the_closure_is_taken_literally(self, requirements: list[Any]) -> None:
        names = {name for name, _, _ in requirements}
        assert {"uvicorn", "click", "h11", "botocore", "pydantic-core", "starlette"} <= names

    def test_r70_no_anthropic_and_no_development_tool(self, requirements: list[Any]) -> None:
        assert lock_name_problems([name for name, _, _ in requirements]) == []

    def test_r70_the_name_check_sees_a_forbidden_distribution(self) -> None:
        sample = lock_requirements(
            "".join(
                f"{name}==1.0.0 \\\n    --hash=sha256:{'a' * 64}\n"
                for name in ("anthropic", "boto3", "pytest")
            )
        )
        assert lock_name_problems([name for name, _, _ in sample]) == ["anthropic", "pytest"]

    def test_r70_no_vcs_url_path_or_index_option(self) -> None:
        assert lock_text_problems(LOCK.read_text(encoding="utf-8")) == []

    @pytest.mark.parametrize(
        "line",
        [
            "x @ git+https://github.com/x/y@main",
            "https://example.org/x-1.0-py3-none-any.whl",
            "x @ file:///tmp/x.whl",
            "-e ./local",
            "./vendored/x.whl",
            "--index-url https://example.org/simple",
            "--extra-index-url https://example.org/simple",
            "--find-links ./wheels",
            "--trusted-host example.org",
            "x @ ../x",
        ],
    )
    def test_r70_the_text_scan_sees_each_kind_of_entry_r70_forbids(self, line: str) -> None:
        text = LOCK.read_text(encoding="utf-8")
        assert lock_text_problems(text + line + "\n") != []
        assert lock_text_problems(text + "# " + line + "\n") == [], "a comment installs nothing"

    def test_r70_the_header_records_the_regenerating_command(self) -> None:
        lines = LOCK.read_text(encoding="utf-8").splitlines()
        assert lines[0] == "# This file was autogenerated by uv via the following command:"
        command = lines[1].removeprefix("#").strip()
        assert command.startswith("uv pip compile pyproject.toml --extra hosted ")
        for flag in (
            "--python-version 3.12",
            "--python-platform x86_64-manylinux_2_17",
            "--only-binary :all:",
            "--generate-hashes",
            "--output-file hosting/requirements.lock",
        ):
            assert flag in command, flag
        assert "--extra anthropic" not in command and "--extra dev" not in command

    @pytest.mark.parametrize(
        "sample",
        [
            "boto3>=1.34 \\\n    --hash=sha256:" + "a" * 64 + "\n",
            "boto3==1.45.5\n",
            "boto3==1.45.5 \\\n    --hash=md5:" + "a" * 32 + "\n",
            "git+https://github.com/x/y@main#egg=y\n",
            "-e ./local\n",
            "--index-url https://example.org/simple\nboto3==1.0 \\\n    --hash=sha256:"
            + "a" * 64
            + "\n",
            "boto3 @ https://example.org/boto3.whl \\\n    --hash=sha256:" + "a" * 64 + "\n",
        ],
    )
    def test_r70_the_lock_reader_rejects_a_bad_entry(self, sample: str) -> None:
        with pytest.raises(AssertionError):
            entries = lock_requirements(sample)
            assert all(hashes for _, _, hashes in entries)

    def test_r70_the_specifier_check_has_teeth(self) -> None:
        assert satisfies("0.22.0", ">= 0.19, < 1")
        assert not satisfies("1.0.0", ">= 0.19, < 1")
        assert not satisfies("0.18.9", ">= 0.19, < 1")
        assert satisfies("2.14.4", ">= 2.7, < 3")


# --- R71: the builder's pure parts ----------------------------------------------------------------


class TestBuilderR71:
    def test_r71_the_pip_command(self, builder: ModuleType, tmp_path: Path) -> None:
        command = builder.pip_install_command(tmp_path / "lock", tmp_path / "target")
        assert command[:4] == [sys.executable, "-m", "pip", "install"]
        flags = command[4:]
        for flag in ("--require-hashes", "--no-deps", "--only-binary=:all:", "--no-compile"):
            assert flag in flags, flag
        pairs = dict(itertools.pairwise(flags))
        assert pairs["--platform"] == "manylinux2014_x86_64"
        assert pairs["--implementation"] == "cp"
        assert pairs["--python-version"] == "3.12"
        assert pairs["--target"] == str(tmp_path / "target")
        assert pairs["--requirement"] == str(tmp_path / "lock")
        assert command.count("--requirement") == 1
        for forbidden in (
            "--pre",
            "--no-binary",
            "--index-url",
            "--extra-index-url",
            "--editable",
            "-e",
        ):
            assert forbidden not in command, forbidden

    def test_r71_the_build_uses_the_committed_lock(self, builder: ModuleType) -> None:
        assert builder.LOCK_FILE == LOCK
        assert builder.OUTPUT == REPO_ROOT / "dist" / "draftsmith-lambda.zip"
        assert builder.ENTRY_MODULE == HOSTING_DIR / "lambda_handler.py"

    def test_r71_package_entries_omit_adapters_and_bytecode(
        self, builder: ModuleType, source: Path
    ) -> None:
        names = [name for name, _ in builder.package_entries(source / "draftsmith")]
        assert names == sorted(names)
        assert "draftsmith/adapters/sample.py" in names
        assert "draftsmith/web/static/fonts/inter.woff2" in names
        for absent in (
            "draftsmith/adapters/bedrock.py",
            "draftsmith/adapters/anthropic.py",
            "draftsmith/__pycache__/__init__.cpython-312.pyc",
        ):
            assert absent not in names

    def test_r71_builder_and_verifier_agree_on_the_working_tree(
        self, builder: ModuleType, verifier: ModuleType
    ) -> None:
        built = {name: path for name, path in builder.package_entries(REPO_ROOT / "draftsmith")}
        assert built == verifier.expected_package_files(REPO_ROOT)

    def test_r71_third_party_entries_skip_launchers_and_bytecode(
        self, builder: ModuleType, tmp_path: Path
    ) -> None:
        target = tmp_path / "site"
        for name in (
            "bin/uvicorn",
            "uvicorn/__init__.py",
            "uvicorn/__pycache__/x.cpython-312.pyc",
            "h11/y.pyc",
            "click/core.py",
        ):
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            (target / name).write_bytes(b"")
        assert [n for n, _ in builder.third_party_entries(target)] == [
            "click/core.py",
            "uvicorn/__init__.py",
        ]

    @pytest.mark.parametrize(
        "clash", ["draftsmith/__init__.py", "lambda_handler.py", "draftsmith/web/x.py"]
    )
    def test_r71_a_shadowing_dependency_stops_the_build(
        self, builder: ModuleType, clash: str
    ) -> None:
        with pytest.raises(builder.BuildError):
            builder.check_no_collision(
                ["lambda_handler.py", "draftsmith/__init__.py"], ["boto3/x.py", clash]
            )
        builder.check_no_collision(["lambda_handler.py", "draftsmith/__init__.py"], ["boto3/x.py"])

    def test_r71_the_archive_is_deterministic(
        self, builder: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        entries = builder.package_entries(source / "draftsmith")
        first = tmp_path / "one.zip"
        second = tmp_path / "two.zip"
        assert builder.write_archive(entries, first) == len(entries)
        assert builder.write_archive(list(reversed(entries)), second) == len(entries)
        assert first.read_bytes() == second.read_bytes()
        with zipfile.ZipFile(first) as archive:
            infos = archive.infolist()
            assert [i.filename for i in infos] == sorted(i.filename for i in infos)
            for info in infos:
                assert info.date_time == (1980, 1, 1, 0, 0, 0)
                assert info.external_attr >> 16 == 0o100644
                assert info.compress_type == zipfile.ZIP_DEFLATED
                assert not info.is_dir()

    def test_r71_a_built_sample_passes_the_verifiers_static_rules(
        self, builder: ModuleType, verifier: ModuleType, tmp_path: Path, source: Path
    ) -> None:
        entry = tmp_path / "lambda_handler.py"
        entry.write_bytes(b"")
        site = tmp_path / "site"
        (site / "botocore").mkdir(parents=True)
        (site / "botocore/cacert.pem").write_text(CA_BUNDLE, encoding="ascii")
        entries = [
            ("lambda_handler.py", entry),
            *builder.package_entries(source / "draftsmith"),
            *builder.third_party_entries(site),
        ]
        output = tmp_path / "built.zip"
        builder.write_archive(entries, output)
        assert verifier.static_violations(output, source) == []


class TestBuildR71:
    """``build()`` itself, with pip replaced by a stand-in that "installs"
    whatever a test says. The real install needs PyPI and runs in CI; what
    the function does around it — which command it runs, what it refuses,
    what it writes — is decided here."""

    INSTALLED: ClassVar[dict[str, bytes]] = {
        "botocore/__init__.py": b"",
        "botocore/cacert.pem": CA_BUNDLE.encode("ascii"),
        "mangum/__init__.py": b"",
        "mangum/__pycache__/__init__.cpython-312.pyc": b"\x00",
        "bin/uvicorn": b"#!/usr/bin/python\n",
    }

    @pytest.fixture()
    def pip(self, builder: ModuleType, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
        state: dict[str, Any] = {"returncode": 0, "files": dict(self.INSTALLED), "commands": []}

        def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            state["commands"].append(list(command))
            target = Path(command[command.index("--target") + 1])
            if state["returncode"] == 0:
                for name, data in state["files"].items():
                    (target / name).parent.mkdir(parents=True, exist_ok=True)
                    (target / name).write_bytes(data)
            return subprocess.CompletedProcess(command, state["returncode"])

        monkeypatch.setattr(builder.subprocess, "run", run)
        return state

    def test_r71_build_installs_from_the_lock_and_writes_a_verifiable_archive(
        self, builder: ModuleType, verifier: ModuleType, tmp_path: Path, pip: dict[str, Any]
    ) -> None:
        output = tmp_path / "out" / "draftsmith-lambda.zip"
        count = builder.build(output)
        (command,) = pip["commands"]
        target = Path(command[command.index("--target") + 1])
        assert command == builder.pip_install_command(LOCK, target)
        assert not target.exists(), "the scratch install directory is removed"
        with zipfile.ZipFile(output) as archive:
            names = archive.namelist()
            entry = archive.read("lambda_handler.py")
        assert count == len(names)
        assert entry == (HOSTING_DIR / "lambda_handler.py").read_bytes()
        assert {"botocore/__init__.py", "botocore/cacert.pem", "mangum/__init__.py"} <= set(names)
        assert not [name for name in names if name.startswith("bin/") or name.endswith(".pyc")]
        assert verifier.static_violations(output, REPO_ROOT) == []

    def test_r71_a_failed_install_stops_the_build_and_writes_nothing(
        self, builder: ModuleType, tmp_path: Path, pip: dict[str, Any]
    ) -> None:
        pip["returncode"] = 1
        output = tmp_path / "draftsmith-lambda.zip"
        with pytest.raises(builder.BuildError):
            builder.build(output)
        assert not output.exists()

    @pytest.mark.parametrize("shadow", ["draftsmith/extra.py", "lambda_handler.py"])
    def test_r71_a_dependency_that_shadows_the_package_stops_the_build(
        self, builder: ModuleType, tmp_path: Path, pip: dict[str, Any], shadow: str
    ) -> None:
        pip["files"][shadow] = b"SHADOW = True\n"
        output = tmp_path / "draftsmith-lambda.zip"
        with pytest.raises(builder.BuildError):
            builder.build(output)
        assert not output.exists()

    def test_r71_the_script_exits_1_when_the_build_fails_and_0_when_it_wrote_the_archive(
        self,
        builder: ModuleType,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        pip: dict[str, Any],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        output = tmp_path / "dist" / "draftsmith-lambda.zip"
        monkeypatch.setattr(builder, "OUTPUT", output)
        monkeypatch.setattr(builder, "REPO_ROOT", tmp_path)
        original = builder.build
        monkeypatch.setattr(builder, "build", lambda: original(output))
        pip["returncode"] = 1
        assert builder.main() == 1
        assert "pip install from the lock failed" in capsys.readouterr().err
        assert not output.exists()
        pip["returncode"] = 0
        assert builder.main() == 0
        assert output.is_file() and "dist/draftsmith-lambda.zip" in capsys.readouterr().out


def test_r72_ca_bundle_rule_on_a_bundle_read_from_bytes() -> None:
    """The test vectors above are well-formed: a failure is the rule's, not the sample's."""
    body = "".join(CERTIFICATE.splitlines()[1:3])
    assert base64.b64decode(body, validate=True)
    assert io.BytesIO(CA_BUNDLE.encode("ascii")).read().isascii()
