"""Cross-cutting: R44 import boundaries (as implemented so far), R45 offline
posture, and the CI credential scrub.

Only the subpackages that exist in this increment (`llm`, `core`) are asserted;
the rules for `stages`/`pricing`/`deliverables`/`adapters`/`web` are written to
apply automatically as those packages land.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from .conftest import CREDENTIAL_ENV_VARS

REPO = Path(__file__).parent.parent
PACKAGE = REPO / "draftsmith"

#: R44: for each subpackage, the draftsmith subpackages it may import.
ALLOWED_IMPORTS: dict[str, set[str]] = {
    "llm": {"llm"},
    "core": {"llm", "core"},
    "stages": {"core", "llm", "stages"},
    "pricing": {"pricing"},
    "deliverables": {"core", "pricing", "deliverables"},
    "adapters": {"llm", "adapters"},
    "web": {"llm", "core", "stages", "pricing", "deliverables", "adapters", "web"},
}

FORBIDDEN_SDKS = {"boto3": "adapters/bedrock.py", "anthropic": "adapters/anthropic.py"}


def python_modules() -> list[Path]:
    return sorted(p for p in PACKAGE.rglob("*.py") if "__pycache__" not in p.parts)


def subpackage_of(path: Path) -> str:
    relative = path.relative_to(PACKAGE)
    return relative.parts[0] if len(relative.parts) > 1 else ""


def imported_draftsmith_modules(path: Path) -> set[str]:
    """Every `draftsmith.<x>` module name imported by this file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith(
            "draftsmith"
        ):
            found.add(node.module)
        elif isinstance(node, ast.Import):
            found.update(a.name for a in node.names if a.name.startswith("draftsmith"))
    return found


def imported_top_level(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module.split(".")[0])
    return found


class TestModuleInventory:
    def test_walker_sees_the_increment_1a_modules(self) -> None:
        names = {str(p.relative_to(PACKAGE)) for p in python_modules()}
        assert {
            "__init__.py",
            "llm/client.py",
            "llm/structured.py",
            "llm/fixture.py",
            "core/errors.py",
        } <= names


class TestImportBoundariesR44:
    @pytest.mark.parametrize("module_path", python_modules(), ids=lambda p: str(p.name))
    def test_r44_subpackage_import_rules(self, module_path: Path) -> None:
        package = subpackage_of(module_path)
        if not package:
            return  # top-level draftsmith/__init__.py
        allowed = ALLOWED_IMPORTS.get(package)
        assert allowed is not None, f"unknown subpackage {package!r}: extend ALLOWED_IMPORTS"
        for imported in imported_draftsmith_modules(module_path):
            parts = imported.split(".")
            if len(parts) < 2:
                continue  # `import draftsmith` itself
            assert parts[1] in allowed, (
                f"{module_path.relative_to(REPO)} imports {imported}, "
                f"but {package} may only import {sorted(allowed)}"
            )

    def test_r44_llm_imports_no_other_draftsmith_subpackage(self) -> None:
        """The pinned rule that A-d1 preserves by defining StageError inside
        llm/structured.py (see report note S4)."""
        for module_path in python_modules():
            if subpackage_of(module_path) != "llm":
                continue
            for imported in imported_draftsmith_modules(module_path):
                assert imported.split(".")[1] == "llm", imported

    def test_r44_nothing_imports_web(self) -> None:
        for module_path in python_modules():
            if subpackage_of(module_path) == "web":
                continue
            assert all(
                not imported.startswith("draftsmith.web")
                for imported in imported_draftsmith_modules(module_path)
            )

    def test_r44_nothing_but_web_imports_adapters(self) -> None:
        for module_path in python_modules():
            if subpackage_of(module_path) in ("web", "adapters"):
                continue
            assert all(
                not imported.startswith("draftsmith.adapters")
                for imported in imported_draftsmith_modules(module_path)
            )

    @pytest.mark.parametrize(("sdk", "home"), sorted(FORBIDDEN_SDKS.items()))
    def test_r44_provider_sdks_confined_to_their_adapter(self, sdk: str, home: str) -> None:
        for module_path in python_modules():
            relative = str(module_path.relative_to(PACKAGE))
            if relative == home:
                continue
            assert sdk not in imported_top_level(module_path), (
                f"{relative} imports {sdk}, which belongs only in {home}"
            )

    def test_r44_llm_depends_only_on_stdlib_and_pydantic(self) -> None:
        stdlib = {"__future__", "typing", "json", "re", "collections", "abc", "dataclasses"}
        for module_path in python_modules():
            if subpackage_of(module_path) != "llm":
                continue
            external = imported_top_level(module_path) - stdlib - {"draftsmith", "pydantic"}
            assert not external, f"{module_path.name} imports {external}"


class TestOfflinePosture:
    def test_r45_credentials_are_unset_during_the_suite(self) -> None:
        present = [var for var in CREDENTIAL_ENV_VARS if var in os.environ]
        assert present == [], f"credential env vars leaked into the run: {present}"

    @pytest.mark.parametrize("sdk", sorted(FORBIDDEN_SDKS))
    def test_r45_suite_runs_without_the_optional_sdks(self, sdk: str) -> None:
        """Not a requirement that they be absent — but if they are absent the
        suite must still pass, which this run demonstrates."""
        if importlib.util.find_spec(sdk) is not None:
            pytest.skip(f"{sdk} is installed in this environment")
        assert importlib.util.find_spec(sdk) is None

    def test_r45_importing_the_package_pulls_in_no_sdk_or_socket_client(self) -> None:
        code = (
            "import sys\n"
            "import draftsmith, draftsmith.llm.client, draftsmith.llm.structured\n"
            "import draftsmith.llm.fixture, draftsmith.core.errors\n"
            "leaked = [m for m in sys.modules if m.split('.')[0] in "
            "('boto3', 'botocore', 'anthropic', 'httpx', 'requests', 'urllib3')]\n"
            "print(__import__('json').dumps(sorted(leaked)))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
        )
        assert proc.returncode == 0, proc.stderr
        assert json.loads(proc.stdout) == []

    def test_r45_no_module_opens_a_socket_at_import_time(self) -> None:
        for module_path in python_modules():
            imports = imported_top_level(module_path)
            assert "socket" not in imports
            assert "http" not in imports


class TestCiPosture:
    def workflow(self) -> str:
        path = REPO / ".github" / "workflows" / "ci.yml"
        assert path.is_file(), "CI workflow missing"
        return path.read_text(encoding="utf-8")

    @pytest.mark.parametrize("var", CREDENTIAL_ENV_VARS)
    def test_r45_ci_unsets_every_credential_variable(self, var: str) -> None:
        assert f"-u {var}" in self.workflow(), f"ci.yml does not unset {var}"

    def test_r45_ci_scrub_wraps_the_pytest_invocation(self) -> None:
        content = self.workflow()
        assert "env -u" in content
        assert "pytest" in content

    def test_r18_ci_deselects_the_live_eval_marker(self) -> None:
        assert 'not live_eval' in self.workflow()

    def test_t1_ci_runs_ruff_mypy_and_coverage_on_both_pythons(self) -> None:
        content = self.workflow()
        assert "ruff check" in content
        assert "mypy" in content
        assert "--cov=draftsmith" in content
        assert '"3.11"' in content and '"3.12"' in content

    def test_t1_live_eval_marker_is_registered(self) -> None:
        content = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        assert "live_eval" in content
        assert 'testpaths = ["tests"]' in content

    def test_t1_optional_sdk_extras_declared(self) -> None:
        content = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        assert "boto3" in content and "anthropic" in content
        assert "pydantic" in content
