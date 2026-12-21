"""The bootstrap's three policy documents, rendered and judged (R81-R84, R92; AC29, AC34).

Two halves, kept apart on purpose:

* **Rendering by R81's rule**, written from the spec's sentence and not from
  ``iam.tf``: every ``${name}`` is replaced by a JSON value — a string's
  contents inside a string, or a JSON array for ``${github_oidc_subjects}`` —
  and the deploy document then loses ``CreateTaggedDistribution`` and
  ``TagDistributionOnCreate`` (S53, 2026-12-21) when ``distribution_id`` is
  set and ``DemoCertificateRead`` when ``custom_domain`` is empty; before
  pinning the distribution renders as ``*``. The tests also
  evaluate ``iam.tf``'s own expressions (``tests/hcl_eval.py``) and require the
  two renderings to agree.
* **Judging**: pure functions that return a list of problems for a rendered
  document. They are written from R82, R83, R84 and R92 — the action lists
  below are the spec's, typed out again, not read from the templates — and
  each is also run against deliberately violating documents, so an empty
  list from the real policy means the rule looked and found nothing.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
POLICIES = REPO_ROOT / "infra" / "bootstrap" / "policies"

DEPLOY_TEMPLATE = POLICIES / "deploy-role.json.tftpl"
TRUST_TEMPLATE = POLICIES / "deploy-trust.json.tftpl"
EXECUTION_TEMPLATE = POLICIES / "execution-role.json.tftpl"

PLACEHOLDER = re.compile(r"\$\{([^}]*)\}")
ARRAY_PLACEHOLDERS = frozenset({"github_oidc_subjects"})
CREATE_SID = "CreateTaggedDistribution"
TAG_ON_CREATE_SID = "TagDistributionOnCreate"
CERTIFICATE_SID = "DemoCertificateRead"


@dataclass(frozen=True)
class Context:
    """The values a bootstrap application supplies."""

    partition: str = "aws"
    region: str = "us-east-1"
    account_id: str = "123456789012"
    name_prefix: str = "draftsmith-demo"
    distribution_id: str = ""
    custom_domain: str = ""

    @property
    def pinned(self) -> bool:
        return self.distribution_id != ""

    @property
    def hostname(self) -> bool:
        return self.custom_domain != ""

    @property
    def state_bucket(self) -> str:
        return f"{self.name_prefix}-tfstate-{self.account_id}"

    @property
    def execution_role_arn(self) -> str:
        return f"arn:{self.partition}:iam::{self.account_id}:role/{self.name_prefix}-exec"

    @property
    def origin_access_control_id(self) -> str:
        return "E2OACEXAMPLE01"

    @property
    def certificate_arn(self) -> str:
        if not self.hostname:
            return ""
        certificate = "certificate/0bd1f2c3-1111-2222-3333-444455556666"
        return f"arn:{self.partition}:acm:us-east-1:{self.account_id}:{certificate}"

    @property
    def oidc_provider_arn(self) -> str:
        return (
            f"arn:{self.partition}:iam::{self.account_id}:oidc-provider/"
            "token.actions.githubusercontent.com"
        )

    def arn(self, service: str, resource: str, *, region: bool = True) -> str:
        where = self.region if region else ""
        return f"arn:{self.partition}:{service}:{where}:{self.account_id}:{resource}"

    def deploy_values(self) -> dict[str, Any]:
        return {
            "partition": self.partition,
            "region": self.region,
            "account_id": self.account_id,
            "name_prefix": self.name_prefix,
            "state_bucket": self.state_bucket,
            "execution_role_arn": self.execution_role_arn,
            "origin_access_control_id": self.origin_access_control_id,
            "certificate_arn": self.certificate_arn,
            "distribution_id": self.distribution_id if self.pinned else "*",
        }

    def execution_values(self) -> dict[str, Any]:
        return {
            "partition": self.partition,
            "region": self.region,
            "account_id": self.account_id,
            "name_prefix": self.name_prefix,
        }


#: The four stages R81 asks to render: pinned or not, hostname or not.
STAGES = {
    "first-application": Context(),
    "first-application-hostname": Context(custom_domain="draftsmith.example.com"),
    "pinned": Context(distribution_id="E1DEMODIST0001"),
    "pinned-hostname": Context(
        distribution_id="E1DEMODIST0001", custom_domain="draftsmith.example.com"
    ),
}

SUBJECTS = ["repo:owner/draftsmith:environment:hosted-demo"]


# --- Rendering by R81's rule --------------------------------------------------------


def placeholders(text: str) -> list[str]:
    return PLACEHOLDER.findall(text)


def render_text(text: str, values: Mapping[str, Any]) -> str:
    """Substitute every placeholder with a JSON value, as R81 says."""
    if "%{" in text:
        raise AssertionError("a template directive: R81 allows none")
    if "$${" in text:
        raise AssertionError("an escaped ${: not a placeholder, and R81's rule has no case for it")

    def substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise KeyError(f"no value for ${{{name}}}")
        value = values[name]
        if name in ARRAY_PLACEHOLDERS:
            if not isinstance(value, list):
                raise TypeError(f"${{{name}}} takes a JSON array")
            return json.dumps(value)
        encoded = json.dumps(str(value))
        return encoded[1:-1]

    return PLACEHOLDER.sub(substitute, text)


def drop_sids(document: dict[str, Any], context: Context) -> dict[str, Any]:
    dropped = set()
    if context.pinned:
        dropped |= {CREATE_SID, TAG_ON_CREATE_SID}
    if not context.hostname:
        dropped.add(CERTIFICATE_SID)
    result = copy.deepcopy(document)
    result["Statement"] = [s for s in result["Statement"] if s.get("Sid") not in dropped]
    return result


def render_deploy(context: Context, template: str | None = None) -> dict[str, Any]:
    text = DEPLOY_TEMPLATE.read_text(encoding="utf-8") if template is None else template
    return drop_sids(json.loads(render_text(text, context.deploy_values())), context)


def render_trust(context: Context, subjects: list[str] = SUBJECTS) -> dict[str, Any]:
    text = TRUST_TEMPLATE.read_text(encoding="utf-8")
    values = {"oidc_provider_arn": context.oidc_provider_arn, "github_oidc_subjects": subjects}
    return json.loads(render_text(text, values))


def render_execution(context: Context) -> dict[str, Any]:
    text = EXECUTION_TEMPLATE.read_text(encoding="utf-8")
    return json.loads(render_text(text, context.execution_values()))


# --- Common shape ----------------------------------------------------------------------


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def statements(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    return list(document.get("Statement", []))


def shape_problems(document: Mapping[str, Any]) -> list[str]:
    problems = []
    if document.get("Version") != "2012-10-17":
        problems.append("Version is not 2012-10-17")
    if set(document) != {"Version", "Statement"}:
        problems.append(f"top-level keys {sorted(document)}")
    sids = [statement.get("Sid") for statement in statements(document)]
    if len(sids) != len(set(sids)):
        problems.append("duplicate Sid")
    for statement in statements(document):
        sid = statement.get("Sid")
        if statement.get("Effect") != "Allow":
            problems.append(f"{sid}: Effect is not Allow")
        for key in ("NotAction", "NotResource", "NotPrincipal"):
            if key in statement:
                problems.append(f"{sid}: {key}")
    return problems


def all_condition_operators(document: Mapping[str, Any]) -> set[str]:
    return {
        operator
        for statement in statements(document)
        for operator in statement.get("Condition", {})
    }


# --- R83 / R92: the deploy role ----------------------------------------------------------

LAMBDA_ACTIONS = {
    f"lambda:{name}"
    for name in [
        "CreateFunction",
        "DeleteFunction",
        "GetFunction",
        "GetFunctionConfiguration",
        "GetFunctionCodeSigningConfig",
        "ListVersionsByFunction",
        "UpdateFunctionCode",
        "UpdateFunctionConfiguration",
        "PutFunctionConcurrency",
        "DeleteFunctionConcurrency",
        "GetFunctionConcurrency",
        "CreateFunctionUrlConfig",
        "UpdateFunctionUrlConfig",
        "GetFunctionUrlConfig",
        "DeleteFunctionUrlConfig",
        "AddPermission",
        "RemovePermission",
        "GetPolicy",
        "TagResource",
        "UntagResource",
        "ListTags",
    ]
}
DYNAMODB_ACTIONS = {
    f"dynamodb:{name}"
    for name in [
        "CreateTable",
        "DeleteTable",
        "DescribeTable",
        "UpdateTable",
        "DescribeTimeToLive",
        "UpdateTimeToLive",
        "DescribeContinuousBackups",
        "ListTagsOfResource",
        "TagResource",
        "UntagResource",
    ]
}
LOG_GROUP_ACTIONS = {
    f"logs:{name}"
    for name in [
        "CreateLogGroup",
        "DeleteLogGroup",
        "PutRetentionPolicy",
        "DeleteRetentionPolicy",
        "TagResource",
        "UntagResource",
        "ListTagsForResource",
    ]
}
MANAGED_POLICY_READS = {
    f"cloudfront:{name}"
    for name in [
        "ListCachePolicies",
        "GetCachePolicy",
        "ListOriginRequestPolicies",
        "GetOriginRequestPolicy",
        "ListResponseHeadersPolicies",
        "GetResponseHeadersPolicy",
    ]
}
OAC_READS = {"cloudfront:GetOriginAccessControl", "cloudfront:GetOriginAccessControlConfig"}
DISTRIBUTION_ACTIONS = {
    f"cloudfront:{name}"
    for name in [
        "GetDistribution",
        "GetDistributionConfig",
        "UpdateDistribution",
        "DeleteDistribution",
        "TagResource",
        "UntagResource",
        "ListTagsForResource",
        "CreateInvalidation",
        "GetInvalidation",
    ]
}
CREATE_DISTRIBUTION = "cloudfront:CreateDistribution"
TAG_RESOURCE = "cloudfront:TagResource"
#: S54 (owner, 2026-12-21): each in a statement of its own, under its condition.
FUNCTION_URL_WRITES = {"lambda:CreateFunctionUrlConfig", "lambda:UpdateFunctionUrlConfig"}
ADD_PERMISSION = "lambda:AddPermission"
FUNCTION_URL_CONDITION = {"StringEquals": {"lambda:FunctionUrlAuthType": "AWS_IAM"}}
ADD_PERMISSION_CONDITION = {
    "StringEquals": {"lambda:Principal": "cloudfront.amazonaws.com"},
    "StringEqualsIfExists": {"lambda:FunctionUrlAuthType": "AWS_IAM"},
}
CREATE_ACTION_KEY = "cloudfront:CreateAction"
CERTIFICATE_READS = {"acm:DescribeCertificate", "acm:ListTagsForCertificate"}
STATE_OBJECT_ACTIONS = {"s3:GetObject", "s3:PutObject", "s3:DeleteObject"}


def r83_list(context: Context) -> set[str]:
    """Every action R83 allows in this stage."""
    allowed = {
        "sts:GetCallerIdentity",
        "s3:ListBucket",
        *STATE_OBJECT_ACTIONS,
        "iam:GetRole",
        "iam:PassRole",
        *LAMBDA_ACTIONS,
        *DYNAMODB_ACTIONS,
        *LOG_GROUP_ACTIONS,
        "logs:DescribeLogGroups",
        *MANAGED_POLICY_READS,
        *OAC_READS,
        *DISTRIBUTION_ACTIONS,
    }
    if not context.pinned:
        allowed.add(CREATE_DISTRIBUTION)
    if context.hostname:
        allowed |= CERTIFICATE_READS
    return allowed


FORBIDDEN_SERVICES = {
    "bedrock",
    "budgets",
    "ce",
    "organizations",
    "kms",
    "secretsmanager",
    "ssm",
    "ec2",
    "wafv2",
    "route53",
    "route53domains",
}
FORBIDDEN_ACTIONS = {
    *(
        f"dynamodb:{name}"
        for name in [
            "GetItem",
            "BatchGetItem",
            "Query",
            "Scan",
            "PutItem",
            "UpdateItem",
            "DeleteItem",
            "BatchWriteItem",
            "PartiQLSelect",
            "PartiQLInsert",
            "PartiQLUpdate",
            "PartiQLDelete",
            "ExecuteStatement",
            "BatchExecuteStatement",
            "ExecuteTransaction",
            "ExportTableToPointInTime",
            "CreateBackup",
            "RestoreTableFromBackup",
            "DescribeStream",
            "GetRecords",
            "GetShardIterator",
            "ListStreams",
        ]
    ),
    "logs:GetLogEvents",
    "logs:FilterLogEvents",
    "logs:StartQuery",
    "logs:GetQueryResults",
    "lambda:InvokeFunction",
    "lambda:InvokeFunctionUrl",
    "cloudfront:AssociateAlias",
    "cloudfront:CopyDistribution",
    "cloudfront:AssociateDistributionWebACL",
    "cloudfront:CreateOriginAccessControl",
    "cloudfront:UpdateOriginAccessControl",
    "cloudfront:DeleteOriginAccessControl",
}


def forbidden_reason(action: str) -> str | None:
    """Why R83's "forbidden regardless" list names this action, or ``None``."""
    lowered = action.lower()
    service, _, name = lowered.partition(":")
    if "*" in action or "?" in action:
        return "a wildcard action"
    if service in FORBIDDEN_SERVICES:
        return f"the {service} service"
    if service == "iam" and lowered not in {"iam:getrole", "iam:passrole"}:
        return "an iam action other than GetRole and PassRole"
    if service == "acm" and lowered not in {a.lower() for a in CERTIFICATE_READS}:
        return "an acm action other than the two reads"
    if service == "cloudfront" and "originaccesscontrol" in name and not name.startswith("get"):
        return "a write to an origin access control"
    if lowered in {forbidden.lower() for forbidden in FORBIDDEN_ACTIONS}:
        return "named in R83's forbidden list"
    return None


def deploy_resources(context: Context) -> dict[str, set[str]]:
    """Action → the resources R83 lets it name in this stage."""
    function = context.arn("lambda", f"function:{context.name_prefix}")
    table = context.arn("dynamodb", f"table/{context.name_prefix}-sessions")
    group = context.arn("logs", f"log-group:/aws/lambda/{context.name_prefix}")
    bucket = f"arn:{context.partition}:s3:::{context.state_bucket}"
    oac = context.arn(
        "cloudfront", f"origin-access-control/{context.origin_access_control_id}", region=False
    )
    distribution = context.arn(
        "cloudfront",
        f"distribution/{context.distribution_id if context.pinned else '*'}",
        region=False,
    )
    result: dict[str, set[str]] = {
        "sts:GetCallerIdentity": {"*"},
        "s3:ListBucket": {bucket},
        "iam:GetRole": {context.execution_role_arn},
        "iam:PassRole": {context.execution_role_arn},
        "logs:DescribeLogGroups": {"*"},
    }
    for action in STATE_OBJECT_ACTIONS:
        result[action] = {f"{bucket}/demo/*"}
    for action in LAMBDA_ACTIONS:
        result[action] = {function}
    for action in DYNAMODB_ACTIONS:
        result[action] = {table}
    for action in LOG_GROUP_ACTIONS:
        result[action] = {group, f"{group}:*"}
    for action in MANAGED_POLICY_READS:
        result[action] = {"*"}
    for action in OAC_READS:
        result[action] = {oac}
    for action in DISTRIBUTION_ACTIONS:
        result[action] = {distribution}
    if not context.pinned:
        # S53: CreateDistribution supports no resource-level permission.
        result[CREATE_DISTRIBUTION] = {"*"}
    if context.hostname:
        for action in CERTIFICATE_READS:
            result[action] = {context.certificate_arn}
    return result


def tag_condition(kind: str, context: Context) -> dict[str, Any]:
    return {"StringEquals": {f"aws:{kind}/project": context.name_prefix}}


def request_tag_conditions(context: Context, *, on_create: bool = False) -> dict[str, Any]:
    """S53: born with the demo's tag and no other key; for tagging, only on create."""
    equals = {"aws:RequestTag/project": context.name_prefix}
    if on_create:
        equals[CREATE_ACTION_KEY] = "CreateDistributionWithTags"
    return {"StringEquals": equals, "ForAllValues:StringEquals": {"aws:TagKeys": ["project"]}}


def _condition_keys(condition: Any) -> set[str]:
    if not isinstance(condition, Mapping):
        return set()
    return {
        str(key) for block in condition.values() if isinstance(block, Mapping) for key in block
    }


def deploy_policy_problems(document: Mapping[str, Any], context: Context) -> list[str]:
    """Everything R83 and R92 forbid in the deploy policy for this stage."""
    problems = shape_problems(document)
    allowed_resources = deploy_resources(context)
    allowed_actions = r83_list(context)
    for statement in statements(document):
        sid = statement.get("Sid")
        if "Principal" in statement:
            problems.append(f"{sid}: an identity policy names a Principal")
        actions = as_list(statement.get("Action", []))
        resources = as_list(statement.get("Resource", []))
        condition = statement.get("Condition")
        if not actions or not resources:
            problems.append(f"{sid}: no Action or no Resource")
        for action in actions:
            reason = forbidden_reason(str(action))
            if reason is not None:
                problems.append(f"{sid}: {action} is forbidden ({reason})")
                continue
            if action not in allowed_actions:
                problems.append(f"{sid}: {action} is not in R83's list for this stage")
                continue
            for resource in resources:
                if resource not in allowed_resources[action]:
                    problems.append(f"{sid}: {action} on {resource} is outside its R83 scope")
        action_set = set(actions)
        keys = _condition_keys(condition)
        on_create = CREATE_ACTION_KEY in keys
        if action_set & DISTRIBUTION_ACTIONS:
            if on_create:
                if action_set != {TAG_RESOURCE}:
                    problems.append(f"{sid}: the create-action condition on more than TagResource")
                if condition != request_tag_conditions(context, on_create=True):
                    problems.append(f"{sid}: tagging on create without its three conditions")
                if context.pinned:
                    problems.append(f"{sid}: tagging on create after pinning")
            elif condition != tag_condition("ResourceTag", context):
                problems.append(f"{sid}: a distribution action without the resource-tag condition")
        if TAG_RESOURCE in action_set and not on_create:
            equals = (condition or {}).get("StringEquals", {})
            if not isinstance(equals, Mapping) or "aws:ResourceTag/project" not in equals:
                problems.append(
                    f"{sid}: TagResource without a resource-tag or create-action condition"
                )
        if CREATE_DISTRIBUTION in action_set:
            if action_set != {CREATE_DISTRIBUTION}:
                problems.append(f"{sid}: CreateDistribution shares a statement")
            if condition != request_tag_conditions(context):
                problems.append(f"{sid}: CreateDistribution without the request-tag conditions")
        if action_set & FUNCTION_URL_WRITES:
            if not action_set <= FUNCTION_URL_WRITES:
                problems.append(f"{sid}: Function URL writes share a statement")
            if condition != FUNCTION_URL_CONDITION:
                problems.append(f"{sid}: a Function URL write without the AWS_IAM condition")
        if ADD_PERMISSION in action_set:
            if action_set != {ADD_PERMISSION}:
                problems.append(f"{sid}: AddPermission shares a statement")
            if condition != ADD_PERMISSION_CONDITION:
                problems.append(f"{sid}: AddPermission without the CloudFront principal condition")
        if isinstance(condition, Mapping) and any(
            "null" in str(operator).lower() and "aws:ResourceTag/project" in block
            for operator, block in condition.items()
            if isinstance(block, Mapping)
        ):
            problems.append(f"{sid}: a Null condition on aws:ResourceTag/project")
        if "iam:PassRole" in action_set and condition != {
            "StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}
        }:
            problems.append(f"{sid}: PassRole not conditioned on lambda.amazonaws.com")
        if "s3:ListBucket" in action_set:
            prefixes = (condition or {}).get("StringLike", {}).get("s3:prefix")
            if (
                set(condition or {}) != {"StringLike"}
                or not prefixes
                or not set(as_list(prefixes)) <= {"demo/", "demo/*"}
            ):
                problems.append(f"{sid}: ListBucket not confined to the demo/ prefix")
        if condition is not None:
            conditioned = {
                "iam:PassRole",
                "s3:ListBucket",
                CREATE_DISTRIBUTION,
                ADD_PERMISSION,
                *FUNCTION_URL_WRITES,
            }
            if not action_set & (conditioned | DISTRIBUTION_ACTIONS):
                problems.append(f"{sid}: an unexpected condition {condition}")
            operators = {"StringEquals", "StringLike"}
            if CREATE_DISTRIBUTION in action_set or on_create:
                operators.add("ForAllValues:StringEquals")
            if ADD_PERMISSION in action_set:
                operators.add("StringEqualsIfExists")
            for operator in condition:
                if operator not in operators:
                    problems.append(f"{sid}: condition operator {operator}")
                if operator == "StringLike" and "s3:ListBucket" not in action_set:
                    problems.append(f"{sid}: StringLike outside the state-prefix listing")
        mixed = {frozenset(allowed_resources.get(action, set())) for action in actions}
        if len(mixed) > 1:
            problems.append(f"{sid}: actions with different scopes share one statement")
    if context.pinned:
        for statement in statements(document):
            for resource in as_list(statement.get("Resource", [])):
                if ":distribution/" in str(resource) and str(resource).endswith("/*"):
                    problems.append(
                        f"{statement.get('Sid')}: a wildcard distribution after pinning"
                    )
    return problems


def deploy_actions(document: Mapping[str, Any]) -> set[str]:
    return {
        str(action)
        for statement in statements(document)
        for action in as_list(statement.get("Action", []))
    }


# --- R82: who may assume the deploy role --------------------------------------------------

AUD = "token.actions.githubusercontent.com:aud"
SUB = "token.actions.githubusercontent.com:sub"
REF = "token.actions.githubusercontent.com:ref"


def _contains_key(value: Any, key: str) -> bool:
    if isinstance(value, Mapping):
        return key in value or any(_contains_key(inner, key) for inner in value.values())
    if isinstance(value, list):
        return any(_contains_key(inner, key) for inner in value)
    return False


def trust_policy_problems(
    document: Mapping[str, Any], context: Context, subjects: Iterable[str]
) -> list[str]:
    problems = shape_problems(document)
    subjects = list(subjects)
    if _contains_key(document, "StringLike") or "StringLike" in json.dumps(document):
        problems.append("StringLike appears")
    if len(statements(document)) != 1:
        problems.append(f"{len(statements(document))} statements, not one")
    for statement in statements(document):
        if statement.get("Principal") != {"Federated": context.oidc_provider_arn}:
            problems.append(f"Principal is {statement.get('Principal')}")
        if as_list(statement.get("Action")) != ["sts:AssumeRoleWithWebIdentity"]:
            problems.append(f"Action is {statement.get('Action')}")
        condition = statement.get("Condition", {})
        if set(condition) != {"StringEquals"}:
            problems.append(f"condition operators {sorted(condition)}")
        equals = condition.get("StringEquals", {})
        if set(equals) != {AUD, SUB, REF}:
            problems.append(f"conditioned on {sorted(equals)}, not exactly aud, sub and ref")
        if equals.get(AUD) != "sts.amazonaws.com":
            problems.append("aud is not sts.amazonaws.com")
        if equals.get(REF) != "refs/heads/main":
            problems.append("ref is not refs/heads/main")
        if sorted(as_list(equals.get(SUB, []))) != sorted(subjects):
            problems.append("sub is not exactly the configured subjects")
        for subject in as_list(equals.get(SUB, [])):
            if "*" in str(subject) or "?" in str(subject) or not str(subject).startswith("repo:"):
                problems.append(f"subject {subject!r} is not an exact repo: subject")
    return problems


# --- R84: the execution role ---------------------------------------------------------------

EXECUTION_ACTIONS = {
    "dynamodb:GetItem",
    "dynamodb:UpdateItem",
    "dynamodb:DeleteItem",
    "logs:CreateLogStream",
    "logs:PutLogEvents",
}


def execution_policy_problems(document: Mapping[str, Any], context: Context) -> list[str]:
    problems = shape_problems(document)
    table = context.arn("dynamodb", f"table/{context.name_prefix}-sessions")
    group = context.arn("logs", f"log-group:/aws/lambda/{context.name_prefix}")
    allowed = {
        "dynamodb:GetItem": {table},
        "dynamodb:UpdateItem": {table},
        "dynamodb:DeleteItem": {table},
        "logs:CreateLogStream": {group, f"{group}:*"},
        "logs:PutLogEvents": {group, f"{group}:*"},
    }
    seen: set[str] = set()
    for statement in statements(document):
        sid = statement.get("Sid")
        if "Condition" in statement or "Principal" in statement:
            problems.append(f"{sid}: unexpected Condition or Principal")
        for action in as_list(statement.get("Action", [])):
            seen.add(action)
            if action not in allowed:
                problems.append(f"{sid}: {action} is not one of R84's five")
                continue
            for resource in as_list(statement.get("Resource", [])):
                if resource not in allowed[action]:
                    problems.append(f"{sid}: {action} on {resource}")
    if seen != EXECUTION_ACTIONS:
        problems.append(f"actions {sorted(seen)} are not exactly R84's five")
    return problems


def execution_trust_problems(document: Mapping[str, Any]) -> list[str]:
    problems = shape_problems(document)
    if len(statements(document)) != 1:
        problems.append("not exactly one statement")
    for statement in statements(document):
        if statement.get("Principal") != {"Service": "lambda.amazonaws.com"}:
            problems.append(f"Principal is {statement.get('Principal')}")
        if as_list(statement.get("Action")) != ["sts:AssumeRole"]:
            problems.append(f"Action is {statement.get('Action')}")
        if "Condition" in statement:
            problems.append("a condition on the Lambda trust")
    return problems
