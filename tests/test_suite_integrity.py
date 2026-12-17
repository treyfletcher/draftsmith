"""Guards against the suite quietly testing less than it appears to.

`tests/test_r27_r30_terraform.py` used to gate its whole module on
``pytest.importorskip("hcl2")`` while ``python-hcl2`` was absent from the
``dev`` extra CI installs — so in CI that module collected **zero** tests and
reported one anonymous "SKIPPED [1]" line, which ``-q`` does not even print.
148 tests, including the R29 HCL-containment property, vanished from the run
with no signal in the totals, and the run still went green (S24).

Fixed in review at the root: ``python-hcl2`` is a declared ``dev`` dependency
and the module imports it outright, so a missing parser is now a loud
collection error. These tests keep the failure mode from coming back — the
suite must not silently shrink again, whatever the next optional import is.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

#: Modules whose whole content hides behind an optional third-party import.
#: Empty by design: a module-level gate is what made S24 possible. Adding an
#: entry here is a deliberate, reviewed decision, and the canary below then
#: covers it.
GATED_MODULES: dict[str, str] = {}

#: Suites that must always contribute tests, with the floor they may not fall
#: below. A dependency that vanishes from the environment now fails loudly here
#: instead of quietly subtracting from the totals.
REQUIRED_SUITES = {
    "tests/test_r27_r30_terraform.py": 100,
    "tests/test_r31_bundle.py": 20,
    "tests/test_r26_escaping.py": 100,
}


def count_test_functions(path: Path) -> int:
    """How many ``test_*`` functions the file defines, parametrization aside."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return sum(
        1
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and node.name.startswith("test_")
    )


def collected_count(relative: str) -> int:
    """How many tests pytest actually collects from ``relative``."""
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", relative, "--collect-only", "-q", "--no-header"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    for line in completed.stdout.splitlines():
        if line.startswith(f"{relative}: "):
            return int(line.split(": ")[1])
    return 0


def test_any_module_gated_on_an_optional_import_is_actually_running() -> None:
    """If a gate is ever reintroduced deliberately, it must still be running
    wherever its dependency is installed — and the loss must be visible when it
    is not. Loops rather than parametrizes so an empty registry (the healthy
    state) does not surface as a confusing empty-parameter-set skip."""
    for relative, requirement in sorted(GATED_MODULES.items()):
        path = REPO_ROOT / relative
        defined = count_test_functions(path)
        assert defined > 0, relative
        try:
            __import__(requirement)
        except ImportError:  # pragma: no cover - only when a gate is reintroduced
            pytest.fail(
                f"{requirement} is not installed, so ALL of {relative} is skipped: "
                f"{defined} test functions are not running (S24)"
            )
        collected = collected_count(relative)
        assert collected >= defined, (
            f"{relative} defines {defined} test functions but pytest collected "
            f"{collected}: the module is being skipped or failing to import"
        )


@pytest.mark.parametrize(("relative", "floor"), sorted(REQUIRED_SUITES.items()))
def test_a_required_suite_actually_collects_its_tests(relative: str, floor: int) -> None:
    """S24's regression guard: these suites must never collect zero (or near
    zero) because an import went missing. No skip branch — that was the bug."""
    collected = collected_count(relative)
    assert collected >= floor, (
        f"{relative} collected {collected} tests, below its floor of {floor}: "
        f"a dependency is missing or the module is being skipped, and the run "
        f"would otherwise report green while testing less (S24)"
    )


def test_the_hcl_parser_is_a_declared_dependency_not_an_optional_one() -> None:
    """The root-cause fix, pinned: CI installs `.[dev]`, so the parser that the
    R29 containment tests need must be declared there."""
    import tomllib

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dev = pyproject["project"]["optional-dependencies"]["dev"]
    assert any(spec.replace("_", "-").startswith("python-hcl2") for spec in dev), dev
    __import__("hcl2")  # importable in any environment that installed `.[dev]`


def calls_importorskip_at_import_time(source: str) -> bool:
    """True when importing the module would execute an ``importorskip`` call.

    Read from the syntax tree, not the text. The previous line scan matched the
    word anywhere on an unindented line, so it could not tell a call from a
    mention: a module that listed "importorskip" among the things it forbids
    was reported as gating itself on one. Function bodies are not descended
    into — a call there is a per-test skip and stays visible in the totals —
    but class bodies are, because they run at import.
    """

    def executed_at_import(node: ast.AST) -> bool:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            return False
        if isinstance(node, ast.Call):
            target = node.func
            name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
            if name == "importorskip":
                return True
        return any(executed_at_import(child) for child in ast.iter_child_nodes(node))

    return any(executed_at_import(statement) for statement in ast.parse(source).body)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('import pytest\nhcl2 = pytest.importorskip("hcl2")\n', True),
        ('from pytest import importorskip\nhcl2 = importorskip("hcl2")\n', True),
        ('import pytest\nclass T:\n    hcl2 = pytest.importorskip("hcl2")\n', True),
        ('import pytest\nif True:\n    pytest.importorskip("hcl2")\n', True),
        ('import pytest\ndef test_a():\n    pytest.importorskip("hcl2")\n', False),
        ('FORBIDDEN = {"skip", "importorskip"}\n', False),
        ('"""This module never uses importorskip."""\nX = 1  # importorskip\n', False),
    ],
)
def test_the_importorskip_scan_tells_a_call_from_a_mention(source: str, expected: bool) -> None:
    """Both arms: it must still catch every import-time call, which is the
    failure it exists for, and it must not report a string or a comment."""
    assert calls_importorskip_at_import_time(source) is expected


def test_no_other_test_module_hides_behind_an_optional_import() -> None:
    """If a future module adds a module-level ``importorskip``, it must be
    registered above so the canary covers it too."""
    unregistered: list[str] = []
    for path in sorted((REPO_ROOT / "tests").rglob("test_*.py")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative in GATED_MODULES or path.name == Path(__file__).name:
            continue
        if calls_importorskip_at_import_time(path.read_text(encoding="utf-8")):
            unregistered.append(relative)
    assert unregistered == [], (
        f"these modules gate themselves on an optional import without a canary: "
        f"{unregistered}"
    )
