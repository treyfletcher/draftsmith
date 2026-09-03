"""T14: the shipped documentation, checked against the repository.

Docs rot silently, and these particular docs make security claims (a
least-privilege IAM policy) and factual claims (test counts, a defect list) that
a reader will act on. So the policy is parsed and asserted as a policy, the
README's quickstart is *run*, and the case study's numbers are recomputed from
the repo.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import ClassVar

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
README = REPO_ROOT / "README.md"
CASE_STUDY = REPO_ROOT / "docs" / "CASE-STUDY.md"
IAM_POLICY = REPO_ROOT / "docs" / "iam-policy-bedrock.json"
SPEC = REPO_ROOT / "docs" / "specs" / "draftsmith-v1.md"


def open_bug_markers() -> set[str]:
    """Bug ids named by a live ``xfail`` marker anywhere in the suite.

    An open defect in this project is a strict ``xfail`` naming it, so this is
    the repo's own answer to "are there known bugs?" — and the case study's
    closing claim is checked against it rather than asserted by hand.

    The names are pulled out of the ``xfail`` calls themselves, via the AST,
    not out of the file text. A file-wide text scan cannot tell a live marker
    from the docstring of a de-xfailed test that says which bug it now pins —
    and those docstrings are exactly what a fix leaves behind, so a text scan
    reports every fixed bug as open forever.
    """
    found: set[str] = set()
    for path in sorted((REPO_ROOT / "tests").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "xfail" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            target = node.func
            if not (isinstance(target, ast.Attribute) and target.attr == "xfail"):
                continue
            for text in ast.walk(node):
                if isinstance(text, ast.Constant) and isinstance(text.value, str):
                    found.update(re.findall(r"BUG-\d+", text.value))
    return found


def collected_test_count() -> int:
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "--no-header"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=600,
    )
    match = re.search(r"^(\d+)/?\d* tests? collected", completed.stdout, re.MULTILINE)
    if match:
        return int(match.group(1))
    total = 0
    for line in completed.stdout.splitlines():
        found = re.match(r"^\S+\.py: (\d+)$", line)
        if found:
            total += int(found.group(1))
    assert total, completed.stdout[-2000:]
    return total


class TestIamPolicy:
    @pytest.fixture(scope="class")
    def policy(self) -> dict:
        return json.loads(IAM_POLICY.read_text(encoding="utf-8"))

    def test_t14_the_policy_is_valid_json(self, policy: dict) -> None:
        assert isinstance(policy, dict)

    def test_t14_it_is_pure_json_with_no_comment_keys(self, policy: dict) -> None:
        """A-k13: IAM rejects unrecognized top-level elements, so a
        self-documenting `_comment` would make the file unusable when pasted."""
        assert set(policy) == {"Version", "Statement"}
        for statement in policy["Statement"]:
            assert set(statement) <= {"Sid", "Effect", "Action", "Resource", "Condition"}

    def test_t14_the_policy_version_is_the_current_one(self, policy: dict) -> None:
        assert policy["Version"] == "2012-10-17"

    def test_t14_every_statement_allows_rather_than_denies(self, policy: dict) -> None:
        assert policy["Statement"]
        for statement in policy["Statement"]:
            assert statement["Effect"] == "Allow"

    def test_t14_it_grants_only_bedrock_invoke_model(self, policy: dict) -> None:
        """The adapter's entire API surface is `converse`, which is authorized
        by `bedrock:InvokeModel`. Anything else is over-granting."""
        actions: list[str] = []
        for statement in policy["Statement"]:
            action = statement["Action"]
            actions.extend([action] if isinstance(action, str) else action)
        assert actions == ["bedrock:InvokeModel"], actions

    def test_t14_no_action_is_a_wildcard(self, policy: dict) -> None:
        for statement in policy["Statement"]:
            action = statement["Action"]
            for entry in [action] if isinstance(action, str) else action:
                assert "*" not in entry, entry

    def test_t14_the_resource_is_scoped_not_a_wildcard(self, policy: dict) -> None:
        for statement in policy["Statement"]:
            resource = statement["Resource"]
            for entry in [resource] if isinstance(resource, str) else resource:
                assert entry != "*", "a wildcard resource defeats the point of the policy"
                assert not entry.endswith(":*")
                assert entry.startswith("arn:aws:bedrock:")
                assert "foundation-model/" in entry
                assert not entry.endswith("foundation-model/*"), (
                    "the README explicitly warns against widening to this"
                )

    def test_t14_the_readme_documents_how_to_scope_the_policy(self) -> None:
        """A-k13 puts the guidance in the README because it cannot live in the
        JSON; check it is actually there."""
        readme = README.read_text(encoding="utf-8")
        assert "iam-policy-bedrock.json" in readme
        assert "foundation-model/*" in readme
        assert "inference-profile" in readme

    def test_t14_the_policy_names_the_model_the_readme_uses(self) -> None:
        readme = README.read_text(encoding="utf-8")
        policy_text = IAM_POLICY.read_text(encoding="utf-8")
        model = "anthropic.claude-3-5-sonnet-20241022-v2:0"
        assert model in policy_text
        assert model in readme, "the example policy and the example command must agree"


class TestReadmeQuickstart:
    """The no-key quickstart, executed rather than eyeballed."""

    @staticmethod
    def bash_blocks(text: str) -> list[str]:
        return re.findall(r"```bash\n(.*?)```", text, re.DOTALL)

    def test_t14_the_quickstart_block_is_the_documented_two_commands(self) -> None:
        block = self.bash_blocks(README.read_text(encoding="utf-8"))[0]
        lines = [line.strip() for line in block.strip().splitlines() if line.strip()]
        assert len(lines) == 2, lines
        assert "pip install -e ." in lines[0]
        assert '".[' not in lines[0], "the quickstart must need no optional extra"
        assert lines[1].endswith("-m draftsmith.web")

    def test_t14_the_base_install_needs_no_provider_sdk(self) -> None:
        """`pip install -e .` — the quickstart's first line — must not pull in
        boto3 or anthropic, or the "no keys, no account" promise is hollow."""
        config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        required = config["project"]["dependencies"]
        joined = " ".join(required)
        assert "boto3" not in joined
        assert "anthropic" not in joined
        extras = config["project"]["optional-dependencies"]
        assert any("boto3" in item for item in extras["aws"])
        assert any("anthropic" in item for item in extras["anthropic"])

    def test_t14_python_hcl2_is_declared_in_the_dev_extra(self) -> None:
        """The S24 fix: CI installs `.[dev]`, so the 148 Terraform tests only
        run if the parser is declared there."""
        config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        dev = " ".join(config["project"]["optional-dependencies"]["dev"])
        assert "python-hcl2" in dev

    def test_t14_the_quickstart_actually_serves_on_loopback(self) -> None:
        """Run the second command as written: it must start, announce loopback,
        and never ask for a credential."""
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("AWS_", "DRAFTSMITH_", "ANTHROPIC_"))
        }
        process = subprocess.Popen(
            [sys.executable, "-m", "draftsmith.web"],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 30
            banner = ""
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    break
                line = process.stderr.readline() if process.stderr else ""
                banner += line
                if "127.0.0.1" in line:
                    break
                if not line:
                    time.sleep(0.05)
            assert process.poll() is None, (
                f"the quickstart exited instead of serving:\n{banner}"
            )
            assert "127.0.0.1:8000" in banner, banner
            assert "localhost only" in banner, banner
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:  # pragma: no cover - defensive
                process.kill()
                process.wait(timeout=15)

    def test_t14_the_documented_fail_fast_line_is_produced_verbatim(self) -> None:
        """The README shows the exact stderr line and exit code; both must be
        what the entry point really prints."""
        readme = README.read_text(encoding="utf-8")
        documented = next(
            line
            for line in readme.splitlines()
            if line.startswith("draftsmith: DRAFTSMITH_PROVIDER=bedrock")
        )
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("AWS_", "DRAFTSMITH_", "ANTHROPIC_"))
        }
        env.update({"DRAFTSMITH_PROVIDER": "bedrock", "DRAFTSMITH_MODEL": "some-model"})
        result = subprocess.run(
            [sys.executable, "-m", "draftsmith.web"],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 2, "the README documents `echo $?` as 2"
        assert result.stderr.strip() == documented.strip(), (
            f"README says:\n{documented!r}\nactual:\n{result.stderr.strip()!r}"
        )

    def test_t14_the_uvicorn_factory_target_exists(self) -> None:
        readme = README.read_text(encoding="utf-8")
        assert "draftsmith.web.provider:create_app_from_env" in readme
        from draftsmith.web.provider import create_app_from_env

        assert callable(create_app_from_env)
        assert "--host 127.0.0.1" in readme, "the documented invocation must stay loopback"

    def test_t14_the_readme_states_the_localhost_only_posture(self) -> None:
        readme = README.read_text(encoding="utf-8")
        assert "no authentication" in readme
        assert "never be exposed" in readme

    def test_t14_the_documented_configuration_table_matches_the_code(self) -> None:
        from draftsmith.web.provider import MODEL_ENV, PROVIDER_ENV, PROVIDERS, REGION_ENV

        readme = README.read_text(encoding="utf-8")
        for name in (PROVIDER_ENV, MODEL_ENV, REGION_ENV):
            assert name in readme
        for provider in PROVIDERS:
            assert f"`{provider}`" in readme

    def test_t14_the_readme_claims_only_variables_the_code_reads(self) -> None:
        readme = README.read_text(encoding="utf-8")
        assert "only environment variables draftsmith reads" in readme
        assert "draftsmith/web/provider.py" in readme


class TestCaseStudyClaims:
    @pytest.fixture(scope="class")
    def text(self) -> str:
        return CASE_STUDY.read_text(encoding="utf-8")

    @staticmethod
    def defect_rows(text: str) -> list[str]:
        rows: list[str] = []
        inside = False
        for line in text.splitlines():
            if line.startswith("| Found by | Defect |"):
                inside = True
                continue
            if inside:
                if not line.startswith("|"):
                    break
                if not line.startswith("|---"):
                    rows.append(line)
        return rows

    #: Number words the defect count may be spelled with, so the test derives
    #: the figure from the document instead of hard-coding this increment's
    #: total — which is what made this test need editing when the count moved.
    NUMBER_WORDS: ClassVar[dict[str, int]] = {
        "Ten": 10,
        "Eleven": 11,
        "Twelve": 12,
        "Thirteen": 13,
        "Fourteen": 14,
        "Fifteen": 15,
        "Sixteen": 16,
        "Seventeen": 17,
        "Eighteen": 18,
        "Nineteen": 19,
        "Twenty": 20,
    }

    def test_t14_the_defect_table_row_count_matches_the_stated_figure(self, text: str) -> None:
        """The table, the prose figure and the "By the numbers" figure agree.

        All three are read out of the document, so adding a defect row is a
        one-place edit and a *disagreement* is what fails — the property worth
        pinning. Pinning the literal 12 meant the assertion had to be edited
        every time the number it claimed to protect changed.
        """
        rows = self.defect_rows(text)
        prose = re.search(r"^(\w+) real defects were found", text, re.MULTILINE)
        assert prose, "the defect-count sentence is not where it was"
        stated = self.NUMBER_WORDS.get(prose.group(1))
        assert stated is not None, f"unrecognized number word: {prose.group(1)}"
        assert len(rows) == stated, f"prose says {stated}, table has {len(rows)}"
        numbers = re.search(r"(\d+)\s*\npre-merge defects|(\d+) pre-merge defects", text)
        assert numbers, "the 'By the numbers' defect figure is not where it was"
        assert int(numbers.group(1) or numbers.group(2)) == stated

    def test_t14_every_defect_row_names_who_found_it(self, text: str) -> None:
        for row in self.defect_rows(text):
            found_by = row.split("|")[1].strip()
            assert re.fullmatch(r"(Tester|Reviewer) \(\d\)", found_by), found_by

    def test_t14_the_defect_list_matches_the_test_reports(self, text: str) -> None:
        """Spot-check that the two headline defects really are in my reports."""
        reports = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted((REPO_ROOT / "docs" / "test-reports").glob("*.md"))
        )
        assert "148 tests silently skipped" in text
        assert "148" in reports and "silently" in reports.lower()
        assert "count.index" in text
        assert "count.index" in reports

    def test_t14_every_acceptance_criterion_is_cited_by_a_test(self, text: str) -> None:
        """"Covering all 15 acceptance criteria" is a claim, so it is checked.

        Every AC in the spec must be named somewhere in the suite, which is how
        a reader traces a criterion to the tests that hold it. Three of them
        (AC10, AC11, AC15) were covered in substance but cited nowhere, so the
        claim was true and unverifiable at the same time — the exact failure
        mode this document's own closing section is about.
        """
        spec = SPEC.read_text(encoding="utf-8")
        criteria = set(re.findall(r"\bAC\d+\b", spec))
        cited: set[str] = set()
        for path in sorted((REPO_ROOT / "tests").rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            # Case-insensitive: the suite's convention cites a criterion both
            # in prose ("AC10") and in a test name ("test_ac14_...").
            found = re.findall(r"(?:^|[^A-Za-z0-9])(ac\d+)(?![0-9])", source, re.I)
            cited.update(name.upper() for name in found)
        uncited = sorted(criteria - cited, key=lambda name: int(name[2:]))
        assert not uncited, f"acceptance criteria no test names: {uncited}"

    def test_t14_the_acceptance_criteria_count_is_right(self, text: str) -> None:
        spec = SPEC.read_text(encoding="utf-8")
        criteria = re.findall(r"^- (AC\d+)", spec, re.MULTILINE)
        assert len(criteria) == 15
        assert "all 15 acceptance criteria" in text

    def test_t14_the_concurrency_ruling_is_recorded_as_a_ruling_not_a_defect(
        self, text: str
    ) -> None:
        """It was my S26; the case study should not inflate the defect count
        with it, and it does not."""
        assert "one ruling rather than a bug" in text
        for row in self.defect_rows(text):
            assert "lost update" not in row and "per-session lock" not in row

    def test_t14_the_stated_test_count_matches_the_repository(self, text: str) -> None:
        match = re.search(r"\*\*([\d,]+) tests, running offline", text)
        assert match, "the claim is not where it was"
        claimed = int(match.group(1).replace(",", ""))
        actual = collected_test_count()
        assert claimed == actual, f"case study says {claimed}, repo collects {actual}"

    def test_t14_the_zero_known_bugs_claim_holds(self, text: str) -> None:
        assert "0 known bugs at release" in text
        open_bugs = open_bug_markers()
        assert open_bugs == set(), f"xfail markers still name open bugs: {sorted(open_bugs)}"

    def test_t14_the_case_study_credits_the_gates_not_the_app(self, text: str) -> None:
        """A factual claim I can check: 'None were found by running the app.'"""
        assert "None\nwere found by running the app" in text or (
            "None were found by running the app" in text
        )
        for row in self.defect_rows(text):
            assert row.split("|")[1].strip().startswith(("Tester", "Reviewer"))
