"""R86 and R89 (AC30, AC35): the deploy workflow, read and run offline.

``.github/workflows/deploy.yml`` is the one path by which the demo changes,
so its properties are checked the way the increment-6 guards check
``ci.yml`` (``tests/test_infra_package_ci_wiring.py``), without the two holes
the reviewer closed there:

* **Comments are never commands.** The file is parsed by a YAML reader
  (``tests/yaml_subset.py``) that refuses what it does not model, and the
  order of the jobs' steps is established by *executing* their ``run``
  blocks with GitHub's shell, against stub ``python``, ``python3``,
  ``terraform``, ``aws`` and ``jq`` programs that record their arguments.
  A command that only appears in a comment never runs, and the guard sees
  that it did not.
* **Nothing narrows a run through the environment.** Every ``env`` mapping
  — top level, job and step — is pinned to its exact keys and values; the
  options a tool reads from the environment (``TF_CLI_ARGS*``, ``TF_VAR_*``,
  ``BASH_ENV``, ``PYTHONPATH``...) and writes to ``GITHUB_ENV`` or
  ``GITHUB_PATH`` are refused anywhere outside a comment; and the key sets
  of the workflow, each job and each step are closed, so ``defaults``,
  ``shell`` or ``working-directory`` cannot change how a step runs unseen.

Each property is a function of the file's text, run on the real file and
on a sample that breaks exactly that property. Every recorded command is
then made to fail in turn: the job must fail, and nothing after it may run.

The gate program (R89) is held in the file, as an environment value, so
that it runs before checkout. It is extracted here, imported under another
name (where it only defines functions), driven with every kind of
environment response, and held to ``ruff check`` and ``mypy --strict``.
"""

from __future__ import annotations

import base64
import contextlib
import http.server
import io
import json
import os
import re
import runpy
import shutil
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from .yaml_subset import YamlError, load

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "deploy.yml"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"

ACTIONS = ("deploy", "disable", "print-oidc-subject")
ENVIRONMENT = "hosted-demo"
CONCURRENCY = {"group": "draftsmith-hosted-demo", "cancel-in-progress": False}
JOB_PERMISSIONS = {"id-token": "write", "contents": "read", "actions": "read"}
GATE_RUN = 'python3 -I -c "$R89_GATE_PROGRAM"'
GATE_ENV = {"GH_TOKEN": "${{ github.token }}"}
CHECK_RUN = 'bash -euo pipefail -c "$DEMO_VARIABLES_CHECK"'

DEMO_VARIABLES = (
    "DEMO_AWS_REGION",
    "DEMO_DEPLOY_ROLE_ARN",
    "DEMO_STATE_BUCKET",
    "DEMO_EXECUTION_ROLE_ARN",
    "DEMO_ORIGIN_ACCESS_CONTROL_ID",
    "DEMO_CUSTOM_DOMAIN",
    "DEMO_ACM_CERTIFICATE_ARN",
)
VARS_ENV = {name: f"${{{{ vars.{name} }}}}" for name in DEMO_VARIABLES}
JOB_ENV = {
    "deploy": {
        **VARS_ENV,
        "CUSTOM_DOMAIN_DNS_PENDING": "${{ inputs.custom_domain_dns_pending }}",
        "TF_IN_AUTOMATION": "1",
    },
    "disable": {**VARS_ENV, "CUSTOM_DOMAIN_DNS_PENDING": "false", "TF_IN_AUTOMATION": "1"},
    "print-oidc-subject": None,
}

WORKFLOW_KEYS = {"name", "on", "permissions", "env", "jobs"}
TOP_ENV_KEYS = {"R89_GATE_PROGRAM", "DEMO_VARIABLES_CHECK"}
#: The keys a job may have. Each one is checked below; nothing else is modelled.
JOB_KEYS = {
    "if",
    "runs-on",
    "timeout-minutes",
    "environment",
    "concurrency",
    "permissions",
    "env",
    "steps",
}
STEP_KEYS = {"name", "env", "run", "uses", "with"}
INPUT_KEYS = {"description", "type", "required", "options", "default"}

ASSUME = "aws-actions/configure-aws-credentials"
CHECKOUT = "actions/checkout"
ASSUME_WITH = {
    "role-to-assume": "${{ vars.DEMO_DEPLOY_ROLE_ARN }}",
    "aws-region": "${{ vars.DEMO_AWS_REGION }}",
    "audience": "sts.amazonaws.com",
    "role-duration-seconds": "3600",
    "mask-aws-account-id": True,
}
SHA_PINNED = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}")
EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
#: What a tool picks up from the environment rather than its command line,
#: and the files through which one step sets another's environment or PATH.
HIDDEN = re.compile(
    r"TF_CLI_ARGS|TF_VAR_|TF_CLI_CONFIG_FILE|TF_DATA_DIR|TF_PLUGIN_CACHE|TF_WORKSPACE|"
    r"BASH_ENV|PYTHONPATH|PYTHONSTARTUP|PYTHONHOME|PYTHONSAFEPATH|PYTHONUSERBASE|"
    r"PYTHONINSPECT|PYTEST_ADDOPTS|PIP_[A-Z_]+|AWS_CONFIG_FILE|AWS_SHARED_CREDENTIALS_FILE|"
    r"AWS_PROFILE|AWS_ENDPOINT_URL|GITHUB_ENV|GITHUB_PATH|LD_PRELOAD"
)
CREDENTIALS = re.compile(
    r"secrets\.|AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|AWS_SESSION_TOKEN|"
    r"aws-access-key-id|aws-secret-access-key|aws-session-token|web-identity-token-file",
    re.IGNORECASE,
)
KEY_LIKE_INPUT = re.compile(r"key|secret|token|password|credential", re.IGNORECASE)


def workflow_text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def code_lines(text: str) -> list[str]:
    """Every line with its comment removed — what the shell and YAML act on.
    A ``#`` starts a comment only at the start of a word and outside quotes
    opened on the same line; cutting at every ``#`` would let
    ``echo "#"; export TF_CLI_ARGS=...`` hide the option from the scans."""
    return [without_comment(line) for line in text.splitlines()]


def without_comment(line: str) -> str:
    quote = ""
    for index, character in enumerate(line):
        if quote:
            quote = "" if character == quote else quote
        elif character in "\"'":
            quote = character
        elif character == "#" and (index == 0 or line[index - 1].isspace()):
            return line[:index]
    return line


# --- The properties read from the file (AC30, AC35's ordering) ---------------------------------


def expression_problems(document: dict[str, Any]) -> list[str]:
    """``${{ }}`` only where R86 (d) allows values in: job env (the seven
    variables under their own names and the one input), the gate step's
    token, and the role-assumption action's inputs. Never in a ``run``."""
    allowed_with = {
        "vars.DEMO_DEPLOY_ROLE_ARN",
        "vars.DEMO_AWS_REGION",
        "github.run_id",
    }
    problems = []
    for name, job in (document.get("jobs") or {}).items():
        if not isinstance(job, dict):
            continue
        for key, value in (job.get("env") or {}).items():
            for found in EXPRESSION.findall(str(value)):
                if found.strip() not in {f"vars.{key}", "inputs.custom_domain_dns_pending"}:
                    problems.append(f"{name}: env {key} reads ${{{{{found}}}}}")
        for step in job.get("steps") or []:
            if not isinstance(step, dict):
                continue
            label = step.get("name") or step.get("uses")
            for key, value in (step.get("env") or {}).items():
                for found in EXPRESSION.findall(str(value)):
                    if (key, found.strip()) != ("GH_TOKEN", "github.token"):
                        problems.append(f"{name}: step {label!r} env {key} reads an expression")
            for key, value in (step.get("with") or {}).items():
                for found in EXPRESSION.findall(str(value)):
                    if not str(step.get("uses", "")).startswith(f"{ASSUME}@") or (
                        found.strip() not in allowed_with
                    ):
                        problems.append(f"{name}: step {label!r} input {key} reads an expression")
            for key in ("run", "name"):
                if EXPRESSION.search(str(step.get(key, ""))):
                    problems.append(f"{name}: step {label!r} has an expression in its {key}")
    for key, value in (document.get("env") or {}).items():
        if EXPRESSION.search(str(value)):
            problems.append(f"the top-level env {key} holds an expression")
    return problems


def trigger_problems(document: dict[str, Any]) -> list[str]:
    on = document.get("on")
    if not isinstance(on, dict) or set(on) != {"workflow_dispatch"}:
        found = sorted(on) if isinstance(on, dict) else on
        return [f"the workflow is triggered by {found!r}, not workflow_dispatch only"]
    dispatch = on["workflow_dispatch"]
    inputs = dispatch.get("inputs") if isinstance(dispatch, dict) else None
    if (
        not isinstance(dispatch, dict)
        or set(dispatch) != {"inputs"}
        or not isinstance(inputs, dict)
    ):
        return ["workflow_dispatch does not declare exactly its inputs"]
    problems = []
    if set(inputs) != {"action", "custom_domain_dns_pending"}:
        problems.append(f"the inputs are {sorted(inputs)}")
    problems += [
        f"an input named like a credential: {n}" for n in inputs if KEY_LIKE_INPUT.search(n)
    ]
    for name, spec in inputs.items():
        if not isinstance(spec, dict) or not set(spec) <= INPUT_KEYS:
            problems.append(f"input {name} is not a plain input")
    action = inputs.get("action") or {}
    if (action.get("type"), action.get("required"), action.get("options")) != (
        "choice",
        True,
        list(ACTIONS),
    ):
        problems.append("the action input is not a required choice of the three actions")
    pending = inputs.get("custom_domain_dns_pending") or {}
    if (pending.get("type"), pending.get("default")) != ("boolean", False):
        problems.append("custom_domain_dns_pending is not a boolean defaulting to false")
    return problems


def job_problems(name: str, job: Any) -> list[str]:
    if not isinstance(job, dict):
        return [f"there is no {name} job"]
    problems = [
        f"{name} sets `{key}`, which is not modelled" for key in sorted(set(job) - JOB_KEYS)
    ]
    if job.get("if") != f"inputs.action == '{name}'":
        problems.append(f"{name} does not run exactly when action is {name}")
    if job.get("runs-on") not in {"ubuntu-24.04", "ubuntu-latest", "ubuntu-22.04"}:
        problems.append(f"{name} runs on {job.get('runs-on')!r}")
    if job.get("environment") != ENVIRONMENT:
        problems.append(f"{name} does not run in the environment {ENVIRONMENT}")
    if job.get("concurrency") != CONCURRENCY:
        problems.append(f"{name} is not in the shared concurrency group, never cancelling")
    if job.get("permissions") != JOB_PERMISSIONS:
        problems.append(f"{name}'s permissions are {job.get('permissions')!r}")
    if job.get("env") != JOB_ENV[name]:
        problems.append(f"{name}'s env is not exactly the variables it needs")
    steps = job.get("steps")
    if not isinstance(steps, list) or not all(isinstance(s, dict) for s in steps):
        return [*problems, f"{name}'s steps are not a list of steps"]
    for number, step in enumerate(steps):
        label = f"{name} step {number} ({step.get('name') or step.get('uses')})"
        problems += [f"{label} sets `{key}`" for key in sorted(set(step) - STEP_KEYS)]
        if ("run" in step) == ("uses" in step):
            problems.append(f"{label} is neither a run nor a uses step")
        if "env" in step and (number, step["env"]) != (0, GATE_ENV):
            problems.append(f"{label} has its own env")
        uses = step.get("uses")
        if uses is not None:
            if not SHA_PINNED.fullmatch(str(uses)):
                problems.append(f"{label} is not pinned by a full commit SHA")
            if str(uses).startswith(f"{CHECKOUT}@") and step.get("with") != {
                "persist-credentials": False
            }:
                problems.append(f"{label} checks out without persist-credentials: false")
            if str(uses).startswith(f"{ASSUME}@"):
                given = step.get("with") or {}
                expected = {**ASSUME_WITH, "role-session-name": given.get("role-session-name")}
                if given != expected or not str(given.get("role-session-name", "")).startswith(
                    "draftsmith-demo-"
                ):
                    problems.append(f"{label} assumes the role with other inputs")
        elif "with" in step:
            problems.append(f"{label} has inputs but no action")
    if not steps or steps[0] != {
        "name": steps[0].get("name"),
        "env": GATE_ENV,
        "run": GATE_RUN,
    }:
        problems.append(f"{name}'s first step is not the R89 gate")
    if name != "print-oidc-subject" and (len(steps) < 2 or steps[1].get("run") != CHECK_RUN):
        problems.append(f"{name}'s second step is not the variables check")
    uses_all = [str(s.get("uses", "")) for s in steps]
    if name != "print-oidc-subject" and not any(u.startswith(f"{CHECKOUT}@") for u in uses_all):
        problems.append(f"{name} never checks out")
    if name == "print-oidc-subject" and any(uses_all):
        problems.append(f"{name} uses an action")
    return problems


def file_problems(text: str) -> list[str]:
    """Every R86 property read from the file, and R89's place for the gate."""
    problems = []
    for line in code_lines(text):
        problems += [
            f"the file reads {found} from the environment" for found in HIDDEN.findall(line)
        ]
    problems += [f"the file names a stored credential: {m}" for m in CREDENTIALS.findall(text)]
    try:
        document = load(text)
    except YamlError as error:
        return [*problems, f"the file is outside the modelled YAML: {error}"]
    if not isinstance(document, dict):
        return [*problems, "the file is not a mapping"]
    problems += [f"the workflow sets `{k}`" for k in sorted(set(document) - WORKFLOW_KEYS)]
    problems += trigger_problems(document)
    if document.get("permissions") != {}:
        problems.append("the top-level permissions are not {}")
    top_env = document.get("env")
    if not isinstance(top_env, dict) or set(top_env) != TOP_ENV_KEYS:
        problems.append("the top-level env is not exactly the two programs")
    jobs = document.get("jobs")
    if not isinstance(jobs, dict) or set(jobs) != set(ACTIONS):
        problems.append(f"the jobs are {sorted(jobs) if isinstance(jobs, dict) else jobs!r}")
        jobs = jobs if isinstance(jobs, dict) else {}
    for name in ACTIONS:
        problems += job_problems(name, jobs.get(name))
    problems += expression_problems(document)
    return problems


# --- Running the jobs (the order, and that every failure fails the run) ------------------------

STUB = r"""#!/bin/bash
# Records its arguments; fails when they, joined by spaces, equal $STUB_FAIL.
# Each argument is logged base64-encoded, so a multi-line program survives.
{
  printf '%s' "$(basename "$0")"
  for argument in "$@"; do printf ' %s' "$(printf '%s' "$argument" | base64 -w0)"; done
  printf '\n'
} >> "$STUB_LOG"
if [ -n "${STUB_FAIL:-}" ] && [ "$(basename "$0") $*" = "$STUB_FAIL" ]; then exit 1; fi
case "$(basename "$0") $*" in
  "jq -r .distribution_id.value "*) echo EDFDVBD6EXAMPLE ;;
  "jq -r .function_name.value "*) echo draftsmith-demo ;;
  "jq -r .table_name.value "*) echo draftsmith-demo-sessions ;;
  "jq -r .log_group_name.value "*) echo /aws/lambda/draftsmith-demo ;;
  "jq -r .distribution_domain_name.value "*) echo d111111abcdef8.cloudfront.net ;;
  "jq -r .function_url.value "*) echo https://abc.lambda-url.us-east-1.on.aws/ ;;
  "jq .variables "*) echo '{}' ;;
  "aws cloudfront create-invalidation "*) echo I2J0I21PCUYOIK ;;
  "bash "*) exec /bin/bash "$@" ;;
esac
exit 0
"""
STUBBED = ("python", "python3", "terraform", "aws", "jq", "bash")

VALID_VARS = {
    "DEMO_AWS_REGION": "us-east-1",
    "DEMO_DEPLOY_ROLE_ARN": "arn:aws:iam::123456789012:role/draftsmith-demo-deploy",
    "DEMO_STATE_BUCKET": "draftsmith-demo-state-123456789012",
    "DEMO_EXECUTION_ROLE_ARN": "arn:aws:iam::123456789012:role/draftsmith-demo-exec",
    "DEMO_ORIGIN_ACCESS_CONTROL_ID": "E2QWRUHAPOMQZL",
    "DEMO_CUSTOM_DOMAIN": "",
    "DEMO_ACM_CERTIFICATE_ARN": "",
}
WITH_DOMAIN = {
    "DEMO_CUSTOM_DOMAIN": "draftsmith.example.com",
    "DEMO_ACM_CERTIFICATE_ARN": "arn:aws:acm:us-east-1:123456789012:certificate/abc-123",
}


@dataclass
class Run:
    passed: bool
    commands: list[list[str]]
    output: str


def render(value: str, variables: dict[str, str], pending: bool) -> str:
    """Evaluate the expressions this workflow is allowed to hold; refuse others."""

    def one(match: re.Match[str]) -> str:
        expression = match[1].strip()
        if expression.startswith("vars."):
            return variables.get(expression.removeprefix("vars."), "")
        known = {
            "inputs.custom_domain_dns_pending": "true" if pending else "false",
            "github.token": "ghs_job_token_value",
            "github.run_id": "4242",
        }
        if expression not in known:
            raise AssertionError(f"an expression the harness does not model: {expression}")
        return known[expression]

    return EXPRESSION.sub(one, value)


def run_job(
    text: str,
    name: str,
    tmp_path: Path,
    *,
    fail: str = "",
    variables: dict[str, str] | None = None,
    pending: bool = False,
) -> Run:
    """Run job ``name`` as GitHub would: each ``run`` with ``bash -e`` (what
    GitHub runs when a step names no shell — no ``pipefail``, so a pipe can
    hide a failure unless the script sets it) in the workspace, with the
    top-level, job and step env; each ``uses`` recorded as ``uses <action>``.
    A failing step fails the job and stops it."""
    document = load(text)
    job = document["jobs"][name]
    values = {**VALID_VARS, **(variables or {})}
    workspace = tmp_path / "workspace"
    stubs = tmp_path / "stubs"
    temp = tmp_path / "runner-temp"
    for directory in (workspace, stubs, temp):
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir()
    for program in STUBBED:
        (stubs / program).write_text(STUB, encoding="utf-8")
        (stubs / program).chmod(0o755)
    log = tmp_path / "commands.log"
    log.write_text("", encoding="utf-8")
    base = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "LANG": "C.UTF-8",
        "STUB_LOG": str(log),
        "STUB_FAIL": fail,
        "RUNNER_TEMP": str(temp),
        "GITHUB_WORKSPACE": str(workspace),
        "GITHUB_REF": "refs/heads/main",
    }
    scopes = [document.get("env") or {}, job.get("env") or {}]
    output = []
    passed = True
    for number, step in enumerate(job["steps"]):
        uses = step.get("uses")
        if uses is not None:
            action = str(uses).split("@")[0]
            with log.open("a", encoding="utf-8") as handle:
                handle.write(f"uses {action}\n")
            if fail == f"uses {action}":
                passed = False
                break
            continue
        environment = dict(base)
        for scope in [*scopes, step.get("env") or {}]:
            environment.update({k: render(str(v), values, pending) for k, v in scope.items()})
        script = tmp_path / f"step-{number}.sh"
        script.write_text(step["run"], encoding="utf-8")
        completed = subprocess.run(
            ["/bin/bash", "-e", str(script)],
            cwd=workspace,
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        output.append(completed.stdout + completed.stderr)
        if completed.returncode != 0:
            passed = False
            break
    commands = [decode(line) for line in log.read_text(encoding="utf-8").splitlines()]
    return Run(passed, commands, "".join(output))


def decode(line: str) -> list[str]:
    """A log line: the program's name, then each argument base64-encoded
    (``uses`` lines are written by the harness in plain text)."""
    name, *arguments = line.split(" ")
    if name == "uses":
        return [name, *arguments]
    return [name, *(base64.b64decode(a).decode("utf-8") for a in arguments)]


def joined(command: list[str]) -> str:
    return " ".join(command)


def first(commands: list[list[str]], test: Callable[[list[str]], bool]) -> int | None:
    return next((i for i, c in enumerate(commands) if test(c)), None)


def is_gate(c: list[str]) -> bool:
    return c[:3] == ["python3", "-I", "-c"] and "def gate_problems" in c[3]


def is_check(c: list[str]) -> bool:
    return c[:4] == ["bash", "-euo", "pipefail", "-c"] and "check DEMO_AWS_REGION" in c[4]


def is_tf(sub: str) -> Callable[[list[str]], bool]:
    return lambda c: c[:3] == ["terraform", "-chdir=infra/demo", sub]


ARCHIVE = "dist/draftsmith-lambda.zip"


def milestones(enabled: str) -> list[tuple[str, Callable[[list[str]], bool]]]:
    return [
        ("the R89 gate", is_gate),
        ("the variables check", is_check),
        ("checkout", lambda c: c == ["uses", CHECKOUT]),
        ("build (R71)", lambda c: c == ["python", "hosting/build_package.py"]),
        ("verify (R72)", lambda c: c == ["python", "hosting/verify_package.py", ARCHIVE]),
        ("assume the role", lambda c: c == ["uses", ASSUME]),
        ("terraform init", is_tf("init")),
        (
            f"plan with demo_enabled={enabled} and the verified archive",
            lambda c: (
                is_tf("plan")(c)
                and f"demo_enabled={enabled}" in c
                and "-out=demo.tfplan" in c
                and any(a.endswith(f"/{ARCHIVE}") and a.startswith("package_path=") for a in c)
            ),
        ),
        ("apply the plan", lambda c: is_tf("apply")(c) and c[-1] == "demo.tfplan"),
    ]


DEPLOY_TAIL: list[tuple[str, Callable[[list[str]], bool]]] = [
    (
        "invalidate /static/*",
        lambda c: c[:3] == ["aws", "cloudfront", "create-invalidation"] and "/static/*" in c,
    ),
    (
        "wait for the invalidation",
        lambda c: c[:4] == ["aws", "cloudfront", "wait", "invalidation-completed"],
    ),
    ("the live smoke check", lambda c: c[:2] == ["python", "hosting/smoke.py"]),
]

READ_ONLY_AWS = re.compile(r"(get|describe|list)-[a-z-]+")


def order_problems(text: str, tmp_path: Path) -> list[str]:
    """R86 (f)-(h), from the commands each job actually runs."""
    problems = []
    for name in ACTIONS:
        try:
            run = run_job(text, name, tmp_path)
        except (YamlError, KeyError, TypeError) as error:
            return [*problems, f"{name} could not be run: {error!r}"]
        commands = run.commands
        if not run.passed:
            problems.append(f"{name} fails with every tool succeeding: {run.output[-300:]}")
        if not commands or not is_gate(commands[0]):
            problems.append(f"{name}'s first command is not the R89 gate")
        if name == "print-oidc-subject":
            rest = [joined(c) for c in commands[1:]]
            if rest != ["python3 -I -"]:
                problems.append(f"{name} runs {rest}, not only the subject printer")
            continue
        wanted = milestones("true" if name == "deploy" else "false")
        if name == "deploy":
            wanted += DEPLOY_TAIL
        found = [first(commands, test) for _, test in wanted]
        for (label, _), index in zip(wanted, found, strict=True):
            if index is None:
                problems.append(f"{name} never runs {label}")
        present = [i for i in found if i is not None]
        if present != sorted(present):
            order = [label for _, label in sorted(zip(found, [w[0] for w in wanted], strict=True))]
            problems.append(f"{name} runs its steps out of order: {order}")
        if found[-1] is not None and found[-1] != len(commands) - 1:
            problems.append(f"{name}: {wanted[-1][0]} is not the last command")
        assume = found[5]
        for index, command in enumerate(commands):
            if command[0] in {"terraform", "aws"} and (assume is None or index < assume):
                problems.append(f"{name} runs {command[0]} before assuming the role")
            if command[0] == "terraform" and command[1:2] != ["-chdir=infra/demo"]:
                problems.append(f"{name} runs terraform outside infra/demo")
            if command[0] == "terraform" and any(
                a.split("=")[0] in {"-target", "-replace", "-destroy", "-refresh"} for a in command
            ):
                problems.append(f"{name} narrows terraform: {joined(command)}")
            if command[0] == "aws" and not (
                READ_ONLY_AWS.fullmatch(command[2])
                or command[1:3] in (["cloudfront", "create-invalidation"], ["cloudfront", "wait"])
            ):
                problems.append(f"{name} changes AWS outside terraform: {joined(command)}")
        if name == "disable" and any(c[0] == "aws" or "hosting/smoke.py" in c for c in commands):
            problems.append("disable runs more than the kill switch")
    return problems


def failure_problems(text: str, name: str, tmp_path: Path) -> list[str]:
    """Each command of a good run, made to fail in turn: the job must fail
    there, and run nothing after it."""
    problems = []
    good = run_job(text, name, tmp_path).commands
    for index, command in enumerate(good):
        if index and command in good[:index]:
            continue
        broken = run_job(text, name, tmp_path, fail=joined(command))
        if broken.passed:
            problems.append(f"{name} passes when `{joined(command)[:80]}` fails")
        elif broken.commands != good[: index + 1]:
            problems.append(f"{name} goes on after `{joined(command)[:80]}` fails")
    return problems


# --- Samples that break one property each ------------------------------------------------------


def in_job(text: str, name: str, old: str, new: str) -> str:
    """``text`` with the first ``old`` inside job ``name`` replaced by ``new``."""
    start = text.index(f"\n  {name}:\n")
    following = [text.find(f"\n  {other}:\n", start + 1) for other in ACTIONS if other != name]
    end = min([i for i in following if i > start] or [len(text)])
    body = text[start:end]
    assert old in body, (name, old)
    return text[:start] + body.replace(old, new, 1) + text[end:]


def everywhere(text: str, old: str, new: str) -> str:
    assert old in text, old
    return text.replace(old, new)


SMOKE_LINE = '          python hosting/smoke.py "${arguments[@]}"\n'
SMOKE_STEP_HEAD = "      - name: Live smoke check, L1-L7 (R87)\n        run: |\n"
GATE_STEP = (
    "      - name: R89 gate — hosted-demo requires a reviewer and restricts deployment branches\n"
    "        env:\n"
    "          GH_TOKEN: ${{ github.token }}\n"
    '        run: python3 -I -c "$R89_GATE_PROGRAM"\n\n'
)
ASSUME_STEP_START = "      - name: Assume the deploy role through OIDC\n"
CHECKOUT_STEP = (
    "      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n"
    "        with:\n          persist-credentials: false\n\n"
)


def move_block(text: str, name: str, block_start: str, before: str) -> str:
    """Move the step starting ``block_start`` in job ``name`` to just before ``before``."""
    start = text.index(f"\n  {name}:\n")
    begin = text.index(block_start, start)
    # The step ends at the next step, or at the next line indented less (a job).
    following = re.compile(r"\n(?=      - |  \S|\S)").search(text, begin + 1)
    finish = len(text) if following is None else following.start() + 1
    block = text[begin:finish]
    rest = text[:begin] + text[finish:]
    anchor = rest.index(before, start)
    return rest[:anchor] + block + rest[anchor:]


def without_gate(text: str, name: str) -> str:
    return in_job(text, name, GATE_STEP, "")


FILE_BREAKS: dict[str, Callable[[str], str]] = {
    "push-trigger": lambda t: t.replace(
        "on:\n  workflow_dispatch:\n", "on:\n  push:\n  workflow_dispatch:\n"
    ),
    "pull-request-trigger": lambda t: t.replace(
        "on:\n  workflow_dispatch:\n", "on:\n  pull_request:\n  workflow_dispatch:\n"
    ),
    "pull-request-target": lambda t: t.replace(
        "on:\n  workflow_dispatch:\n", "on:\n  pull_request_target:\n  workflow_dispatch:\n"
    ),
    "schedule": lambda t: t.replace(
        "on:\n  workflow_dispatch:\n",
        "on:\n  schedule:\n    - cron: '0 3 * * *'\n  workflow_dispatch:\n",
    ),
    "workflow-call": lambda t: t.replace(
        "on:\n  workflow_dispatch:\n", "on:\n  workflow_call:\n  workflow_dispatch:\n"
    ),
    "a-stored-key-input": lambda t: t.replace(
        "      custom_domain_dns_pending:\n",
        "      aws_access_key:\n        type: string\n      custom_domain_dns_pending:\n",
    ),
    "a-fourth-action": lambda t: t.replace(
        "          - print-oidc-subject\n", "          - print-oidc-subject\n          - destroy\n"
    ),
    "pending-defaults-true": lambda t: t.replace(
        "        default: false\n", "        default: true\n"
    ),
    "secrets-reference": lambda t: in_job(
        t,
        "deploy",
        "          role-session-name:",
        "          role-chaining: ${{ secrets.X }}\n          role-session-name:",
    ),
    "access-key-env": lambda t: in_job(
        t,
        "deploy",
        '      TF_IN_AUTOMATION: "1"\n',
        '      TF_IN_AUTOMATION: "1"\n      AWS_ACCESS_KEY_ID: AKIA\n',
    ),
    "access-key-input-to-the-action": lambda t: in_job(
        t,
        "disable",
        "          audience: sts.amazonaws.com\n",
        "          audience: sts.amazonaws.com\n          aws-access-key-id: ${{ vars.KEY }}\n",
    ),
    "top-level-permissions": lambda t: t.replace(
        "permissions: {}\n", "permissions:\n  contents: read\n"
    ),
    "top-level-permissions-missing": lambda t: t.replace("permissions: {}\n\n", ""),
    "extra-job-permission": lambda t: in_job(
        t, "disable", "      actions: read\n", "      actions: read\n      deployments: write\n"
    ),
    "contents-write": lambda t: in_job(
        t, "print-oidc-subject", "      contents: read\n", "      contents: write\n"
    ),
    "no-id-token": lambda t: in_job(t, "deploy", "      id-token: write\n", ""),
    "no-environment": lambda t: in_job(
        t, "print-oidc-subject", "    environment: hosted-demo\n", ""
    ),
    "other-environment": lambda t: in_job(
        t, "disable", "    environment: hosted-demo\n", "    environment: staging\n"
    ),
    "environment-as-a-mapping": lambda t: in_job(
        t,
        "deploy",
        "    environment: hosted-demo\n",
        "    environment:\n      name: hosted-demo\n      url: https://x\n",
    ),
    "other-concurrency-group": lambda t: in_job(
        t, "disable", "      group: draftsmith-hosted-demo\n", "      group: draftsmith-disable\n"
    ),
    "cancel-in-progress": lambda t: in_job(
        t, "deploy", "      cancel-in-progress: false\n", "      cancel-in-progress: true\n"
    ),
    "no-concurrency": lambda t: in_job(
        t,
        "print-oidc-subject",
        "    concurrency:\n      group: draftsmith-hosted-demo\n      cancel-in-progress: false\n",
        "",
    ),
    "job-runs-unconditionally": lambda t: in_job(
        t, "disable", "    if: inputs.action == 'disable'\n", ""
    ),
    "job-runs-for-another-action": lambda t: in_job(
        t, "disable", "    if: inputs.action == 'disable'\n", "    if: inputs.action != 'deploy'\n"
    ),
    "job-continue-on-error": lambda t: in_job(
        t,
        "deploy",
        "    timeout-minutes: 75\n",
        "    timeout-minutes: 75\n    continue-on-error: true\n",
    ),
    "job-defaults-shell": lambda t: in_job(
        t,
        "deploy",
        "    timeout-minutes: 75\n",
        "    timeout-minutes: 75\n    defaults:\n      run:\n        shell: sh\n",
    ),
    "workflow-env-narrowing": lambda t: t.replace(
        "env:\n  # R89.", "env:\n  TF_CLI_ARGS_apply: -target=aws_lambda_function.demo\n  # R89."
    ),
    "job-env-narrowing": lambda t: in_job(
        t,
        "deploy",
        '      TF_IN_AUTOMATION: "1"\n',
        '      TF_IN_AUTOMATION: "1"\n      TF_CLI_ARGS_plan: "-target=x"\n',
    ),
    "job-env-tf-var": lambda t: in_job(
        t,
        "disable",
        '      TF_IN_AUTOMATION: "1"\n',
        '      TF_IN_AUTOMATION: "1"\n      TF_VAR_demo_enabled: "true"\n',
    ),
    "job-env-bash-env": lambda t: in_job(
        t,
        "deploy",
        '      TF_IN_AUTOMATION: "1"\n',
        '      TF_IN_AUTOMATION: "1"\n      BASH_ENV: ./x.sh\n',
    ),
    "disable-reads-the-input": lambda t: in_job(
        t,
        "disable",
        '      CUSTOM_DOMAIN_DNS_PENDING: "false"\n',
        "      CUSTOM_DOMAIN_DNS_PENDING: ${{ inputs.custom_domain_dns_pending }}\n",
    ),
    "a-variable-under-another-name": lambda t: in_job(
        t,
        "deploy",
        "      DEMO_STATE_BUCKET: ${{ vars.DEMO_STATE_BUCKET }}\n",
        "      DEMO_STATE_BUCKET: ${{ vars.OTHER_BUCKET }}\n",
    ),
    "github-env-write": lambda t: in_job(
        t,
        "deploy",
        "          set -euo pipefail\n          evidence=",
        "          set -euo pipefail\n"
        '          echo "TF_LOG=x" >> "$GITHUB_ENV"\n'
        "          evidence=",
    ),
    "step-env": lambda t: in_job(
        t,
        "deploy",
        "      - name: Build the archive from the lock (R71)\n",
        "      - name: Build the archive from the lock (R71)\n"
        '        env:\n          SOURCE_DATE_EPOCH: "0"\n',
    ),
    "step-working-directory": lambda t: in_job(
        t,
        "deploy",
        "      - name: Build the archive from the lock (R71)\n",
        "      - name: Build the archive from the lock (R71)\n        working-directory: hosting\n",
    ),
    "step-shell": lambda t: in_job(
        t,
        "deploy",
        "      - name: Live smoke check, L1-L7 (R87)\n",
        "      - name: Live smoke check, L1-L7 (R87)\n        shell: sh\n",
    ),
    "vars-inline-in-run": lambda t: in_job(
        t,
        "deploy",
        '-backend-config="bucket=${DEMO_STATE_BUCKET}"',
        '-backend-config="bucket=${{ vars.DEMO_STATE_BUCKET }}"',
    ),
    "input-inline-in-run": lambda t: in_job(
        t,
        "deploy",
        'if [ "$CUSTOM_DOMAIN_DNS_PENDING" = true ]',
        "if [ ${{ inputs.custom_domain_dns_pending }} = true ]",
    ),
    "an-action-pinned-by-tag": lambda t: in_job(
        t,
        "disable",
        "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0",
        "actions/setup-python@v7.1.0",
    ),
    "an-action-pinned-by-short-sha": lambda t: in_job(
        t,
        "deploy",
        "hashicorp/setup-terraform@dfe3c3f87815947d99a8997f908cb6525fc44e9e",
        "hashicorp/setup-terraform@dfe3c3f",
    ),
    "a-docker-action": lambda t: in_job(
        t,
        "deploy",
        "hashicorp/setup-terraform@dfe3c3f87815947d99a8997f908cb6525fc44e9e",
        "docker://hashicorp/terraform:1.12.2",
    ),
    "a-local-action": lambda t: in_job(
        t,
        "deploy",
        "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0",
        "./.github/actions/python",
    ),
    "persist-credentials-true": lambda t: in_job(
        t,
        "deploy",
        "          persist-credentials: false\n",
        "          persist-credentials: true\n",
    ),
    "persist-credentials-a-string": lambda t: in_job(
        t,
        "disable",
        "          persist-credentials: false\n",
        '          persist-credentials: "false"\n',
    ),
    "persist-credentials-missing": lambda t: in_job(
        t,
        "deploy",
        CHECKOUT_STEP.removesuffix("\n"),
        "      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n",
    ),
    "another-audience": lambda t: in_job(
        t,
        "deploy",
        "          audience: sts.amazonaws.com\n",
        "          audience: sts.example.com\n",
    ),
    "smoke-continue-on-error": lambda t: in_job(
        t,
        "deploy",
        SMOKE_STEP_HEAD,
        SMOKE_STEP_HEAD.replace(
            "        run: |\n", "        continue-on-error: true\n        run: |\n"
        ),
    ),
    "smoke-if": lambda t: in_job(
        t,
        "deploy",
        SMOKE_STEP_HEAD,
        SMOKE_STEP_HEAD.replace("        run: |\n", "        if: always()\n        run: |\n"),
    ),
    "smoke-if-success": lambda t: in_job(
        t,
        "deploy",
        SMOKE_STEP_HEAD,
        SMOKE_STEP_HEAD.replace("        run: |\n", "        if: success()\n        run: |\n"),
    ),
    "gate-if": lambda t: in_job(
        t,
        "print-oidc-subject",
        '        run: python3 -I -c "$R89_GATE_PROGRAM"\n',
        "        if: github.ref == 'refs/heads/main'\n"
        '        run: python3 -I -c "$R89_GATE_PROGRAM"\n',
    ),
    "gate-continue-on-error": lambda t: in_job(
        t,
        "disable",
        '        run: python3 -I -c "$R89_GATE_PROGRAM"\n',
        '        continue-on-error: true\n        run: python3 -I -c "$R89_GATE_PROGRAM"\n',
    ),
    "gate-missing": lambda t: without_gate(t, "disable"),
    "gate-after-checkout": lambda t: in_job(t, "deploy", GATE_STEP, "").replace(
        CHECKOUT_STEP, CHECKOUT_STEP + GATE_STEP, 1
    ),
    "gate-without-its-token": lambda t: in_job(
        t, "deploy", "        env:\n          GH_TOKEN: ${{ github.token }}\n", ""
    ),
    "gate-not-isolated": lambda t: in_job(t, "disable", GATE_RUN, 'python3 -c "$R89_GATE_PROGRAM"'),
    "gate-program-swapped": lambda t: in_job(t, "deploy", GATE_RUN, 'python3 -I -c "print(1)"'),
    "variables-check-missing": lambda t: in_job(
        t,
        "deploy",
        "      - name: The environment's variables are present and well formed\n"
        f"        run: {CHECK_RUN}\n\n",
        "",
    ),
    "a-top-level-env-addition": lambda t: t.replace(
        "  DEMO_VARIABLES_CHECK: |\n", "  EXTRA: x\n  DEMO_VARIABLES_CHECK: |\n"
    ),
    "a-fourth-job": lambda t: (
        t + "\n  extra:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: true\n"
    ),
    "a-yaml-anchor": lambda t: in_job(
        t, "deploy", "    environment: hosted-demo\n", "    environment: &env hosted-demo\n"
    ),
    "print-job-assumes-a-role": lambda t: t.replace(
        "      - name: Print this job's OIDC subject (the sub claim only)\n",
        f"      - uses: {ASSUME}@789683517d297d8e6dae7a179e3ab5483a61a739\n"
        "        with:\n          role-to-assume: ${{ vars.DEMO_DEPLOY_ROLE_ARN }}\n"
        "      - name: Print this job's OIDC subject (the sub claim only)\n",
    ),
}

ORDER_BREAKS: dict[str, Callable[[str], str]] = {
    "smoke-before-apply": lambda t: move_block(
        t,
        "deploy",
        "      - name: Live smoke check, L1-L7 (R87)\n",
        "      - name: terraform plan and apply, demo enabled",
    ),
    "assume-before-gate": lambda t: move_block(
        t, "deploy", ASSUME_STEP_START, "      - name: R89 gate"
    ),
    "assume-before-verify": lambda t: move_block(
        t, "disable", ASSUME_STEP_START, "      - name: Verify the archive the build wrote"
    ),
    "invalidate-after-smoke": lambda t: move_block(
        t,
        "deploy",
        "      - name: Live smoke check, L1-L7 (R87)\n",
        "      - name: Invalidate /static/* on the distribution",
    ),
    "smoke-only-in-a-comment": lambda t: in_job(
        t,
        "deploy",
        SMOKE_LINE,
        '          # python hosting/smoke.py "${arguments[@]}"\n          true\n',
    ),
    "smoke-skipped-by-shell": lambda t: in_job(
        t, "deploy", SMOKE_LINE, "          exit 0\n" + SMOKE_LINE
    ),
    "apply-only-in-a-comment": lambda t: in_job(
        t,
        "deploy",
        "          terraform -chdir=infra/demo apply",
        "          # terraform -chdir=infra/demo apply",
    ),
    "disable-enables": lambda t: in_job(
        t, "disable", '-var "demo_enabled=false"', '-var "demo_enabled=true"'
    ),
    "deploy-applies-an-unverified-archive": lambda t: in_job(
        t,
        "deploy",
        "${GITHUB_WORKSPACE}/dist/draftsmith-lambda.zip",
        "${GITHUB_WORKSPACE}/build/other.zip",
    ),
    "deploy-targets": lambda t: in_job(
        t,
        "deploy",
        '            -var "demo_enabled=true"\n',
        '            -var "demo_enabled=true" -target=aws_lambda_function.demo\n',
    ),
    "verify-skipped": lambda t: in_job(
        t,
        "deploy",
        "        run: python hosting/verify_package.py dist/draftsmith-lambda.zip\n",
        '        run: "true"\n',
    ),
    "invalidation-of-everything": lambda t: in_job(
        t, "deploy", "--paths '/static/*'", "--paths '/*'"
    ),
    "disable-runs-the-smoke-check": lambda t: in_job(
        t,
        "disable",
        "          rm -f infra/demo/demo.tfplan\n",
        "          rm -f infra/demo/demo.tfplan\n"
        "          python hosting/smoke.py --evidence-dir x\n",
    ),
    "aws-changes-outside-terraform": lambda t: in_job(
        t,
        "deploy",
        '          ls "$evidence"\n',
        '          aws lambda put-function-concurrency --function-name "$function_name"'
        " --reserved-concurrent-executions 10\n"
        '          ls "$evidence"\n',
    ),
    "print-job-runs-more": lambda t: in_job(
        t,
        "print-oidc-subject",
        "          python3 -I - <<'PRINT_SUBJECT'\n",
        "          aws sts get-caller-identity\n          python3 -I - <<'PRINT_SUBJECT'\n",
    ),
}

FAILURE_BREAKS: dict[str, Callable[[str], str]] = {
    "or-true-on-smoke": lambda t: in_job(
        t, "deploy", SMOKE_LINE, SMOKE_LINE.replace('"\n', '" || true\n')
    ),
    "set-plus-e-before-plan": lambda t: in_job(
        t,
        "deploy",
        "          terraform -chdir=infra/demo plan",
        "          set +e\n          terraform -chdir=infra/demo plan",
    ),
    "gate-masked": lambda t: in_job(t, "disable", GATE_RUN, GATE_RUN + " || echo skipped"),
    "a-pipe-hides-the-verifier": lambda t: in_job(
        t,
        "deploy",
        "        run: python hosting/verify_package.py dist/draftsmith-lambda.zip\n",
        "        run: python hosting/verify_package.py dist/draftsmith-lambda.zip | cat; true\n",
    ),
}


def real_text() -> str:
    return workflow_text()


class TestTheWorkflowAsReadR86:
    def test_r86_every_property_holds_on_the_file(self) -> None:
        assert file_problems(real_text()) == []

    @pytest.mark.parametrize("case", list(FILE_BREAKS))
    def test_r86_r89_each_property_rejects_a_sample_that_breaks_it(self, case: str) -> None:
        sample = FILE_BREAKS[case](real_text())
        assert sample != real_text()
        assert file_problems(sample) != []

    def test_r86_the_triggers_and_inputs(self) -> None:
        document = load(real_text())
        assert list(document["on"]) == ["workflow_dispatch"]
        inputs = document["on"]["workflow_dispatch"]["inputs"]
        assert inputs["action"]["options"] == list(ACTIONS)
        assert inputs["custom_domain_dns_pending"]["default"] is False

    def test_r86_vars_reach_runs_only_through_job_env(self) -> None:
        """Each ``vars.`` expression in the file is a job env value under its
        own name, or one of the role action's two inputs — never in a script."""
        text = real_text()
        places = []
        document = load(text)
        for name, job in document["jobs"].items():
            for key, value in (job.get("env") or {}).items():
                places += [(name, "env", key) for m in EXPRESSION.findall(value) if "vars." in m]
            for step in job["steps"]:
                for key, value in (step.get("with") or {}).items():
                    places += [
                        (name, "with", key) for m in EXPRESSION.findall(str(value)) if "vars." in m
                    ]
        in_code = sum(line.count("vars.") for line in code_lines(text))
        assert len(places) == in_code == 2 * 7 + 2 * 2
        assert {(n, k) for n, where, k in places if where == "with"} == {
            (job, key) for job in ("deploy", "disable") for key in ("role-to-assume", "aws-region")
        }

    def test_r86_the_variables_check_precedes_every_use_of_a_variable(self) -> None:
        """The two ``with`` uses are in the role step, after the check (step 1)."""
        document = load(real_text())
        for name in ("deploy", "disable"):
            steps = document["jobs"][name]["steps"]
            assume = [i for i, s in enumerate(steps) if str(s.get("uses", "")).startswith(ASSUME)]
            assert steps[1]["run"] == CHECK_RUN and assume and assume[0] > 1

    @pytest.mark.parametrize(
        "line",
        [
            "      # TF_CLI_ARGS_apply: -target=x",
            "  # GITHUB_ENV is written by nothing here",
        ],
    )
    def test_control_a_hidden_option_in_a_comment_sets_nothing(self, line: str) -> None:
        assert file_problems(real_text() + line + "\n") == []

    @pytest.mark.parametrize("before", ['echo "#"', "echo '# x'", "echo a#b"])
    def test_control_a_hash_that_starts_no_comment_hides_nothing(self, before: str) -> None:
        sample = in_job(
            real_text(),
            "deploy",
            '          ls "$evidence"\n',
            f'          {before}; export TF_CLI_ARGS=-x\n          ls "$evidence"\n',
        )
        assert file_problems(sample) == ["the file reads TF_CLI_ARGS from the environment"]

    def test_control_the_hidden_option_scan_sees_one_outside_a_comment(self) -> None:
        sample = in_job(
            real_text(),
            "deploy",
            '          ls "$evidence"\n',
            '          export TF_CLI_ARGS=-x\n          ls "$evidence"\n',
        )
        assert file_problems(sample) == ["the file reads TF_CLI_ARGS from the environment"]


class TestTheWorkflowAsRunR86:
    def test_r86_each_job_runs_its_steps_in_order(self, tmp_path: Path) -> None:
        assert order_problems(real_text(), tmp_path) == []

    def test_r86_the_deploy_run_exactly(self, tmp_path: Path) -> None:
        commands = run_job(real_text(), "deploy", tmp_path).commands
        heads = [joined(c[:3]) if c[0] != "jq" else "jq" for c in commands]
        assert heads[:7] == [
            heads[0],
            heads[1],
            "uses actions/checkout",
            "uses actions/setup-python",
            "python hosting/build_package.py",
            "python hosting/verify_package.py dist/draftsmith-lambda.zip",
            "uses hashicorp/setup-terraform",
        ]
        assert heads[7] == "uses aws-actions/configure-aws-credentials"
        assert commands[-1][:2] == ["python", "hosting/smoke.py"]

    @pytest.mark.parametrize(
        ("variables", "pending", "tail"),
        [
            ({}, False, []),
            ({}, True, []),
            (WITH_DOMAIN, True, ["--custom-domain-dns-pending"]),
            (WITH_DOMAIN, False, ["--custom-domain-url", "https://draftsmith.example.com"]),
        ],
    )
    def test_r86_r87_the_smoke_check_is_given_the_hostname_or_told_it_is_pending(
        self, tmp_path: Path, variables: dict[str, str], pending: bool, tail: list[str]
    ) -> None:
        run = run_job(real_text(), "deploy", tmp_path, variables=variables, pending=pending)
        assert run.passed
        smoke = run.commands[-1]
        assert smoke == [
            "python",
            "hosting/smoke.py",
            "--evidence-dir",
            str(tmp_path / "runner-temp" / "smoke-evidence"),
            "--distribution-url",
            "https://d111111abcdef8.cloudfront.net",
            "--function-url",
            "https://abc.lambda-url.us-east-1.on.aws/",
            *tail,
        ]

    @pytest.mark.parametrize("name", ACTIONS)
    def test_r86_every_failure_fails_the_job_and_stops_it(self, tmp_path: Path, name: str) -> None:
        assert failure_problems(real_text(), name, tmp_path) == []

    @pytest.mark.parametrize("name", ["deploy", "disable"])
    def test_r86_a_failing_action_stops_the_job(self, tmp_path: Path, name: str) -> None:
        for action in (CHECKOUT, ASSUME):
            run = run_job(real_text(), name, tmp_path, fail=f"uses {action}")
            assert not run.passed and run.commands[-1] == ["uses", action]

    @pytest.mark.parametrize("case", list(ORDER_BREAKS))
    def test_r86_the_order_guard_rejects_a_sample(self, tmp_path: Path, case: str) -> None:
        sample = ORDER_BREAKS[case](real_text())
        assert sample != real_text()
        assert order_problems(sample, tmp_path) != []

    @pytest.mark.parametrize("case", list(FAILURE_BREAKS))
    def test_r86_the_failure_guard_rejects_a_sample(self, tmp_path: Path, case: str) -> None:
        sample = FAILURE_BREAKS[case](real_text())
        name = "disable" if case == "gate-masked" else "deploy"
        assert failure_problems(sample, name, tmp_path) != []

    def test_control_a_comment_runs_nothing(self, tmp_path: Path) -> None:
        sample = in_job(
            real_text(),
            "deploy",
            SMOKE_LINE,
            "          # terraform -chdir=infra/demo destroy\n" + SMOKE_LINE,
        )
        assert (
            run_job(sample, "deploy", tmp_path).commands
            == run_job(real_text(), "deploy", tmp_path).commands
        )

    def test_control_the_stubs_record_and_fail_on_demand(self, tmp_path: Path) -> None:
        good = run_job(real_text(), "disable", tmp_path)
        assert good.passed and is_gate(good.commands[0]) and is_check(good.commands[1])
        assert "the environment's variables are present and well formed" in good.output
        failed = run_job(real_text(), "disable", tmp_path, fail=joined(good.commands[0]))
        assert not failed.passed and len(failed.commands) == 1


class TestCiGainsNothingR86:
    def test_r86_ci_yml_has_no_credential_and_no_oidc_permission(self) -> None:
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        document = load(text)
        assert "secrets." not in text
        assert "id-token" not in text
        assert ASSUME not in text
        assert "permissions" not in document
        for name, job in document["jobs"].items():
            assert "permissions" not in job, name
            keys = set(job.get("env") or {})
            for step in job["steps"]:
                keys |= set(step.get("env") or {})
            aws = {k for k in keys if k.startswith("AWS_")}
            if name == "dynamodb":
                assert job["env"]["AWS_ACCESS_KEY_ID"] == "notarealkey"
                assert job["env"]["AWS_SECRET_ACCESS_KEY"] == "notarealsecret"
                assert job["env"]["DRAFTSMITH_DYNAMODB_ENDPOINT"].startswith("http://127.0.0.1:")
            else:
                assert aws == set(), name

    def test_control_the_ci_check_sees_an_oidc_permission(self) -> None:
        text = CI_WORKFLOW.read_text(encoding="utf-8").replace(
            "jobs:\n", "permissions:\n  id-token: write\njobs:\n", 1
        )
        assert "id-token" in text and "permissions" in load(text)


# --- The gate (R89, AC35) ------------------------------------------------------------------------


def gate_source(text: str | None = None) -> str:
    return str(load(text or real_text())["env"]["R89_GATE_PROGRAM"])


@pytest.fixture(scope="module")
def gate_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("gate") / "r89_gate.py"
    path.write_text(gate_source(), encoding="utf-8")
    return path


@pytest.fixture()
def gate(gate_file: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The program's names, imported under another ``__name__`` (it only defines).

    Since 737d2a0, ``fetch`` installs a process-wide opener (harmless in the
    one-shot program); the module's global is restored after each test so
    that it cannot leak into any other test in this process."""
    monkeypatch.setattr(urllib.request, "_opener", urllib.request._opener)
    return runpy.run_path(str(gate_file), run_name="r89_gate")


def environment_response(**changes: Any) -> dict[str, Any]:
    """GitHub's "Get an environment" answer for a compliant ``hosted-demo``."""
    document: dict[str, Any] = {
        "id": 161088068,
        "node_id": "EN_kwDOAAAA",
        "name": ENVIRONMENT,
        "url": "https://api.github.com/repos/owner/draftsmith/environments/hosted-demo",
        "html_url": "https://github.com/owner/draftsmith/deployments/activity_log?environments_filter=hosted-demo",
        "created_at": "2026-12-21T00:00:00Z",
        "updated_at": "2026-12-21T00:00:00Z",
        "can_admins_bypass": True,
        "protection_rules": [
            {
                "id": 3736,
                "node_id": "GA_kwDOAAAA",
                "type": "required_reviewers",
                "prevent_self_review": False,
                "reviewers": [
                    {"type": "User", "reviewer": {"login": "owner", "id": 1, "type": "User"}}
                ],
            },
            {"id": 3755, "node_id": "MDQ6R2F0ZTM3NTU=", "type": "branch_policy"},
        ],
        "deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True},
    }
    document.update(changes)
    return document


def rules(*extra: dict[str, Any], reviewers: Any = None) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if reviewers is not None:
        found.append({"id": 1, "type": "required_reviewers", "reviewers": reviewers})
    return [*found, *extra]


USER = {"type": "User", "reviewer": {"login": "owner", "id": 1}}
TEAM = {"type": "Team", "reviewer": {"slug": "owners", "id": 7}}
WAIT = {"id": 2, "type": "wait_timer", "wait_timer": 30}

GATE_PASSES = {
    "selected-branches": environment_response(),
    "protected-branches": environment_response(
        deployment_branch_policy={"protected_branches": True, "custom_branch_policies": False}
    ),
    "a-team-reviewer": environment_response(protection_rules=rules(reviewers=[TEAM])),
    "a-wait-timer-as-well": environment_response(protection_rules=rules(WAIT, reviewers=[USER])),
    "admins-cannot-bypass": environment_response(can_admins_bypass=False),
}

GATE_FAILS: dict[str, tuple[int, bytes, str]] = {
    "no-protection-rules": (
        200,
        json.dumps(environment_response(protection_rules=[])).encode(),
        "has no required-reviewers protection rule",
    ),
    "protection-rules-absent": (
        200,
        json.dumps(
            {k: v for k, v in environment_response().items() if k != "protection_rules"}
        ).encode(),
        "has no required-reviewers protection rule",
    ),
    "a-wait-timer-only": (
        200,
        json.dumps(environment_response(protection_rules=[WAIT])).encode(),
        "has no required-reviewers protection rule",
    ),
    "an-empty-reviewer-list": (
        200,
        json.dumps(environment_response(protection_rules=rules(reviewers=[]))).encode(),
        "names no reviewer",
    ),
    "reviewers-not-a-list": (
        200,
        json.dumps(environment_response(protection_rules=rules(reviewers={"0": USER}))).encode(),
        "names no reviewer",
    ),
    "a-reviewer-without-identity": (
        200,
        json.dumps(
            environment_response(
                protection_rules=rules(reviewers=[{"type": "User", "reviewer": {}}])
            )
        ).encode(),
        "names no reviewer",
    ),
    "a-reviewer-of-another-type": (
        200,
        json.dumps(
            environment_response(
                protection_rules=rules(reviewers=[{"type": "Bot", "reviewer": {"id": 3}}])
            )
        ).encode(),
        "names no reviewer",
    ),
    "all-branches-null": (
        200,
        json.dumps(environment_response(deployment_branch_policy=None)).encode(),
        "allows deployments from all branches",
    ),
    "all-branches-absent": (
        200,
        json.dumps(
            {k: v for k, v in environment_response().items() if k != "deployment_branch_policy"}
        ).encode(),
        "allows deployments from all branches",
    ),
    "a-policy-restricting-nothing": (
        200,
        json.dumps(
            environment_response(
                deployment_branch_policy={
                    "protected_branches": False,
                    "custom_branch_policies": False,
                }
            )
        ).encode(),
        "restricts nothing",
    ),
    "a-policy-of-strings": (
        200,
        json.dumps(
            environment_response(
                deployment_branch_policy={"protected_branches": "true", "custom_branch_policies": 1}
            )
        ).encode(),
        "restricts nothing",
    ),
    "another-environment": (
        200,
        json.dumps(environment_response(name="production")).encode(),
        "does not describe the environment hosted-demo",
    ),
    "not-json": (200, b"<html>rate limited</html>", "is not JSON"),
    "not-utf-8": (200, b"\xff\xfe{}", "is not JSON"),
    "empty-body": (200, b"", "is not JSON"),
    "a-json-list": (200, b"[]", "is not a JSON object"),
    "not-found": (404, b"", "could not be read (HTTP status 404)"),
    "forbidden": (
        403,
        b'{"message": "Resource not accessible by integration"}',
        "(HTTP status 403)",
    ),
    "server-error": (500, b"", "(HTTP status 500)"),
    "no-answer": (0, b"", "(HTTP status 0)"),
}


class TestTheGateJudgementAC35:
    @pytest.mark.parametrize("case", list(GATE_PASSES))
    def test_ac35_a_gated_environment_passes(self, gate: dict[str, Any], case: str) -> None:
        body = json.dumps(GATE_PASSES[case]).encode()
        assert gate["gate_problems"](200, body) == []

    @pytest.mark.parametrize("case", list(GATE_FAILS))
    def test_ac35_an_ungated_or_unreadable_environment_fails(
        self, gate: dict[str, Any], case: str
    ) -> None:
        status, body, reason = GATE_FAILS[case]
        problems = gate["gate_problems"](status, body)
        assert any(reason in problem for problem in problems), problems

    def test_r89_every_failure_is_named_at_once(self, gate: dict[str, Any]) -> None:
        body = json.dumps(
            environment_response(name="x", protection_rules=[], deployment_branch_policy=None)
        ).encode()
        assert len(gate["gate_problems"](200, body)) == 3

    @pytest.mark.parametrize(
        ("ref", "ok"),
        [
            ("refs/heads/main", True),
            ("refs/heads/feature", False),
            ("refs/heads/main2", False),
            ("refs/tags/main", False),
            ("refs/pull/1/merge", False),
            ("", False),
        ],
    )
    def test_r89_the_run_must_be_on_main(self, gate: dict[str, Any], ref: str, ok: bool) -> None:
        assert (gate["ref_problems"](ref) == []) is ok


class FakeAnswer:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self.body = body
        self.asked: int | None = None

    def read(self, limit: int = -1) -> bytes:
        self.asked = limit
        return self.body if limit < 0 else self.body[:limit]

    def __enter__(self) -> FakeAnswer:
        return self

    def __exit__(self, *_: object) -> None:
        return None


@dataclass
class Opened:
    """What ``urlopen`` was asked, and what it answers (an exception is raised)."""

    answer: Any
    seen: list[tuple[Any, float | None]]


@pytest.fixture()
def opened(monkeypatch: pytest.MonkeyPatch) -> Iterator[Opened]:
    state = Opened(FakeAnswer(200, json.dumps(environment_response()).encode()), [])

    def urlopen(request: Any, timeout: float | None = None) -> Any:
        state.seen.append((request, timeout))
        if isinstance(state.answer, BaseException):
            raise state.answer
        return state.answer

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    yield state


class TestTheGateProgramR89:
    API = "https://api.github.com"
    REPOSITORY = "owner/draftsmith"
    TOKEN = "ghs_job_token_value"

    def environ(self, **changes: str) -> dict[str, str]:
        values = {
            "GITHUB_REPOSITORY": self.REPOSITORY,
            "GITHUB_API_URL": self.API,
            "GH_TOKEN": self.TOKEN,
            "GITHUB_REF": "refs/heads/main",
        }
        values.update(changes)
        return values

    def test_r89_fetch_asks_for_the_environment_with_the_jobs_token(
        self, gate: dict[str, Any], opened: Opened
    ) -> None:
        status, body = gate["fetch"](self.API, self.REPOSITORY, self.TOKEN)
        ((request, timeout),) = opened.seen
        assert status == 200 and json.loads(body)["name"] == ENVIRONMENT
        assert request.full_url == f"{self.API}/repos/{self.REPOSITORY}/environments/hosted-demo"
        assert request.get_method() == "GET"
        assert request.get_header("Authorization") == f"Bearer {self.TOKEN}"
        assert request.get_header("Accept") == "application/vnd.github+json"
        assert timeout == 30
        assert opened.answer.asked == gate["MAX_BODY"] + 1

    def test_r89_fetch_turns_an_http_error_into_its_status(
        self, gate: dict[str, Any], opened: Opened
    ) -> None:
        url = f"{self.API}/x"
        opened.answer = urllib.error.HTTPError(url, 404, "Not Found", Message(), None)
        assert gate["fetch"](self.API, self.REPOSITORY, self.TOKEN) == (404, b"")

    @pytest.mark.parametrize(
        "error",
        [urllib.error.URLError("no route"), TimeoutError(), ConnectionResetError(), ValueError()],
    )
    def test_r89_fetch_turns_no_answer_into_status_0(
        self, gate: dict[str, Any], opened: Opened, error: BaseException
    ) -> None:
        opened.answer = error
        assert gate["fetch"](self.API, self.REPOSITORY, self.TOKEN) == (0, b"")

    def run_main(
        self, gate: dict[str, Any], monkeypatch: pytest.MonkeyPatch, **changes: str
    ) -> tuple[int, str]:
        for name in ("GITHUB_REPOSITORY", "GITHUB_API_URL", "GH_TOKEN", "GITHUB_REF"):
            monkeypatch.delenv(name, raising=False)
        for name, value in self.environ(**changes).items():
            if value != "<unset>":
                monkeypatch.setenv(name, value)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gate["main"]()
        return code, out.getvalue()

    def test_r89_main_passes_a_gated_environment(
        self, gate: dict[str, Any], opened: Opened, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        code, out = self.run_main(gate, monkeypatch)
        assert code == 0
        assert (
            out
            == "R89 gate: ok: hosted-demo requires a reviewer and restricts deployment branches\n"
        )

    @pytest.mark.parametrize(
        ("changes", "reason", "fetched"),
        [
            ({"GITHUB_REF": "refs/heads/feature"}, "the run is not on refs/heads/main", False),
            ({"GITHUB_REPOSITORY": "owner/x/../y"}, "GITHUB_REPOSITORY is not owner/name", False),
            ({"GITHUB_REPOSITORY": "<unset>"}, "GITHUB_REPOSITORY is not owner/name", False),
            (
                {"GITHUB_API_URL": "http://api.github.com"},
                "GITHUB_API_URL is not an https URL",
                False,
            ),
            (
                {"GITHUB_API_URL": "https://evil.example/x?y"},
                "GITHUB_API_URL is not an https URL",
                False,
            ),
            ({"GH_TOKEN": ""}, "the job's token is not available to the gate", False),
        ],
    )
    def test_r89_main_refuses_before_asking(
        self,
        gate: dict[str, Any],
        opened: Opened,
        monkeypatch: pytest.MonkeyPatch,
        changes: dict[str, str],
        reason: str,
        fetched: bool,
    ) -> None:
        code, out = self.run_main(gate, monkeypatch, **changes)
        assert code == 1
        assert f"R89 gate: FAIL: {reason}\n" in out
        assert out.endswith(
            "R89 gate: refusing to run; see docs/HOSTED.md, 'The hosted-demo environment'\n"
        )
        assert (opened.seen != []) is fetched

    @pytest.mark.parametrize("case", ["a-wait-timer-only", "not-found", "no-answer", "not-json"])
    def test_r89_main_fails_the_run_on_each_failing_answer(
        self, gate: dict[str, Any], opened: Opened, monkeypatch: pytest.MonkeyPatch, case: str
    ) -> None:
        status, body, reason = GATE_FAILS[case]
        if status == 0:
            opened.answer = urllib.error.URLError("x")
        elif status != 200:
            opened.answer = urllib.error.HTTPError("u", status, "x", Message(), None)
        else:
            opened.answer = FakeAnswer(status, body)
        code, out = self.run_main(gate, monkeypatch)
        assert code == 1 and reason in out
        assert self.TOKEN not in out

    def test_r89_an_oversized_answer_is_no_answer(
        self, gate: dict[str, Any], opened: Opened, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        padded = environment_response(padding="x" * gate["MAX_BODY"])
        opened.answer = FakeAnswer(200, json.dumps(padded).encode())
        code, out = self.run_main(gate, monkeypatch)
        assert code == 1 and "(HTTP status 0)" in out

    def test_r89_the_token_is_never_printed(
        self, gate: dict[str, Any], opened: Opened, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        outputs = [self.run_main(gate, monkeypatch)[1]]
        opened.answer = FakeAnswer(403, b"")
        outputs.append(self.run_main(gate, monkeypatch)[1])
        outputs.append(self.run_main(gate, monkeypatch, GITHUB_REF="refs/heads/x")[1])
        assert all(self.TOKEN not in out for out in outputs)
        assert "token" not in gate_source().split("def main")[1].split("print(")[1]


def run_gate(environ: dict[str, str], tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """The program as the step runs it: ``python3 -I -c "$R89_GATE_PROGRAM"``."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "R89_GATE_PROGRAM": gate_source(),
        **environ,
    }
    return subprocess.run(
        [
            "bash",
            "--noprofile",
            "--norc",
            "-eo",
            "pipefail",
            "-c",
            GATE_RUN.replace("python3", sys.executable),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


class TestTheGateAsTheStepRunsIt:
    def test_r89_off_main_it_fails_without_asking_anything(self, tmp_path: Path) -> None:
        completed = run_gate(
            {
                "GITHUB_REF": "refs/heads/feature",
                "GITHUB_REPOSITORY": "owner/draftsmith",
                "GITHUB_API_URL": "https://api.github.invalid",
                "GH_TOKEN": "ghs_x",
            },
            tmp_path,
        )
        assert completed.returncode == 1
        assert completed.stdout.splitlines() == [
            "R89 gate: FAIL: the run is not on refs/heads/main",
            "R89 gate: refusing to run; see docs/HOSTED.md, 'The hosted-demo environment'",
        ]

    def test_r89_an_environment_that_cannot_be_read_is_a_failure_not_a_skip(
        self, tmp_path: Path
    ) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        completed = run_gate(
            {
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_REPOSITORY": "owner/draftsmith",
                "GITHUB_API_URL": f"https://127.0.0.1:{port}",
                "GH_TOKEN": "ghs_secret_value",
            },
            tmp_path,
        )
        assert completed.returncode == 1
        assert "could not be read (HTTP status 0)" in completed.stdout
        assert "ghs_secret_value" not in completed.stdout + completed.stderr


# --- The gate program held to the repository's ruff rules and mypy --strict ----------------------


def lint(path: Path, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--config",
            str(REPO_ROOT / "pyproject.toml"),
            str(path),
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def type_check(path: Path, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--strict",
            "--config-file",
            str(REPO_ROOT / "pyproject.toml"),
            "--cache-dir",
            str(cwd / ".mypy_cache"),
            str(path),
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


class TestTheGateProgramIsLintedAndTypedAC35:
    def test_ac35_the_extracted_program_passes_ruff(self, gate_file: Path, tmp_path: Path) -> None:
        completed = lint(gate_file, tmp_path)
        assert completed.returncode == 0, completed.stdout + completed.stderr

    def test_ac35_the_extracted_program_passes_strict_mypy(
        self, gate_file: Path, tmp_path: Path
    ) -> None:
        completed = type_check(gate_file, tmp_path)
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert "Success: no issues found in 1 source file" in completed.stdout

    def test_control_ruff_fails_a_program_that_breaks_the_rules(self, tmp_path: Path) -> None:
        path = tmp_path / "bad_gate.py"
        path.write_text("import os\nimport json\n" + gate_source(), encoding="utf-8")
        completed = lint(path, tmp_path)
        assert completed.returncode == 1 and "F811" in completed.stdout

    def test_control_mypy_fails_an_untyped_program(self, tmp_path: Path) -> None:
        path = tmp_path / "bad_gate.py"
        path.write_text(
            gate_source().replace(
                "def ref_problems(ref: str) -> list[str]:", "def ref_problems(ref):"
            ),
            encoding="utf-8",
        )
        completed = type_check(path, tmp_path)
        assert completed.returncode == 1 and "no-untyped-def" in completed.stdout

    def test_control_the_extraction_is_the_program_the_step_runs(self) -> None:
        source = gate_source()
        assert source.startswith('"""R89: fail the run unless `hosted-demo`')
        assert source.rstrip().endswith("sys.exit(main())")
        assert "\n    " not in source.split('"""', 2)[2].split("\nimport")[0]
        compile(source, "r89_gate", "exec")


# --- The variables check and the subject printer -------------------------------------------------


def variables_check(environ: dict[str, str], tmp_path: Path) -> subprocess.CompletedProcess[str]:
    program = str(load(real_text())["env"]["DEMO_VARIABLES_CHECK"])
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", CHECK_RUN],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin", "DEMO_VARIABLES_CHECK": program, **environ},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


BAD_VALUES = {
    "DEMO_AWS_REGION": ["us-east-1; touch pwned", "US-EAST-1", "useast1", "us-east-1\n"],
    "DEMO_DEPLOY_ROLE_ARN": [
        "arn:aws:iam::12345678901:role/x",
        "arn:aws:iam::123456789012:user/x",
        "arn:aws:iam::123456789012:role/$(touch pwned)",
    ],
    "DEMO_STATE_BUCKET": ["Bucket", "z9", "bucket name"],
    "DEMO_EXECUTION_ROLE_ARN": ["role/x"],
    "DEMO_ORIGIN_ACCESS_CONTROL_ID": ["e2qwruhapomqzl", "E2 Q"],
    "DEMO_CUSTOM_DOMAIN": ["Draftsmith.Example.com", "https://draftsmith.example.com", "qq"],
    "DEMO_ACM_CERTIFICATE_ARN": [
        "arn:aws:acm:eu-west-1:123456789012:certificate/abc",
        "arn:aws:acm:us-east-1:123456789012:certificate/",
    ],
}


class TestTheVariablesCheckR86:
    @pytest.mark.parametrize(
        ("changes", "pending"),
        [({}, "false"), ({}, "true"), (WITH_DOMAIN, "false"), (WITH_DOMAIN, "true")],
    )
    def test_r86_well_formed_variables_pass(
        self, tmp_path: Path, changes: dict[str, str], pending: str
    ) -> None:
        environ = {**VALID_VARS, **changes, "CUSTOM_DOMAIN_DNS_PENDING": pending}
        completed = variables_check(environ, tmp_path)
        assert completed.returncode == 0, completed.stdout
        assert completed.stdout == "the environment's variables are present and well formed\n"

    @pytest.mark.parametrize(
        ("name", "value"), [(n, v) for n, values in BAD_VALUES.items() for v in values]
    )
    def test_r86_a_malformed_variable_fails_and_is_named_not_printed(
        self, tmp_path: Path, name: str, value: str
    ) -> None:
        environ = {**VALID_VARS, **WITH_DOMAIN, "CUSTOM_DOMAIN_DNS_PENDING": "false", name: value}
        completed = variables_check(environ, tmp_path)
        assert completed.returncode == 1
        assert f"variable {name} does not have the expected shape" in completed.stdout
        assert value.strip() not in completed.stdout + completed.stderr
        assert not (tmp_path / "pwned").exists()

    @pytest.mark.parametrize("name", DEMO_VARIABLES[:5])
    def test_r86_a_missing_required_variable_fails(self, tmp_path: Path, name: str) -> None:
        environ = {**VALID_VARS, "CUSTOM_DOMAIN_DNS_PENDING": "false", name: ""}
        completed = variables_check(environ, tmp_path)
        assert completed.returncode == 1 and f"variable {name} is not set" in completed.stdout

    @pytest.mark.parametrize(
        ("changes", "reason"),
        [
            (
                {"DEMO_CUSTOM_DOMAIN": "draftsmith.example.com"},
                "set without DEMO_ACM_CERTIFICATE_ARN",
            ),
            (
                {"DEMO_ACM_CERTIFICATE_ARN": WITH_DOMAIN["DEMO_ACM_CERTIFICATE_ARN"]},
                "set without DEMO_CUSTOM_DOMAIN",
            ),
            ({"CUSTOM_DOMAIN_DNS_PENDING": "yes"}, "neither true nor false"),
            ({"CUSTOM_DOMAIN_DNS_PENDING": ""}, "neither true nor false"),
        ],
    )
    def test_r86_the_pairings_and_the_input(
        self, tmp_path: Path, changes: dict[str, str], reason: str
    ) -> None:
        environ = {**VALID_VARS, "CUSTOM_DOMAIN_DNS_PENDING": "false", **changes}
        completed = variables_check(environ, tmp_path)
        assert completed.returncode == 1 and reason in completed.stdout


def subject_printer() -> str:
    run = load(real_text())["jobs"]["print-oidc-subject"]["steps"][1]["run"]
    body = run.split("<<'PRINT_SUBJECT'\n", 1)[1]
    program, _, after = body.partition("\nPRINT_SUBJECT\n")
    assert after == ""
    return program


def oidc_token(claims: dict[str, Any]) -> str:
    def part(value: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    return f"{part({'alg': 'RS256'})}.{part(claims)}.c2lnbmF0dXJl"


SUBJECT = "repo:owner/draftsmith:environment:hosted-demo"
BEARER = "request-bearer-value"


class TestTheSubjectPrinterR86h:
    def print_subject(
        self,
        monkeypatch: pytest.MonkeyPatch,
        answer: Any,
        url: str = "https://token.actions.githubusercontent.com/x?api-version=2.0",
    ) -> tuple[int, str, list[Any]]:
        seen: list[Any] = []

        def urlopen(request: Any, timeout: float | None = None) -> Any:
            seen.append(request)
            if isinstance(answer, BaseException):
                raise answer
            return answer

        monkeypatch.setattr(urllib.request, "urlopen", urlopen)
        monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", url)
        monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", BEARER)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), pytest.raises(SystemExit) as stopped:
            exec(compile(subject_printer(), "print_subject", "exec"), {"__name__": "__main__"})
        return int(stopped.value.code or 0), out.getvalue(), seen

    def test_r86h_prints_only_the_sub_claim(self, monkeypatch: pytest.MonkeyPatch) -> None:
        token = oidc_token(
            {"sub": SUBJECT, "aud": "sts.amazonaws.com", "repository": "owner/draftsmith"}
        )
        answer = FakeAnswer(200, json.dumps({"count": 1, "value": token}).encode())
        code, out, seen = self.print_subject(monkeypatch, answer)
        assert code == 0
        assert out == f"OIDC subject (github_oidc_subjects): {SUBJECT}\n"
        (request,) = seen
        assert request.full_url.endswith("?api-version=2.0&audience=sts.amazonaws.com")
        assert request.get_header("Authorization") == f"Bearer {BEARER}"
        assert token not in out and BEARER not in out

    def test_r86h_a_url_without_a_query_gets_one(self, monkeypatch: pytest.MonkeyPatch) -> None:
        answer = FakeAnswer(200, json.dumps({"value": oidc_token({"sub": SUBJECT})}).encode())
        _, _, seen = self.print_subject(monkeypatch, answer, url="https://t.example/token")
        assert seen[0].full_url == "https://t.example/token?audience=sts.amazonaws.com"

    @pytest.mark.parametrize(
        ("answer", "reason"),
        [
            (urllib.error.URLError("x"), "could not be obtained or decoded"),
            (FakeAnswer(200, b"not json"), "could not be obtained or decoded"),
            (FakeAnswer(200, b'{"value": "one-part"}'), "could not be obtained or decoded"),
            (
                FakeAnswer(200, json.dumps({"value": oidc_token({"aud": "x"})}).encode()),
                "could not be obtained",
            ),
            (
                FakeAnswer(200, json.dumps({"value": oidc_token({"sub": "a\nb"})}).encode()),
                "is not a printable string",
            ),
            (FakeAnswer(200, json.dumps({"value": oidc_token({"sub": ""})}).encode()), "printable"),
            (FakeAnswer(200, json.dumps({"value": oidc_token({"sub": 7})}).encode()), "printable"),
        ],
    )
    def test_r86h_a_bad_answer_fails_without_printing_a_token(
        self, monkeypatch: pytest.MonkeyPatch, answer: Any, reason: str
    ) -> None:
        code, out, _ = self.print_subject(monkeypatch, answer)
        assert code == 1 and reason in out
        assert BEARER not in out and "eyJ" not in out and out.count("\n") == 1

    def test_r86h_without_id_token_permission_it_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        code, out, seen = self.print_subject(monkeypatch, FakeAnswer(200, b""), url="")
        assert code == 1 and "needs id-token: write" in out and seen == []

    def test_r86h_the_step_as_bash_runs_it(self, tmp_path: Path) -> None:
        """The heredoc reaches Python intact: run as the step, with no token
        URL, it fails with its own message."""
        step = load(real_text())["jobs"]["print-oidc-subject"]["steps"][1]["run"]
        script = tmp_path / "step.sh"
        script.write_text(step.replace("python3 -I -", f"{sys.executable} -I -"), encoding="utf-8")
        completed = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
            cwd=tmp_path,
            env={"PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert completed.returncode == 1
        assert completed.stdout == (
            "print-oidc-subject: FAIL: no OIDC token can be requested"
            " (the job needs id-token: write)\n"
        )


# --- S57: the gate follows no redirect, and sends its token once ---------------------------------


class Recorder(http.server.BaseHTTPRequestHandler):
    """A loopback stand-in for the API: answers ``status`` (with ``location``
    for a 3xx) and records every request's path and Authorization header."""

    status = 200
    location = ""
    seen: list[tuple[str, str | None]]

    def do_GET(self) -> None:
        self.seen.append((self.path, self.headers.get("Authorization")))
        self.send_response(self.status)
        if 300 <= self.status < 400:
            self.send_header("Location", self.location)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps(environment_response()).encode()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        return


@contextlib.contextmanager
def recorder(status: int, location: str = "") -> Iterator[tuple[str, list[Any]]]:
    seen: list[tuple[str, str | None]] = []
    handler = type("Handler", (Recorder,), {"status": status, "location": location, "seen": seen})
    server = http.server.HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", seen
    finally:
        server.shutdown()
        server.server_close()


TOKEN = "ghs_redirect_probe_token"
PATH = "/repos/owner/draftsmith/environments/hosted-demo"


class TestTheGateFollowsNoRedirectS57:
    """``fetch`` is called with a loopback ``http://`` API URL; ``main()``
    refuses any URL but ``https://`` before fetching, which is tested above."""

    @pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
    def test_s57_a_redirect_fails_the_gate_and_the_token_goes_once(
        self, gate: dict[str, Any], status: int
    ) -> None:
        with (
            recorder(200) as (target, elsewhere),
            recorder(status, f"{target}{PATH}") as (
                api,
                seen,
            ),
        ):
            answer = gate["fetch"](api, "owner/draftsmith", TOKEN)
        assert answer == (status, b"")
        assert seen == [(PATH, f"Bearer {TOKEN}")]
        assert elsewhere == []
        problems = gate["gate_problems"](*answer)
        assert problems == [f"the environment hosted-demo could not be read (HTTP status {status})"]

    def test_s57_a_redirect_within_the_same_server_is_not_followed_either(
        self, gate: dict[str, Any]
    ) -> None:
        with recorder(301, "/repositories/1/environments/hosted-demo") as (api, seen):
            answer = gate["fetch"](api, "owner/draftsmith", TOKEN)
        assert answer == (301, b"")
        assert seen == [(PATH, f"Bearer {TOKEN}")]

    def test_s57_control_a_200_still_passes(self, gate: dict[str, Any]) -> None:
        with recorder(200) as (api, seen):
            status, body = gate["fetch"](api, "owner/draftsmith", TOKEN)
        assert status == 200 and seen == [(PATH, f"Bearer {TOKEN}")]
        assert gate["gate_problems"](status, body) == []

    def test_s57_control_plain_urllib_would_follow_and_resend_the_token(self) -> None:
        """The premise of S57: without the gate's handler, urllib follows the
        redirect and sends the Authorization header again, to the new URL."""
        with (
            recorder(200) as (target, elsewhere),
            recorder(302, f"{target}/elsewhere") as (
                api,
                seen,
            ),
        ):
            opener = urllib.request.build_opener()
            request = urllib.request.Request(
                f"{api}{PATH}", headers={"Authorization": f"Bearer {TOKEN}"}
            )
            with opener.open(request, timeout=10) as response:
                assert response.status == 200
        assert seen == [(PATH, f"Bearer {TOKEN}")]
        assert elsewhere == [("/elsewhere", f"Bearer {TOKEN}")]

    def test_s57_the_opener_the_gate_installs_does_not_outlive_the_test(self) -> None:
        assert urllib.request._opener is None or not any(
            type(handler).__name__ == "RefuseRedirects"
            for handler in urllib.request._opener.handlers
        )
