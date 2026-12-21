"""R83, R92 as ruled on 2026-12-21 (S53, S54; AC34): distribution and Function URL grants.

Written by the reviewer of increment 7, after merge. ``CreateDistribution``
supports no resource-level permission, so ``CreateTaggedDistribution`` is on
``*`` under the request-tag and tag-key conditions; tagging on create is a
statement of its own that also requires ``cloudfront:CreateAction``; both are
dropped when pinned. No grant may let the deploy role *add* the demo's tag to
an existing distribution: every ``TagResource`` needs a resource-tag or the
create-action condition, and no statement uses a ``Null`` condition on the
resource tag. And (S54, owner) the deploy role cannot make the Function URL
public: its create and update need ``lambda:FunctionUrlAuthType`` =
``AWS_IAM``, and ``AddPermission`` needs ``lambda:Principal`` =
``cloudfront.amazonaws.com`` with the IfExists auth-type condition, each in a
statement of its own. Each rule is shown on a violating sample, judged by the same
``deploy_policy_problems`` that passes the real renderings.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from typing import Any

import pytest

from .policy_rules import (
    CREATE_SID,
    DEPLOY_TEMPLATE,
    STAGES,
    TAG_ON_CREATE_SID,
    Context,
    deploy_policy_problems,
    render_deploy,
    render_text,
    statements,
)

PREFIX = "draftsmith-demo"
ANY_DISTRIBUTION = "arn:aws:cloudfront::123456789012:distribution/*"
REQUEST_TAG = {
    "StringEquals": {"aws:RequestTag/project": PREFIX},
    "ForAllValues:StringEquals": {"aws:TagKeys": ["project"]},
}
ON_CREATE = {
    "StringEquals": {
        "aws:RequestTag/project": PREFIX,
        "cloudfront:CreateAction": "CreateDistributionWithTags",
    },
    "ForAllValues:StringEquals": {"aws:TagKeys": ["project"]},
}

Change = Callable[[dict[str, Any], Context], None]


def find(document: dict[str, Any], sid: str) -> dict[str, Any]:
    (found,) = [s for s in statements(document) if s.get("Sid") == sid]
    return found


def judged(stage: str, change: Change) -> list[str]:
    context = STAGES[stage]
    document = copy.deepcopy(render_deploy(context))
    change(document, context)
    return deploy_policy_problems(document, context)


def add(action: Any, resource: Any, condition: Any = None) -> Change:
    def change(document: dict[str, Any], context: Context) -> None:
        statement = {"Sid": "Sample", "Effect": "Allow", "Action": action, "Resource": resource}
        if condition is not None:
            statement["Condition"] = condition
        document["Statement"].append(statement)

    return change


def edit(sid: str, **fields: Any) -> Change:
    def change(document: dict[str, Any], context: Context) -> None:
        statement = find(document, sid)
        for key, value in fields.items():
            if value is None:
                statement.pop(key, None)
            else:
                statement[key] = value

    return change


def keep_after_pinning(sid: str) -> Change:
    def change(document: dict[str, Any], context: Context) -> None:
        raw = json.loads(render_text(DEPLOY_TEMPLATE.read_text(), context.deploy_values()))
        document["Statement"].append(find(raw, sid))

    return change


class TestTheRulingAsWritten:
    def test_ac34_s53_create_on_star_under_both_request_tag_conditions(self) -> None:
        create = find(render_deploy(STAGES["first-application"]), CREATE_SID)
        assert create["Action"] == "cloudfront:CreateDistribution"
        assert create["Resource"] == "*"
        assert create["Condition"] == REQUEST_TAG

    def test_ac34_s53_tagging_on_create_carries_the_create_action(self) -> None:
        tag = find(render_deploy(STAGES["first-application"]), TAG_ON_CREATE_SID)
        assert tag["Action"] == "cloudfront:TagResource"
        assert tag["Resource"] == ANY_DISTRIBUTION
        assert tag["Condition"] == ON_CREATE

    @pytest.mark.parametrize("name", sorted(STAGES))
    def test_ac34_s53_every_tag_resource_is_on_create_or_under_the_resource_tag(
        self, name: str
    ) -> None:
        document = render_deploy(STAGES[name])
        tagging = [
            s for s in statements(document) if "cloudfront:TagResource" in json.dumps(s["Action"])
        ]
        assert tagging, "the premise: something grants TagResource"
        for statement in tagging:
            condition = statement["Condition"]
            assert (
                condition == ON_CREATE
                or condition["StringEquals"].get("aws:ResourceTag/project") == PREFIX
            )
        assert "Null" not in json.dumps(document)

    @pytest.mark.parametrize("name", ["pinned", "pinned-hostname"])
    def test_ac34_s53_both_create_statements_are_dropped_when_pinned(self, name: str) -> None:
        sids = {s["Sid"] for s in statements(render_deploy(STAGES[name]))}
        assert not sids & {CREATE_SID, TAG_ON_CREATE_SID}


#: (stage, change, the reason the judgement must give)
S53_VIOLATIONS: dict[str, tuple[str, Change, str]] = {
    "tag-resource-request-tag-only": (
        "first-application",
        add("cloudfront:TagResource", ANY_DISTRIBUTION, REQUEST_TAG),
        "TagResource without a resource-tag or create-action condition",
    ),
    "tag-on-create-without-the-create-action": (
        "first-application",
        edit(TAG_ON_CREATE_SID, Condition=REQUEST_TAG),
        "TagResource without a resource-tag or create-action condition",
    ),
    "tag-resource-unconditioned": (
        "first-application",
        add("cloudfront:TagResource", ANY_DISTRIBUTION),
        "TagResource without a resource-tag or create-action condition",
    ),
    "null-resource-tag-condition": (
        "first-application",
        add(
            "cloudfront:TagResource",
            ANY_DISTRIBUTION,
            {
                "StringEquals": {"aws:RequestTag/project": PREFIX},
                "Null": {"aws:ResourceTag/project": "true"},
            },
        ),
        "a Null condition on aws:ResourceTag/project",
    ),
    "null-beside-the-resource-tag": (
        "pinned",
        edit(
            "TaggedDemoDistribution",
            Condition={
                "StringEquals": {"aws:ResourceTag/project": PREFIX},
                "Null": {"aws:ResourceTag/project": "false"},
            },
        ),
        "a Null condition on aws:ResourceTag/project",
    ),
    "wrong-create-action": (
        "first-application",
        edit(
            TAG_ON_CREATE_SID,
            Condition={
                **ON_CREATE,
                "StringEquals": {
                    "aws:RequestTag/project": PREFIX,
                    "cloudfront:CreateAction": "CopyDistribution",
                },
            },
        ),
        "tagging on create without its three conditions",
    ),
    "tag-on-create-any-key": (
        "first-application",
        edit(TAG_ON_CREATE_SID, Condition={"StringEquals": ON_CREATE["StringEquals"]}),
        "tagging on create without its three conditions",
    ),
    "create-action-on-update": (
        "first-application",
        edit(TAG_ON_CREATE_SID, Action=["cloudfront:TagResource", "cloudfront:UpdateDistribution"]),
        "the create-action condition on more than TagResource",
    ),
    "untag-under-request-tag": (
        "first-application",
        add("cloudfront:UntagResource", ANY_DISTRIBUTION, REQUEST_TAG),
        "a distribution action without the resource-tag condition",
    ),
    "create-on-distribution-star": (
        "first-application",
        edit(CREATE_SID, Resource=ANY_DISTRIBUTION),
        "cloudfront:CreateDistribution on arn:aws:cloudfront::123456789012:distribution/* "
        "is outside its R83 scope",
    ),
    "create-without-tag-keys": (
        "first-application",
        edit(CREATE_SID, Condition={"StringEquals": REQUEST_TAG["StringEquals"]}),
        "CreateDistribution without the request-tag conditions",
    ),
    "create-with-another-tag-key": (
        "first-application",
        edit(
            CREATE_SID,
            Condition={
                **REQUEST_TAG,
                "ForAllValues:StringEquals": {"aws:TagKeys": ["project", "x"]},
            },
        ),
        "CreateDistribution without the request-tag conditions",
    ),
    "create-shares-a-statement": (
        "first-application",
        edit(CREATE_SID, Action=["cloudfront:CreateDistribution", "sts:GetCallerIdentity"]),
        "CreateDistribution shares a statement",
    ),
    "pinned-keeps-tag-on-create": (
        "pinned",
        keep_after_pinning(TAG_ON_CREATE_SID),
        "tagging on create after pinning",
    ),
}


@pytest.mark.parametrize("name", sorted(S53_VIOLATIONS))
def test_ac34_s53_each_violation_is_rejected_for_its_reason(name: str) -> None:
    stage, change, reason = S53_VIOLATIONS[name]
    problems = judged(stage, change)
    assert any(reason in problem for problem in problems), problems


@pytest.mark.parametrize("name", sorted(STAGES))
def test_ac34_s53_control_the_real_renderings_pass(name: str) -> None:
    assert judged(name, lambda document, context: None) == []


# --- S54: the Function URL stays behind CloudFront ------------------------------------------------

URL_SID = "DemoFunctionUrlIamOnly"
PERMISSION_SID = "DemoFunctionPermissionForCloudFront"
FUNCTION = "arn:aws:lambda:us-east-1:123456789012:function:draftsmith-demo"


@pytest.mark.parametrize("name", sorted(STAGES))
def test_ac34_s54_the_two_lambda_statements_as_ruled(name: str) -> None:
    document = render_deploy(STAGES[name])
    url = find(document, URL_SID)
    assert sorted(url["Action"]) == [
        "lambda:CreateFunctionUrlConfig",
        "lambda:UpdateFunctionUrlConfig",
    ]
    assert url["Resource"] == FUNCTION
    assert url["Condition"] == {"StringEquals": {"lambda:FunctionUrlAuthType": "AWS_IAM"}}
    permission = find(document, PERMISSION_SID)
    assert permission["Action"] == "lambda:AddPermission"
    assert permission["Resource"] == FUNCTION
    assert permission["Condition"] == {
        "StringEquals": {"lambda:Principal": "cloudfront.amazonaws.com"},
        "StringEqualsIfExists": {"lambda:FunctionUrlAuthType": "AWS_IAM"},
    }
    general = set(find(document, "DemoFunction")["Action"])
    assert not general & {
        "lambda:CreateFunctionUrlConfig",
        "lambda:UpdateFunctionUrlConfig",
        "lambda:AddPermission",
    }


def move_into_general(action: str) -> Change:
    def change(document: dict[str, Any], context: Context) -> None:
        find(document, "DemoFunction")["Action"].append(action)

    return change


S54_VIOLATIONS: dict[str, tuple[str, Change, str]] = {
    "url-write-unconditioned": (
        "pinned",
        edit(URL_SID, Condition=None),
        "a Function URL write without the AWS_IAM condition",
    ),
    "url-write-auth-none": (
        "pinned",
        edit(URL_SID, Condition={"StringEquals": {"lambda:FunctionUrlAuthType": "NONE"}}),
        "a Function URL write without the AWS_IAM condition",
    ),
    "url-write-in-the-general-statement": (
        "first-application",
        move_into_general("lambda:UpdateFunctionUrlConfig"),
        "Function URL writes share a statement",
    ),
    "add-permission-unconditioned": (
        "pinned",
        edit(PERMISSION_SID, Condition=None),
        "AddPermission without the CloudFront principal condition",
    ),
    "add-permission-without-principal": (
        "pinned",
        edit(
            PERMISSION_SID,
            Condition={"StringEqualsIfExists": {"lambda:FunctionUrlAuthType": "AWS_IAM"}},
        ),
        "AddPermission without the CloudFront principal condition",
    ),
    "add-permission-any-principal": (
        "pinned",
        edit(
            PERMISSION_SID,
            Condition={
                "StringEquals": {"lambda:Principal": "*"},
                "StringEqualsIfExists": {"lambda:FunctionUrlAuthType": "AWS_IAM"},
            },
        ),
        "AddPermission without the CloudFront principal condition",
    ),
    "add-permission-without-auth-type": (
        "pinned",
        edit(
            PERMISSION_SID,
            Condition={"StringEquals": {"lambda:Principal": "cloudfront.amazonaws.com"}},
        ),
        "AddPermission without the CloudFront principal condition",
    ),
    "add-permission-in-the-general-statement": (
        "first-application",
        move_into_general("lambda:AddPermission"),
        "AddPermission shares a statement",
    ),
    "if-exists-on-another-statement": (
        "pinned",
        edit(
            URL_SID, Condition={"StringEqualsIfExists": {"lambda:FunctionUrlAuthType": "AWS_IAM"}}
        ),
        "condition operator StringEqualsIfExists",
    ),
}


@pytest.mark.parametrize("name", sorted(S54_VIOLATIONS))
def test_ac34_s54_each_violation_is_rejected_for_its_reason(name: str) -> None:
    stage, change, reason = S54_VIOLATIONS[name]
    problems = judged(stage, change)
    assert any(reason in problem for problem in problems), problems
