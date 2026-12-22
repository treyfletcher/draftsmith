"""R86, R83 and R87: what the deploy workflow's commands say, not only their order.

``tests/test_r86_r89_deploy_workflow.py`` runs each job against stub tools and
checks which commands run and in what order. Nothing held most of their
arguments: a ``disable`` job reading its state from another key (so the kill
switch would plan a second demo instead of stopping the first), an ``init``
without the committed provider lock, a plan that skips the state lock or
passes the deploy role as the execution role, all passed the suite. Here every
``terraform`` and ``aws`` command of both jobs is pinned as a whole, with the
actions they use and everything a run prints; and every AWS call is held
against the deploy policy the bootstrap renders, in each of R92's stages, so
a call the role may not make is found before the first deploy is.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import pytest

from .policy_rules import STAGES, as_list, render_deploy, statements
from .test_r86_r89_deploy_workflow import (
    VALID_VARS,
    WITH_DOMAIN,
    everywhere,
    in_job,
    joined,
    run_job,
    workflow_text,
)

TF = ["terraform", "-chdir=infra/demo"]
QUIET = ["-input=false", "-no-color"]
FUNCTION = "draftsmith-demo"
DISTRIBUTION = "EDFDVBD6EXAMPLE"
OUTPUT_JSON = ["--output", "json"]


def expected_init() -> list[str]:
    settings = {
        "bucket": VALID_VARS["DEMO_STATE_BUCKET"],
        "key": "demo/terraform.tfstate",
        "workspace_key_prefix": "demo/workspaces",
        "region": VALID_VARS["DEMO_AWS_REGION"],
        "use_lockfile": "true",
        "encrypt": "true",
    }
    return [
        *TF,
        "init",
        *QUIET,
        "-lockfile=readonly",
        *(f"-backend-config={key}={value}" for key, value in settings.items()),
    ]


def expected_plan(name: str, workspace: Path, variables: dict[str, str]) -> list[str]:
    values = {**VALID_VARS, **variables}
    given = {
        "aws_region": values["DEMO_AWS_REGION"],
        "package_path": f"{workspace}/dist/draftsmith-lambda.zip",
        "execution_role_arn": values["DEMO_EXECUTION_ROLE_ARN"],
        "origin_access_control_id": values["DEMO_ORIGIN_ACCESS_CONTROL_ID"],
        "custom_domain": values["DEMO_CUSTOM_DOMAIN"],
        "acm_certificate_arn": values["DEMO_ACM_CERTIFICATE_ARN"],
        "demo_enabled": "true" if name == "deploy" else "false",
    }
    arguments = [part for key, value in given.items() for part in ("-var", f"{key}={value}")]
    return [*TF, "plan", *QUIET, "-lock-timeout=5m", "-out=demo.tfplan", *arguments]


APPLY = [*TF, "apply", *QUIET, "-lock-timeout=5m", "demo.tfplan"]
#: After the apply, ``deploy`` only.
READ_BACK = [
    [*TF, "output", "-no-color", "-json"],
    [*TF, "show", "-no-color", "-json", "demo.tfplan"],
]
INVALIDATE = [
    [
        *("aws", "cloudfront", "create-invalidation", "--distribution-id", DISTRIBUTION),
        *("--paths", "/static/*", "--query", "Invalidation.Id", "--output", "text"),
    ],
    [
        *("aws", "cloudfront", "wait", "invalidation-completed"),
        *("--distribution-id", DISTRIBUTION, "--id", "I2J0I21PCUYOIK"),
    ],
]
#: Each evidence document and the read-only call that must write it (R87).
FETCHES = {
    "function-url-config.json": ["lambda", "get-function-url-config", "--function-name", FUNCTION],
    "function-policy.json": ["lambda", "get-policy", "--function-name", FUNCTION],
    "function-configuration.json": [
        *("lambda", "get-function-configuration", "--function-name", FUNCTION),
    ],
    "function-concurrency.json": [
        *("lambda", "get-function-concurrency", "--function-name", FUNCTION),
    ],
    "table.json": ["dynamodb", "describe-table", "--table-name", f"{FUNCTION}-sessions"],
    "table-ttl.json": [
        *("dynamodb", "describe-time-to-live", "--table-name", f"{FUNCTION}-sessions"),
    ],
    "log-groups.json": [
        *("logs", "describe-log-groups", "--log-group-name-prefix", f"/aws/lambda/{FUNCTION}"),
    ],
}
ACTIONS_USED = [
    "actions/checkout",
    "actions/setup-python",
    "hashicorp/setup-terraform",
    "aws-actions/configure-aws-credentials",
]
CHECKED = "the environment's variables are present and well formed"
PRINTED = {
    "deploy": [
        CHECKED,
        "invalidated /static/*",
        *sorted([*FETCHES, "outputs.json", "variables.json"]),
    ],
    "disable": [CHECKED],
}


def argument_problems(text: str, tmp_path: Path) -> list[str]:
    """Every way the two jobs' commands, actions or output differ from the pinned ones."""
    problems = []
    for name in ("deploy", "disable"):
        for variables in ({}, WITH_DOMAIN):
            run = run_job(text, name, tmp_path, variables=variables)
            expected = [
                expected_init(),
                expected_plan(name, tmp_path / "workspace", variables),
                APPLY,
            ]
            if name == "deploy":
                fetches = [["aws", *call, *OUTPUT_JSON] for call in FETCHES.values()]
                expected += [*READ_BACK, *INVALIDATE, *fetches]
            found = [c for c in run.commands if c[0] in {"terraform", "aws"}]
            problems += [f"{name} runs `{joined(c)}`" for c in found if c not in expected]
            problems += [f"{name} never runs `{joined(c)}`" for c in expected if c not in found]
            if len(found) != len(expected):
                problems.append(f"{name} runs {len(found)} commands, not {len(expected)}")
            used = [c[1] for c in run.commands if c[0] == "uses"]
            if used != ACTIONS_USED:
                problems.append(f"{name} uses {used}")
            if run.output.splitlines() != PRINTED[name]:
                problems.append(f"{name} prints other lines to the public log")
    written = {
        file: call.split()
        for call, file in re.findall(
            r'^ +aws (.+?) --output json > "\$evidence/([a-z-]+\.json)"$', text, re.M
        )
    }
    if {file: call[:2] for file, call in written.items()} != {
        file: call[:2] for file, call in FETCHES.items()
    }:
        problems.append("an evidence document is written by another call")
    if "jq '.variables' \"${RUNNER_TEMP}/plan.json\" > \"$evidence/variables.json\"" not in text:
        problems.append("variables.json is not the applied plan's variables")
    return problems


def in_disable(old: str, new: str) -> Callable[[str], str]:
    return lambda text: in_job(text, "disable", old, new)


def in_deploy(old: str, new: str) -> Callable[[str], str]:
    return lambda text: in_job(text, "deploy", old, new)


LISTING = '          ls "$evidence"\n'
ARGUMENT_BREAKS: dict[str, Callable[[str], str]] = {
    "disable-reads-another-state": in_disable(
        "key=demo/terraform.tfstate", "key=demo/disable.tfstate"
    ),
    "the-provider-lock-is-not-enforced": in_deploy(" -lockfile=readonly", ""),
    "the-state-is-not-locked": in_deploy("use_lockfile=true", "use_lockfile=false"),
    "the-plan-skips-the-lock": in_disable("plan -input=false", "plan -lock=false -input=false"),
    "the-state-is-not-encrypted": in_deploy("encrypt=true", "encrypt=false"),
    "workspaces-are-listed-outside-demo": lambda text: everywhere(
        text, '            -backend-config="workspace_key_prefix=demo/workspaces" \\\n', ""
    ),
    "the-deploy-role-as-the-execution-role": in_deploy(
        "execution_role_arn=${DEMO_EXECUTION_ROLE_ARN}",
        "execution_role_arn=${DEMO_DEPLOY_ROLE_ARN}",
    ),
    "disable-drops-the-hostname": in_disable(
        '            -var "custom_domain=${DEMO_CUSTOM_DOMAIN:-}" \\\n', ""
    ),
    "a-raised-ceiling": in_deploy(
        '-var "demo_enabled=true"', '-var "reserved_concurrency=10" -var "demo_enabled=true"'
    ),
    "the-log-prints-the-evidence": in_deploy(LISTING, '          cat "$evidence"/*.json\n'),
    "the-log-prints-the-environment": in_deploy(LISTING, "          printenv\n"),
    "the-plan-is-uploaded": in_deploy(
        "      - name: Live smoke check",
        f"      - uses: actions/upload-artifact@{'a' * 40}\n"
        "        with:\n          path: infra/demo\n\n      - name: Live smoke check",
    ),
    "evidence-files-swapped": lambda text: (
        text.replace("$evidence/table.json", "$evidence/x")
        .replace("$evidence/table-ttl.json", "$evidence/table.json")
        .replace("$evidence/x", "$evidence/table-ttl.json")
    ),
    "variables-from-another-key": in_deploy("jq '.variables'", "jq '.planned_values'"),
}


class TestTheCommandsAreExactR86:
    def test_r86_every_argument_action_and_printed_line(self, tmp_path: Path) -> None:
        assert argument_problems(workflow_text(), tmp_path) == []

    @pytest.mark.parametrize("case", list(ARGUMENT_BREAKS))
    def test_r86_control_a_sample_that_changes_one_is_seen(
        self, tmp_path: Path, case: str
    ) -> None:
        sample = ARGUMENT_BREAKS[case](workflow_text())
        assert sample != workflow_text()
        assert argument_problems(sample, tmp_path) != []


# --- The workflow against the deploy role (R83, R92) ------------------------------------------

#: What each AWS CLI call of the workflow is authorized as.
CLI_ACTIONS = {
    ("cloudfront", "create-invalidation"): "cloudfront:CreateInvalidation",
    ("cloudfront", "wait"): "cloudfront:GetInvalidation",
    ("lambda", "get-function-url-config"): "lambda:GetFunctionUrlConfig",
    ("lambda", "get-policy"): "lambda:GetPolicy",
    ("lambda", "get-function-configuration"): "lambda:GetFunctionConfiguration",
    ("lambda", "get-function-concurrency"): "lambda:GetFunctionConcurrency",
    ("dynamodb", "describe-table"): "dynamodb:DescribeTable",
    ("dynamodb", "describe-time-to-live"): "dynamodb:DescribeTimeToLive",
    ("logs", "describe-log-groups"): "logs:DescribeLogGroups",
}
#: What Terraform calls, read from the AWS provider's source at v6.75.0 (the
#: seven resources' create, read, update, wait and tag paths, and the four
#: policy lookups) and from the S3 backend's at v1.12.2.
TERRAFORM_ACTIONS = {
    "sts:GetCallerIdentity",
    *(f"s3:{a}" for a in ("ListBucket", "GetObject", "PutObject", "DeleteObject")),
    "iam:PassRole",
    *(
        f"lambda:{a}"
        for a in (
            *("CreateFunction", "GetFunction", "GetFunctionConfiguration"),
            *("GetFunctionCodeSigningConfig", "ListVersionsByFunction", "UpdateFunctionCode"),
            *("UpdateFunctionConfiguration", "PutFunctionConcurrency"),
            *("CreateFunctionUrlConfig", "GetFunctionUrlConfig", "UpdateFunctionUrlConfig"),
            *("AddPermission", "RemovePermission", "GetPolicy", "TagResource", "ListTags"),
        )
    ),
    *(
        f"dynamodb:{a}"
        for a in (
            *("CreateTable", "DescribeTable", "UpdateTable", "DescribeTimeToLive"),
            *("UpdateTimeToLive", "DescribeContinuousBackups", "ListTagsOfResource"),
            "TagResource",
        )
    ),
    *(
        f"logs:{a}"
        for a in (
            *("CreateLogGroup", "PutRetentionPolicy", "DescribeLogGroups"),
            *("ListTagsForResource", "TagResource"),
        )
    ),
    *(
        f"cloudfront:{a}"
        for a in (
            *("ListCachePolicies", "GetCachePolicy", "ListOriginRequestPolicies"),
            *("GetOriginRequestPolicy", "ListResponseHeadersPolicies", "GetResponseHeadersPolicy"),
            *("GetDistribution", "UpdateDistribution", "ListTagsForResource"),
        )
    ),
}


def granted(document: dict[str, Any], action: str) -> bool:
    return any(
        fnmatchcase(action, pattern)
        for statement in statements(document)
        if statement["Effect"] == "Allow"
        for pattern in as_list(statement["Action"])
    )


def ungranted(document: dict[str, Any], commands: list[list[str]]) -> list[str]:
    """The actions the workflow needs that ``document`` does not name at all."""
    needed = TERRAFORM_ACTIONS | {CLI_ACTIONS[(c[1], c[2])] for c in commands if c[0] == "aws"}
    return sorted(action for action in needed if not granted(document, action))


class TestTheDeployRoleAllowsTheWorkflowR83:
    @pytest.mark.parametrize("stage", list(STAGES))
    def test_r83_every_call_is_granted_in_every_rendering(self, tmp_path: Path, stage: str) -> None:
        commands = run_job(workflow_text(), "deploy", tmp_path).commands
        document = render_deploy(STAGES[stage])
        assert ungranted(document, commands) == []
        # Creating the distribution is granted before pinning, and only then (R92).
        pinned = bool(STAGES[stage].distribution_id)
        assert granted(document, "cloudfront:CreateDistribution") is not pinned

    def test_r83_control_a_missing_grant_is_named(self, tmp_path: Path) -> None:
        commands = run_job(workflow_text(), "deploy", tmp_path).commands
        document = render_deploy(next(iter(STAGES.values())))
        for statement in document["Statement"]:
            statement["Action"] = [
                a for a in as_list(statement["Action"]) if a != "cloudfront:GetInvalidation"
            ]
        assert ungranted(document, commands) == ["cloudfront:GetInvalidation"]
