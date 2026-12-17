"""Keeps the browser tree honest from inside the offline suite.

`tests_browser/` needs Playwright and a browser, so it cannot run here: this
suite must pass with only the `dev` extra installed. That separation is also
the risk — a tree that runs in its own CI job can be emptied, narrowed or
dropped from the workflow without anything in `tests/` going red. These tests
are the seam: they read the tree and the workflow as text and fail when either
stops meaning "every browser test runs on every pull request".

One residual gap is stated rather than hidden: deleting the CI job *and* this
file in the same change removes the guard along with what it guards.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BROWSER_TREE = REPO_ROOT / "tests_browser"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
STYLESHEET = REPO_ROOT / "draftsmith" / "web" / "static" / "styles.css"

#: Ways a test can be switched off. None may appear in the browser tree.
ESCAPE_HATCHES = {"skip", "skipif", "xfail", "importorskip"}


def browser_modules() -> list[Path]:
    return sorted(BROWSER_TREE.glob("test_*.py"))


def defined_tests(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    ]


def job_block(name: str) -> str:
    """The text of one job in the workflow, by its two-space-indented key."""
    text = WORKFLOW.read_text(encoding="utf-8")
    match = re.search(rf"^  {name}:\n(?P<body>(?:^(?:    .*|\s*)\n?)+)", text, flags=re.MULTILINE)
    assert match, f"the workflow has no `{name}` job"
    return match["body"]


def pytest_lines(block: str) -> list[str]:
    return [line.strip() for line in block.splitlines() if "pytest" in line and "run" in line]


class TestTheTreeExists:
    def test_it_has_test_modules(self) -> None:
        assert browser_modules(), "tests_browser/ has no test modules"

    def test_it_defines_at_least_as_many_tests_as_its_own_floor_allows(self) -> None:
        defined = sum(len(defined_tests(path)) for path in browser_modules())
        conftest = (BROWSER_TREE / "conftest.py").read_text(encoding="utf-8")
        floor = re.search(r"^COLLECTION_FLOOR = (\d+)$", conftest, flags=re.MULTILINE)
        assert floor, "tests_browser/conftest.py declares a COLLECTION_FLOOR"
        assert int(floor[1]) >= 10, "the floor is not a real floor"
        # Parametrization only adds cases, so definitions cannot exceed the floor
        # by much; a floor far above the definitions would be unreachable.
        assert defined >= 10
        assert int(floor[1]) >= defined

    def test_its_conftest_turns_a_skip_into_a_failure(self) -> None:
        conftest = (BROWSER_TREE / "conftest.py").read_text(encoding="utf-8")
        assert "pytest_runtest_makereport" in conftest
        assert 'report.outcome = "failed"' in conftest

    def test_it_uses_no_escape_hatch(self) -> None:
        """Checked on the syntax tree: the modules discuss skipping in prose."""
        used: list[str] = []
        for path in [*browser_modules(), BROWSER_TREE / "conftest.py"]:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr in ESCAPE_HATCHES:
                    used.append(f"{path.name}: .{node.attr}")
                if isinstance(node, ast.Name) and node.id in ESCAPE_HATCHES:
                    used.append(f"{path.name}: {node.id}")
        assert used == []

    def test_this_scan_can_see_an_escape_hatch(self) -> None:
        """The scan above, pointed at code that has one, must find it."""
        sample = "import pytest\n@pytest.mark.skipif(True, reason='x')\ndef test_a(): ...\n"
        tree = ast.parse(sample)
        found = [n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)]
        assert "skipif" in found


class TestTheWorkflowRunsIt:
    def test_a_browser_job_runs_the_whole_tree(self) -> None:
        lines = pytest_lines(job_block("browser"))
        assert lines, "the browser job never invokes pytest"
        assert any(re.search(r"pytest tests_browser\s*$", line) for line in lines), lines

    def test_the_browser_job_narrows_nothing(self) -> None:
        for line in pytest_lines(job_block("browser")):
            # Only what follows `pytest`: `python -m pytest` has an `-m` of its own.
            arguments = " " + line.split("pytest", 1)[1] + " "
            for flag in (" -m ", " -k ", "--deselect", "--ignore", "--co", "--collect-only"):
                assert flag not in arguments, (flag, line)

    def test_the_narrowing_check_can_see_a_narrowed_run(self) -> None:
        """The check above, given a line that deselects, must object to it."""
        line = "run: python -m pytest tests_browser -m 'not slow'"
        arguments = " " + line.split("pytest", 1)[1] + " "
        assert " -m " in arguments

    def test_the_browser_job_is_blocking(self) -> None:
        assert "continue-on-error" not in job_block("browser")

    def test_the_browser_job_installs_a_browser(self) -> None:
        assert "playwright install" in job_block("browser")

    def test_the_offline_job_does_not_claim_the_browser_tree(self) -> None:
        """If the matrix job started naming tests_browser it would need
        Playwright, and the pressure to make that pass is a skip."""
        assert "tests_browser" not in job_block("test")

    def test_the_default_pytest_run_stays_on_the_offline_tree(self) -> None:
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert 'testpaths = ["tests"]' in pyproject


class TestTheStylesheetRule:
    """A constant checked against a constant, and labelled as one: this cannot
    show that the page behaves, only that the rule the behaviour depends on is
    still written down. The behaviour itself is asserted in `tests_browser/`,
    on computed styles. It is here so the offline suite names the root cause
    where the next person to edit the stylesheet will be standing."""

    def test_hidden_is_forced_to_display_none(self) -> None:
        css = re.sub(r"/\*.*?\*/", "", STYLESHEET.read_text(encoding="utf-8"), flags=re.DOTALL)
        rule = re.search(r"\[hidden\]\s*\{([^}]*)\}", css)
        assert rule, "styles.css has no [hidden] rule"
        assert re.search(r"display:\s*none\s*!important", rule[1])

    def test_the_rule_is_needed(self) -> None:
        """Its premise: some author rule sets `display`, which is what beats the
        browser's built-in `[hidden]` rule. If none did, the rule above would be
        dead weight and this file's explanation would be wrong."""
        css = re.sub(r"/\*.*?\*/", "", STYLESHEET.read_text(encoding="utf-8"), flags=re.DOTALL)
        without_hidden = re.sub(r"\[hidden\]\s*\{[^}]*\}", "", css)
        assert re.search(r"display:\s*(flex|block|grid)", without_hidden)
