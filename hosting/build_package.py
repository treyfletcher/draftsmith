"""Build the hosted demo's deployment archive, ``dist/draftsmith-lambda.zip`` (R71).

Run from anywhere; paths are taken from this file's location::

    python hosting/build_package.py

The archive is what the Lambda function runs, and nothing else:

* **Third-party code comes only from the lock** (``hosting/requirements.lock``,
  R70). pip installs it with ``--require-hashes --no-deps
  --only-binary=:all:`` for ``manylinux2014_x86_64``, implementation ``cp``,
  Python 3.12 — the function's own platform, whatever machine runs the build.
  No source distribution is ever built and no dependency is resolved here: a
  requirement missing from the lock, or a file whose hash differs, stops the
  build.
* **draftsmith comes from the working tree**: every file under ``draftsmith/``
  except the two provider adapters and bytecode. Without
  ``adapters/bedrock.py`` and ``adapters/anthropic.py`` there is nothing in
  the archive that could talk to a model (the provider lock's artifact layer).
* **``lambda_handler.py`` sits at the archive root**, so the function's
  handler string is ``lambda_handler.handler``.

Nothing else from the repository goes in, and no bytecode cache from anywhere.
The archive is written deterministically — fixed member order, timestamps and
permissions — so two builds from the same tree and lock are byte-identical.

The build proves nothing about its output. ``hosting/verify_package.py`` checks
the archive independently of this script (R72), and CI runs both (R73).
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Iterable, Iterator
from pathlib import Path, PurePosixPath
from typing import Final

REPO_ROOT: Final = Path(__file__).resolve().parent.parent
LOCK_FILE: Final = REPO_ROOT / "hosting" / "requirements.lock"
ENTRY_MODULE: Final = REPO_ROOT / "hosting" / "lambda_handler.py"
PACKAGE_DIR: Final = REPO_ROOT / "draftsmith"
OUTPUT: Final = REPO_ROOT / "dist" / "draftsmith-lambda.zip"

#: The archive-root name of the entry module (the handler is ``lambda_handler.handler``).
ENTRY_NAME: Final = "lambda_handler.py"

#: Working-tree modules the archive never contains: the provider adapters.
OMITTED_MODULES: Final = frozenset(
    {"draftsmith/adapters/bedrock.py", "draftsmith/adapters/anthropic.py"}
)

#: The function's platform, as pip names it.
PIP_PLATFORM: Final = "manylinux2014_x86_64"
PIP_IMPLEMENTATION: Final = "cp"
PIP_PYTHON_VERSION: Final = "3.12"

#: Directories pip creates under ``--target`` that hold no importable code:
#: console-script launchers whose shebang names the build machine's Python.
SKIPPED_TARGET_DIRS: Final = frozenset({"bin"})

#: Every member's timestamp: the earliest a zip can record.
FIXED_DATE_TIME: Final = (1980, 1, 1, 0, 0, 0)

#: Every member's permissions: a regular file, readable by all.
FILE_MODE: Final = 0o100644


class BuildError(RuntimeError):
    """The archive could not be built as R71 requires."""


def is_bytecode(path: PurePosixPath) -> bool:
    """Whether a relative path is a bytecode cache or a compiled module."""
    return "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}


def pip_install_command(lock: Path, target: Path) -> list[str]:
    """The one pip invocation that brings in third-party code (R71). Pure."""
    return [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-input",
        "--require-hashes",
        "--no-deps",
        "--only-binary=:all:",
        "--platform",
        PIP_PLATFORM,
        "--implementation",
        PIP_IMPLEMENTATION,
        "--python-version",
        PIP_PYTHON_VERSION,
        "--no-compile",
        "--target",
        str(target),
        "--requirement",
        str(lock),
    ]


def package_entries(package_dir: Path) -> list[tuple[str, Path]]:
    """``(archive name, file)`` for every working-tree file that ships.

    Every regular file under ``package_dir`` except bytecode and the two
    omitted adapters, named ``draftsmith/…``.
    """
    entries: list[tuple[str, Path]] = []
    for path in sorted(package_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = PurePosixPath(package_dir.name, *path.relative_to(package_dir).parts)
        if is_bytecode(relative) or str(relative) in OMITTED_MODULES:
            continue
        entries.append((str(relative), path))
    return entries


def third_party_entries(target: Path) -> list[tuple[str, Path]]:
    """``(archive name, file)`` for everything pip installed, minus launchers and bytecode."""
    entries: list[tuple[str, Path]] = []
    for path in sorted(target.rglob("*")):
        if not path.is_file():
            continue
        relative = PurePosixPath(*path.relative_to(target).parts)
        if relative.parts[0] in SKIPPED_TARGET_DIRS or is_bytecode(relative):
            continue
        entries.append((str(relative), path))
    return entries


def check_no_collision(own: Iterable[str], third_party: Iterable[str]) -> None:
    """Refuse a third-party file that would shadow draftsmith or the entry module.

    Raises:
        BuildError: a third-party member is named ``lambda_handler.py`` or
            lives under ``draftsmith/``.
    """
    owned_roots = {PurePosixPath(name).parts[0] for name in own}
    clashes = sorted(name for name in third_party if PurePosixPath(name).parts[0] in owned_roots)
    if clashes:
        raise BuildError(f"third-party files would shadow draftsmith: {clashes[:5]}")


def zip_members(entries: Iterable[tuple[str, Path]]) -> Iterator[tuple[zipfile.ZipInfo, bytes]]:
    """Deterministic zip members, in name order. Pure apart from reading the files."""
    for name, path in sorted(entries):
        info = zipfile.ZipInfo(name, date_time=FIXED_DATE_TIME)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = FILE_MODE << 16
        info.create_system = 3  # Unix, so the permissions above are honoured
        yield info, path.read_bytes()


def write_archive(entries: Iterable[tuple[str, Path]], output: Path) -> int:
    """Write the archive and return how many members it holds."""
    output.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(output, "w") as archive:
        for info, data in zip_members(entries):
            archive.writestr(info, data, compresslevel=9)
            count += 1
    return count


def build(output: Path = OUTPUT) -> int:
    """Install the locked dependencies, assemble the archive, return its member count.

    Raises:
        BuildError: pip failed, or a dependency would shadow draftsmith.
    """
    own = [(ENTRY_NAME, ENTRY_MODULE), *package_entries(PACKAGE_DIR)]
    with tempfile.TemporaryDirectory(prefix="draftsmith-build-") as scratch:
        target = Path(scratch) / "site"
        completed = subprocess.run(pip_install_command(LOCK_FILE, target), check=False)
        if completed.returncode != 0:
            raise BuildError(f"pip install from the lock failed (exit {completed.returncode})")
        third_party = third_party_entries(target)
        check_no_collision((name for name, _ in own), (name for name, _ in third_party))
        return write_archive([*own, *third_party], output)


def main() -> int:
    try:
        count = build()
    except BuildError as exc:
        print(f"build_package: {exc}", file=sys.stderr)
        return 1
    size = OUTPUT.stat().st_size
    print(f"build_package: wrote {OUTPUT.relative_to(REPO_ROOT)} ({count} files, {size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
