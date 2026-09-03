"""Guards against the suite quietly testing less than it appears to.

`tests/test_r27_r30_terraform.py` gates its whole module on
``pytest.importorskip("hcl2")``. ``python-hcl2`` is deliberately absent from
``pyproject.toml``'s ``dev`` extra (A-h9), and CI installs only ``.[dev]`` — so
in CI that module collects **zero** tests and reports a single anonymous
"SKIPPED [1]" line, which ``-q`` does not even print. 148 tests, including
every R27-R30 assertion and the R29 HCL-containment property, vanish from the
run with no signal in the totals.

Nothing here changes that policy: the fix is a one-line dev extra, raised as
S24 for the pm-planner. What these tests do is make the loss *loud* — a skip
whose reason names the file and the count, and a canary that fails outright
when the module is collectable but collects nothing.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

#: Modules whose whole content hides behind an optional third-party import.
GATED_MODULES = {"tests/test_r27_r30_terraform.py": "hcl2"}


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


@pytest.mark.parametrize(("relative", "requirement"), sorted(GATED_MODULES.items()))
def test_a_module_gated_on_an_optional_import_is_actually_running(
    relative: str, requirement: str
) -> None:
    """The canary. When the optional dependency is present this pins that the
    module really collects its tests; when it is absent the skip reason says
    exactly what is being lost, instead of a bare 'SKIPPED [1]'."""
    path = REPO_ROOT / relative
    defined = count_test_functions(path)
    assert defined > 0, relative

    try:
        __import__(requirement)
    except ImportError:
        pytest.skip(
            f"{requirement} is NOT installed, so ALL of {relative} is skipped: "
            f"{defined} test functions (148 parametrized cases) are not running. "
            f"CI installs only '.[dev]', which does not include {requirement} — "
            f"see S24 in docs/test-reports/feature-ds-i4.md. Fix: "
            f"pip install {requirement.replace('_', '-')}"
        )

    collected = collected_count(relative)
    assert collected >= defined, (
        f"{relative} defines {defined} test functions but pytest collected "
        f"{collected}: the module is being skipped or failing to import even "
        f"though {requirement} is available"
    )


def test_the_terraform_suite_is_not_empty_in_this_run() -> None:
    """A second, cheaper canary for the same failure mode, phrased as a fact
    about this run rather than a subprocess collection."""
    hcl2 = pytest.importorskip(
        "hcl2",
        reason=(
            "python-hcl2 absent: the 148 R27-R30 Terraform tests are NOT running "
            "in this session (S24)"
        ),
    )
    assert hcl2 is not None
    assert collected_count("tests/test_r27_r30_terraform.py") > 100


def test_no_other_test_module_hides_behind_an_optional_import() -> None:
    """If a future module adds a module-level ``importorskip``, it must be
    registered above so the canary covers it too."""
    unregistered: list[str] = []
    for path in sorted((REPO_ROOT / "tests").rglob("test_*.py")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative in GATED_MODULES or path.name == Path(__file__).name:
            continue
        source = path.read_text(encoding="utf-8")
        for line in source.splitlines():
            stripped = line.strip()
            # Module level only: an importorskip inside a function is a
            # per-test skip and stays visible in the totals.
            if line.startswith(("import ", "from ")) or not line[:1].strip():
                continue
            if "importorskip" in stripped and not line.startswith(" "):
                unregistered.append(relative)
                break
    assert unregistered == [], (
        f"these modules gate themselves on an optional import without a canary: "
        f"{unregistered}"
    )
