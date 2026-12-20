"""R73 and R80 (b): guards for the ``package`` and ``infra`` CI jobs.

Both jobs are the only place their checks run — the verifier's V7 and the
``terraform test`` runs cannot run here — so a job that is removed, made
non-blocking, narrowed or made unable to fail would leave every check in
``tests/`` green. These guards do more than read the workflow's text: each
job's ``run`` steps are **executed** by ``bash -e`` (GitHub's default shell)
in a scratch directory, with stub ``python`` and ``terraform`` programs on
the PATH that record their arguments and fail on demand. So:

* a comment is not a command (bash ignores it, and so do the guards — the
  hole the increment-6 review closed for the DynamoDB job);
* ``|| true``, ``; exit 0``, ``set +e`` or a step-level ``continue-on-error``
  cannot hide a failure: each recorded command is made to fail in turn and
  the job must fail;
* narrowing by argument (``-filter``, ``-var``, ``-var-file``,
  ``-test-directory``) shows up in the recorded ``terraform test`` call, and
  narrowing by environment (``TF_CLI_ARGS``, ``TF_CLI_ARGS_test``,
  ``TF_VAR_*``, ``PYTEST_ADDOPTS``, a write to ``GITHUB_ENV``) is refused
  wherever it appears in the workflow;
* the ``infra`` job's own counting is run against zero, fewer and enough
  passed runs, no test files and no ``run`` block.

Every guard is a function of the workflow text, run on the real file and on
samples that break it. The residual gap is the usual one: deleting a job and
this file in the same change removes both.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from .hcl_eval import evaluate, read_file, read_root

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
TESTS_DIR = REPO_ROOT / "infra" / "demo" / "tests"


# --- Reading the workflow -------------------------------------------------------------------------


@dataclass
class Step:
    keys: dict[str, str] = field(default_factory=dict)
    mappings: dict[str, dict[str, str]] = field(default_factory=dict)
    run: str | None = None


@dataclass
class Job:
    keys: dict[str, str]
    mappings: dict[str, dict[str, str]]
    steps: list[Step]


def unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def job_text(name: str, workflow: str) -> str | None:
    match = re.search(
        rf"^  {re.escape(name)}:\n(?P<body>(?:^(?:    .*|\s*)\n?)+)", workflow, flags=re.MULTILINE
    )
    return match["body"] if match else None


def parse_job(body: str) -> Job:
    """A two-level reading of one job: its own keys and mappings, and each
    step's keys, ``with``/``env`` mappings and ``run`` script."""
    lines = body.splitlines()
    keys: dict[str, str] = {}
    mappings: dict[str, dict[str, str]] = {}
    steps: list[Step] = []
    index = 0

    def collect_mapping(start: int, indent: int) -> tuple[dict[str, str], int]:
        found: dict[str, str] = {}
        position = start
        while position < len(lines):
            line = lines[position]
            if line.strip() and not line.startswith(" " * indent):
                break
            if line.strip() and not line.strip().startswith("#"):
                name, _, value = line.strip().partition(":")
                found[name.strip()] = unquote(value)
            position += 1
        return found, position

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            index += 1
            continue
        if line.startswith("    ") and not line.startswith("     "):
            name, _, value = stripped.partition(":")
            if name == "steps":
                index += 1
                break
            if value.strip():
                keys[name] = unquote(value)
                index += 1
            else:
                mappings[name], index = collect_mapping(index + 1, 6)
            continue
        index += 1

    step: Step | None = None
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            index += 1
            continue
        if line.startswith("      - "):
            step = Step()
            steps.append(step)
            line = "        " + line[8:]
            stripped = line.strip()
        if step is None or not line.startswith("        "):
            break
        name, _, value = stripped.partition(":")
        value = value.strip()
        if name == "run" and value in {"|", "|-", ">", ">-"}:
            script: list[str] = []
            index += 1
            while index < len(lines) and (
                not lines[index].strip() or lines[index].startswith(" " * 10)
            ):
                script.append(lines[index][10:])
                index += 1
            step.run = "\n".join(script).rstrip("\n") + "\n"
            continue
        if name == "run":
            step.run = unquote(value) + "\n"
        elif value:
            step.keys[name] = unquote(value)
        else:
            step.mappings[name], index = collect_mapping(index + 1, 10)
            continue
        index += 1
    return Job(keys, mappings, steps)


def job(name: str, workflow: str | None = None) -> Job | None:
    text = WORKFLOW.read_text(encoding="utf-8") if workflow is None else workflow
    body = job_text(name, text)
    return None if body is None else parse_job(body)


# --- Running a job's steps against stubs ----------------------------------------------------------

STUB = r"""#!/bin/bash
# Records its arguments; fails when they, joined by spaces, equal $STUB_FAIL.
{
  printf '%s' "$(basename "$0")"
  for argument in "$@"; do printf ' %q' "$argument"; done
  printf '\n'
} >> "$STUB_LOG"
if [ -n "${STUB_FAIL:-}" ] && [ "$*" = "$STUB_FAIL" ]; then exit 1; fi
if [ "$(basename "$0")" = terraform ]; then
  for argument in "$@"; do
    if [ "$argument" = test ]; then
      echo "Success! ${STUB_PASSED:-0} passed, 0 failed."
      exit "${STUB_TEST_EXIT:-0}"
    fi
  done
fi
exit 0
"""


@dataclass
class Outcome:
    passed: bool
    commands: list[list[str]]
    output: str


def run_job(
    steps: list[Step],
    tmp_path: Path,
    *,
    infra: Path | None = None,
    fail: str = "",
    passed: int = 0,
    test_exit: int = 0,
    environment: dict[str, str] | None = None,
) -> Outcome:
    """Run the job's ``run`` steps in order, as GitHub would: a failing step
    fails the job and stops it, unless it is marked ``continue-on-error``."""
    workspace = tmp_path / "workspace"
    stubs = tmp_path / "stubs"
    for directory in (workspace, stubs):
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir()
    (workspace / "infra").symlink_to(infra or REPO_ROOT / "infra")
    for name in ("python", "terraform"):
        stub = stubs / name
        stub.write_text(STUB, encoding="utf-8")
        stub.chmod(0o755)
    log = tmp_path / "commands.log"
    log.write_text("", encoding="utf-8")
    env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "STUB_LOG": str(log),
        "STUB_FAIL": fail,
        "STUB_PASSED": str(passed),
        "STUB_TEST_EXIT": str(test_exit),
        "LANG": "C.UTF-8",
        **(environment or {}),
    }
    output = []
    ok = True
    for number, step in enumerate(steps):
        if step.run is None:
            continue
        script = tmp_path / f"step-{number}.sh"
        script.write_text(step.run, encoding="utf-8")
        completed = subprocess.run(
            ["bash", "-e", str(script)],
            cwd=workspace,
            env={**env, **step.mappings.get("env", {})},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        output.append(completed.stdout + completed.stderr)
        if completed.returncode != 0 and step.keys.get("continue-on-error") != "true":
            ok = False
            break
    commands = [shlex.split(line) for line in log.read_text(encoding="utf-8").splitlines()]
    return Outcome(ok, commands, "".join(output))


def replace_in_job(workflow: str, name: str, old: str, new: str) -> str:
    """``workflow`` with the first ``old`` *in that job* (or, for a change to
    the job's header line, at the header) replaced by ``new``."""
    header = f"\n  {name}:\n"
    if old.startswith(header) or old.startswith(header[1:]):
        assert old in workflow, old
        return workflow.replace(old, new, 1)
    start = workflow.index(header) + 1
    body = job_text(name, workflow)
    assert body is not None and old in body, old
    end = start + len(header) - 1 + len(body)
    return workflow[:start] + workflow[start:end].replace(old, new, 1) + workflow[end:]


# --- Problems common to both jobs -----------------------------------------------------------------

HIDDEN_OPTIONS = re.compile(r"PYTEST_ADDOPTS|TF_CLI_ARGS|TF_VAR_|TF_CLI_CONFIG_FILE|GITHUB_ENV")


def blocking_problems(name: str, current: Job | None) -> list[str]:
    if current is None:
        return [f"there is no `{name}` job"]
    problems = []
    if "continue-on-error" in current.keys:
        problems.append(f"the {name} job has continue-on-error")
    if "if" in current.keys:
        problems.append(f"the {name} job is conditional")
    runner = current.keys.get("runs-on", "")
    if runner not in {"ubuntu-latest", "ubuntu-24.04", "ubuntu-22.04"}:
        problems.append(f"the {name} job runs on {runner!r}, not x86_64 Linux")
    for step in current.steps:
        if "if" in step.keys:
            problems.append(f"a {name} step is conditional: {step.keys.get('name')}")
        if "continue-on-error" in step.keys:
            problems.append(f"a {name} step has continue-on-error: {step.keys.get('name')}")
    return problems


def hidden_option_problems(workflow: str) -> list[str]:
    """Options a run can pick up without a flag on its command line, anywhere
    in the workflow (comments excluded: they set nothing)."""
    found = []
    for line in workflow.splitlines():
        code = line.split("#", 1)[0] if not line.strip().startswith("#") else ""
        found += HIDDEN_OPTIONS.findall(code)
    return sorted(set(found))


# --- The package job (R73) ------------------------------------------------------------------------

PACKAGE_COMMANDS = [
    ["python", "-m", "mypy", "--strict", "hosting/build_package.py", "hosting/verify_package.py"],
    ["python", "hosting/build_package.py"],
    ["python", "hosting/verify_package.py", "dist/draftsmith-lambda.zip"],
]


def package_problems(workflow: str, tmp_path: Path) -> list[str]:
    current = job("package", workflow)
    problems = blocking_problems("package", current)
    if current is None:
        return problems
    setup = [s for s in current.steps if s.keys.get("uses", "").startswith("actions/setup-python@")]
    versions = [s.mappings.get("with", {}).get("python-version") for s in setup]
    if versions != ["3.12"]:
        problems.append(f"the package job's Python is {versions}, not 3.12")
    if not any(s.keys.get("uses", "").startswith("actions/checkout@") for s in current.steps):
        problems.append("the package job does not check out the repository")
    clean = run_job(current.steps, tmp_path)
    if not clean.passed:
        problems.append(f"the package job fails with nothing failing: {clean.output[-300:]}")
    commands = [c for c in clean.commands if c[:4] != ["python", "-m", "pip", "install"]]
    if commands != PACKAGE_COMMANDS:
        problems.append(f"the package job runs {commands}, not mypy, build, verify in that order")
    for command in clean.commands:
        failing = run_job(current.steps, tmp_path, fail=" ".join(command[1:]))
        if failing.passed:
            problems.append(f"the job passes when `{shlex.join(command)}` fails")
    problems += hidden_option_problems(workflow)
    return problems


PACKAGE_BREAKS = {
    "verify-commented-out": (
        "        run: python hosting/verify_package.py dist/draftsmith-lambda.zip\n",
        "        run: |\n          # python hosting/verify_package.py dist/draftsmith-lambda.zip\n"
        "          echo verified\n",
    ),
    "verify-swallowed": (
        "        run: python hosting/verify_package.py dist/draftsmith-lambda.zip\n",
        "        run: python hosting/verify_package.py dist/draftsmith-lambda.zip || true\n",
    ),
    "verify-exit-0": (
        "        run: python hosting/verify_package.py dist/draftsmith-lambda.zip\n",
        "        run: |\n          set +e\n"
        "          python hosting/verify_package.py dist/draftsmith-lambda.zip\n"
        "          exit 0\n",
    ),
    "verify-other-file": (
        "verify_package.py dist/draftsmith-lambda.zip\n",
        "verify_package.py dist/other.zip\n",
    ),
    "verify-step-may-fail": (
        "      - name: Verify the archive the build wrote, V1-V7 (R72)\n",
        "      - name: Verify the archive the build wrote, V1-V7 (R72)\n"
        "        continue-on-error: true\n",
    ),
    "verify-step-skipped": (
        "      - name: Verify the archive the build wrote, V1-V7 (R72)\n",
        "      - name: Verify the archive the build wrote, V1-V7 (R72)\n        if: false\n",
    ),
    "mypy-one-file": (
        "--strict hosting/build_package.py hosting/verify_package.py",
        "--strict hosting/build_package.py",
    ),
    "mypy-not-strict": ("python -m mypy --strict ", "python -m mypy "),
    "mypy-swallowed": (
        "hosting/build_package.py hosting/verify_package.py\n",
        "hosting/build_package.py hosting/verify_package.py || echo 'mypy found issues'\n",
    ),
    "mypy-commented-out": (
        "          python -m mypy --strict",
        "          # python -m mypy --strict",
    ),
    "python-3.11": (
        'python-version: "3.12"\n      - name: Type-check',
        'python-version: "3.11"\n      - name: Type-check',
    ),
    "arm-runner": (
        "  package:\n    runs-on: ubuntu-latest\n",
        "  package:\n    runs-on: ubuntu-24.04-arm\n",
    ),
    "job-non-blocking": (
        "  package:\n    runs-on: ubuntu-latest\n",
        "  package:\n    runs-on: ubuntu-latest\n    continue-on-error: true\n",
    ),
    "job-removed": ("\n  package:\n", "\n  package-disabled:\n"),
}


class TestPackageJobR73:
    def test_r73_the_package_job_types_builds_and_verifies_and_cannot_pass_a_failure(
        self, tmp_path: Path
    ) -> None:
        assert package_problems(WORKFLOW.read_text(encoding="utf-8"), tmp_path) == []

    def test_r73_the_verified_path_is_the_one_the_builder_writes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.syspath_prepend(str(REPO_ROOT / "hosting"))
        import build_package  # type: ignore[import-not-found]

        assert build_package.OUTPUT.relative_to(REPO_ROOT).as_posix() == PACKAGE_COMMANDS[2][-1]

    @pytest.mark.parametrize("case", list(PACKAGE_BREAKS))
    def test_r73_the_guard_sees_a_broken_package_job(self, tmp_path: Path, case: str) -> None:
        old, new = PACKAGE_BREAKS[case]
        workflow = replace_in_job(WORKFLOW.read_text(encoding="utf-8"), "package", old, new)
        assert package_problems(workflow, tmp_path) != []


# --- The infra job (R80 (b)) ----------------------------------------------------------------------


def declared_runs(directory: Path) -> int:
    return sum(
        1
        for path in directory.glob("*.tftest.hcl")
        for block in read_file(path)
        if block.kind == "run"
    )


def required_version_bounds() -> list[str]:
    bounds = set()
    for name in ("demo", "bootstrap"):
        root = read_root(REPO_ROOT / "infra" / name)
        (terraform,) = root.of_kind("terraform")
        bounds.add(evaluate(terraform.attributes["required_version"]))
    return sorted(bounds)


def version_key(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def infra_invocations(commands: list[list[str]]) -> list[list[str]]:
    return [command[1:] for command in commands if command[0] == "terraform"]


def infra_problems(workflow: str, tmp_path: Path) -> list[str]:
    current = job("infra", workflow)
    problems = blocking_problems("infra", current)
    if current is None:
        return problems
    setup = [
        s for s in current.steps if s.keys.get("uses", "").startswith("hashicorp/setup-terraform@")
    ]
    if len(setup) != 1:
        return [*problems, "the infra job does not set up Terraform once"]
    settings = setup[0].mappings.get("with", {})
    version = settings.get("terraform_version", "")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        problems.append(f"terraform_version {version!r} is not one exact version")
    elif not version_key("1.11.0") <= version_key(version) < version_key("2.0.0"):
        problems.append(f"terraform_version {version} is outside the roots' required_version")
    if settings.get("terraform_wrapper") != "false":
        problems.append("the setup-terraform wrapper is on")
    problems += hidden_option_problems(workflow)

    declared = declared_runs(TESTS_DIR)
    clean = run_job(current.steps, tmp_path, passed=declared)
    if not clean.passed:
        return [*problems, f"the infra job fails with every run passing: {clean.output[-400:]}"]
    calls = infra_invocations(clean.commands)
    expected = [
        ["fmt", "-check", "-recursive", "infra"],
        [
            "-chdir=infra/demo",
            "init",
            "-backend=false",
            "-lockfile=readonly",
            "-input=false",
            "-no-color",
        ],
        ["-chdir=infra/demo", "validate", "-no-color"],
        [
            "-chdir=infra/bootstrap",
            "init",
            "-backend=false",
            "-lockfile=readonly",
            "-input=false",
            "-no-color",
        ],
        ["-chdir=infra/bootstrap", "validate", "-no-color"],
        ["-chdir=infra/demo", "test", "-no-color"],
    ]
    if calls != expected:
        problems.append(f"the infra job runs {calls}")
    for call in calls:
        failing = run_job(current.steps, tmp_path, passed=declared, fail=" ".join(call))
        if failing.passed:
            problems.append(f"the job passes when `terraform {shlex.join(call)}` fails")
    scenarios = {
        "no run passed": {"passed": 0},
        "one run fewer passed": {"passed": declared - 1},
        "terraform test failed": {"passed": declared, "test_exit": 1},
    }
    for label, settings_ in scenarios.items():
        if run_job(current.steps, tmp_path, **settings_).passed:  # type: ignore[arg-type]
            problems.append(f"the infra job passes when {label}")
    for label, files in {
        "there is no test file": {},
        "the test files declare no run block": {"empty.tftest.hcl": "# nothing\n"},
        "the runs are indented": {"x.tftest.hcl": '  run "a" {\n  }\n'},
    }.items():
        infra = tmp_path / "fake-infra"
        if infra.exists():
            shutil.rmtree(infra)
        (infra / "demo" / "tests").mkdir(parents=True)
        (infra / "bootstrap").mkdir()
        for name, text in files.items():
            (infra / "demo" / "tests" / name).write_text(text, encoding="utf-8")
        if run_job(current.steps, tmp_path, infra=infra, passed=0).passed:
            problems.append(f"the infra job passes when {label}")
    for variable in (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_PROFILE",
    ):
        if run_job(current.steps, tmp_path, passed=declared, environment={variable: "x"}).passed:
            problems.append(f"the infra job runs with {variable} set")
    return problems


TEST_LINE = "          terraform -chdir=infra/demo test -no-color | tee terraform-test.log\n"
INFRA_BREAKS = {
    "test-filtered": (
        TEST_LINE,
        TEST_LINE.replace("test -no-color", "test -no-color -filter=tests/validation.tftest.hcl"),
    ),
    "test-with-var": (
        TEST_LINE,
        TEST_LINE.replace("test -no-color", "test -no-color -var reserved_concurrency=5"),
    ),
    "test-other-directory": (
        TEST_LINE,
        TEST_LINE.replace("test -no-color", "test -no-color -test-directory=other"),
    ),
    "test-commented-out": (TEST_LINE, "          # " + TEST_LINE.lstrip()),
    "count-removed": (
        '          if [ "$passed" -lt "$declared" ]; then\n'
        '            echo "fewer runs passed than the test files declare"; exit 1\n'
        "          fi\n",
        "",
    ),
    "count-swallowed": (TEST_LINE, TEST_LINE.rstrip("\n") + " || true\n"),
    "tf-cli-args-in-env": (
        "  infra:\n    runs-on: ubuntu-latest\n",
        "  infra:\n    runs-on: ubuntu-latest\n    env:\n"
        "      TF_CLI_ARGS_test: -filter=tests/x.tftest.hcl\n",
    ),
    "tf-cli-args-plain": (
        "  infra:\n    runs-on: ubuntu-latest\n",
        "  infra:\n    runs-on: ubuntu-latest\n    env:\n      TF_CLI_ARGS: -no-color\n",
    ),
    "tf-var-in-env": (
        "  infra:\n    runs-on: ubuntu-latest\n",
        "  infra:\n    runs-on: ubuntu-latest\n    env:\n      TF_VAR_reserved_concurrency: 5\n",
    ),
    "github-env-write": (
        "      - name: terraform fmt -check\n",
        '      - name: Narrow\n        run: echo "TF_CLI_ARGS_test=-filter=x" >> "$GITHUB_ENV"\n'
        "      - name: terraform fmt -check\n",
    ),
    "lock-not-readonly": ("-lockfile=readonly ", ""),
    "bootstrap-dropped": (
        "for root in infra/demo infra/bootstrap; do",
        "for root in infra/demo; do",
    ),
    "validate-swallowed": (
        '            terraform -chdir="$root" validate -no-color\n',
        '            terraform -chdir="$root" validate -no-color || true\n',
    ),
    "fmt-removed": (
        "        run: terraform fmt -check -recursive infra\n",
        "        run: echo fmt\n",
    ),
    "credential-check-removed": ('if [ -n "${!var:-}" ]; then', "if false; then"),
    "version-floating": ('terraform_version: "1.12.2"', 'terraform_version: "~1.12"'),
    "version-too-old": ('terraform_version: "1.12.2"', 'terraform_version: "1.10.5"'),
    "wrapper-on": ("terraform_wrapper: false", "terraform_wrapper: true"),
    "job-non-blocking": (
        "  infra:\n    runs-on: ubuntu-latest\n",
        "  infra:\n    runs-on: ubuntu-latest\n    continue-on-error: true\n",
    ),
    "job-removed": ("\n  infra:\n", "\n  infra-disabled:\n"),
}


class TestInfraJobR80:
    def test_r80_the_infra_job_checks_both_roots_and_counts_its_runs(self, tmp_path: Path) -> None:
        assert infra_problems(WORKFLOW.read_text(encoding="utf-8"), tmp_path) == []

    def test_r80_the_pinned_version_meets_both_roots_required_version(self) -> None:
        assert required_version_bounds() == [">= 1.11, < 2.0.0"]
        current = job("infra")
        assert current is not None
        (setup,) = [s for s in current.steps if "setup-terraform" in s.keys.get("uses", "")]
        assert version_key(setup.mappings["with"]["terraform_version"]) >= (1, 11, 0)

    @pytest.mark.parametrize("case", list(INFRA_BREAKS))
    def test_r80_the_guard_sees_a_broken_infra_job(self, tmp_path: Path, case: str) -> None:
        old, new = INFRA_BREAKS[case]
        workflow = replace_in_job(WORKFLOW.read_text(encoding="utf-8"), "infra", old, new)
        assert infra_problems(workflow, tmp_path) != []

    def test_r80_the_workflow_runs_on_every_pull_request(self) -> None:
        triggers = WORKFLOW.read_text(encoding="utf-8").split("jobs:", 1)[0]
        assert re.search(r"^  pull_request:\s*$", triggers, flags=re.MULTILINE), triggers


class TestTheHarness:
    """Controls for the executor the guards rely on."""

    def test_the_stub_records_and_fails_on_demand(self, tmp_path: Path) -> None:
        step = Step(run='python -m mypy "a b" c\nterraform -chdir=x test\n')
        outcome = run_job([step], tmp_path, passed=3)
        assert outcome.passed
        assert outcome.commands == [
            ["python", "-m", "mypy", "a b", "c"],
            ["terraform", "-chdir=x", "test"],
        ]
        assert "Success! 3 passed, 0 failed." in outcome.output
        assert not run_job([step], tmp_path, fail="-m mypy a b c").passed
        assert run_job([step], tmp_path, fail="mypy").passed, "only an exact match fails"

    def test_a_comment_runs_nothing_and_a_failure_stops_the_job(self, tmp_path: Path) -> None:
        steps = [Step(run="# python never\nfalse\n"), Step(run="python later\n")]
        outcome = run_job(steps, tmp_path)
        assert not outcome.passed and outcome.commands == []

    def test_continue_on_error_is_honoured_as_github_would(self, tmp_path: Path) -> None:
        steps = [Step(keys={"continue-on-error": "true"}, run="false\n"), Step(run="python x\n")]
        outcome = run_job(steps, tmp_path)
        assert outcome.passed and outcome.commands == [["python", "x"]]

    def test_the_parser_reads_keys_mappings_and_scripts(self) -> None:
        body = (
            "    runs-on: ubuntu-latest\n    env:\n      A: b\n    steps:\n"
            '      - uses: x/y@v1\n        with:\n          k: "v"\n'
            "      - name: one\n        run: echo 1\n"
            "      - name: two\n        run: |\n          echo 2\n          # c\n          echo 3\n"
        )
        parsed = parse_job(body)
        assert parsed.keys == {"runs-on": "ubuntu-latest"}
        assert parsed.mappings == {"env": {"A": "b"}}
        assert [s.keys for s in parsed.steps] == [
            {"uses": "x/y@v1"},
            {"name": "one"},
            {"name": "two"},
        ]
        assert parsed.steps[0].mappings == {"with": {"k": "v"}}
        assert parsed.steps[1].run == "echo 1\n"
        assert parsed.steps[2].run == "echo 2\n# c\necho 3\n"

    def test_hidden_options_in_comments_set_nothing(self) -> None:
        assert hidden_option_problems("# PYTEST_ADDOPTS is never set\n") == []
        assert hidden_option_problems("    env:\n      PYTEST_ADDOPTS: -k x\n") == [
            "PYTEST_ADDOPTS"
        ]

    def test_the_stub_is_first_on_the_path(self, tmp_path: Path) -> None:
        assert os.access("/bin/bash", os.X_OK)
        outcome = run_job([Step(run="command -v terraform; command -v python\n")], tmp_path)
        assert outcome.output.splitlines() == [
            str(tmp_path / "stubs" / "terraform"),
            str(tmp_path / "stubs" / "python"),
        ]
