"""R81-R84, R92 (AC29, AC34): the bootstrap's three policy templates, rendered and judged.

The templates are rendered by R81's rule in all four stages — pinned or not,
custom hostname or not — and each document is held to its requirement by the
pure judgements in ``tests/policy_rules.py``. Every judgement is then run
against deliberately violating documents (the ones AC29 and AC34 name, and
more), which must be rejected by the same function that passes the real one.

``iam.tf`` is evaluated too, with ``tests/hcl_eval.py``: its own
``templatefile`` call, its own list of dropped Sids and its own ``merge``, for
the same four stages, must give exactly what R81's rule gives.
"""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from .hcl_eval import read_root, root_evaluator
from .policy_rules import (
    CERTIFICATE_SID,
    CREATE_DISTRIBUTION,
    CREATE_SID,
    DEPLOY_TEMPLATE,
    DISTRIBUTION_ACTIONS,
    EXECUTION_ACTIONS,
    EXECUTION_TEMPLATE,
    REPO_ROOT,
    STAGES,
    SUB,
    SUBJECTS,
    TAG_ON_CREATE_SID,
    TRUST_TEMPLATE,
    Context,
    as_list,
    deploy_actions,
    deploy_policy_problems,
    execution_policy_problems,
    execution_trust_problems,
    forbidden_reason,
    placeholders,
    r83_list,
    render_deploy,
    render_execution,
    render_text,
    render_trust,
    statements,
    trust_policy_problems,
)

BOOTSTRAP = REPO_ROOT / "infra" / "bootstrap"
STAGE_NAMES = sorted(STAGES)
TEMPLATES = [DEPLOY_TEMPLATE, TRUST_TEMPLATE, EXECUTION_TEMPLATE]


def statement(document: dict[str, Any], sid: str) -> dict[str, Any]:
    (found,) = [s for s in statements(document) if s.get("Sid") == sid]
    return found


# --- The templates as files (R81) ---------------------------------------------------------


class TestTemplatesR81:
    def test_r81_exactly_the_three_templates_exist(self) -> None:
        names = sorted(path.name for path in (BOOTSTRAP / "policies").iterdir())
        assert names == [
            "deploy-role.json.tftpl",
            "deploy-trust.json.tftpl",
            "execution-role.json.tftpl",
        ]

    @pytest.mark.parametrize("template", TEMPLATES, ids=lambda path: path.name)
    def test_r81_no_directive_and_every_placeholder_a_bare_identifier(self, template: Any) -> None:
        text = template.read_text(encoding="utf-8")
        assert "%{" not in text
        names = placeholders(text)
        assert names, "a template with no placeholder would be a hard-coded account"
        assert all(name.isidentifier() for name in names), names

    @pytest.mark.parametrize("template", TEMPLATES, ids=lambda path: path.name)
    def test_r81_every_string_placeholder_sits_inside_a_json_string(self, template: Any) -> None:
        """So substituting a string's contents keeps the document JSON — the
        premise of R81's rule. The one array placeholder stands alone."""
        for line in template.read_text(encoding="utf-8").splitlines():
            for name in placeholders(line):
                if name == "github_oidc_subjects":
                    assert line.strip().endswith(f"${{{name}}},") or line.strip().endswith(
                        f"${{{name}}}"
                    ), line
                    assert f'"${{{name}}}"' not in line
                else:
                    assert line.count('"') % 2 == 0, line
                    before = line.split(f"${{{name}}}")[0]
                    assert before.count('"') % 2 == 1, f"${{{name}}} is outside a string: {line}"

    def test_r81_the_placeholders_are_the_ones_the_bootstrap_supplies(self) -> None:
        assert set(placeholders(DEPLOY_TEMPLATE.read_text())) == set(Context().deploy_values())
        assert set(placeholders(TRUST_TEMPLATE.read_text())) == {
            "oidc_provider_arn",
            "github_oidc_subjects",
        }
        assert set(placeholders(EXECUTION_TEMPLATE.read_text())) == set(
            Context().execution_values()
        )

    def test_r81_the_deploy_template_holds_every_statement_of_every_stage(self) -> None:
        raw = json.loads(render_text(DEPLOY_TEMPLATE.read_text(), Context().deploy_values()))
        sids = [s["Sid"] for s in raw["Statement"]]
        assert CREATE_SID in sids and CERTIFICATE_SID in sids
        assert len(sids) == len(set(sids))

    @pytest.mark.parametrize("name", STAGE_NAMES)
    def test_r81_the_rule_drops_exactly_the_two_sids_under_their_conditions(
        self, name: str
    ) -> None:
        context = STAGES[name]
        sids = {s["Sid"] for s in statements(render_deploy(context))}
        assert (CREATE_SID in sids) is (not context.pinned)
        assert (TAG_ON_CREATE_SID in sids) is (not context.pinned)  # S53, 2026-12-21
        assert (CERTIFICATE_SID in sids) is context.hostname
        raw = json.loads(render_text(DEPLOY_TEMPLATE.read_text(), context.deploy_values()))
        assert {s["Sid"] for s in raw["Statement"]} - sids <= {
            CREATE_SID,
            TAG_ON_CREATE_SID,
            CERTIFICATE_SID,
        }

    def test_r81_a_value_needing_escapes_still_renders_json_by_the_rule(self) -> None:
        """R81 says "a string's contents inside a string": a value with a
        quote is escaped, and the document stays valid JSON."""
        values = {**Context().deploy_values(), "name_prefix": 'odd"name\\x'}
        document = json.loads(render_text(DEPLOY_TEMPLATE.read_text(), values))
        assert statement(document, "DemoFunction")["Resource"].endswith(':function:odd"name\\x')


# --- iam.tf renders the same documents -----------------------------------------------------


def iam_tf_documents(context: Context) -> dict[str, Any]:
    """What ``iam.tf``'s own expressions give for this stage."""
    root = read_root(BOOTSTRAP)
    evaluator = root_evaluator(
        root,
        {
            "github_oidc_subjects": SUBJECTS,
            "demo_budget_amount": 5,
            "budget_alert_email": "owner@example.com",
            "distribution_id": context.distribution_id,
            "custom_domain": context.custom_domain,
            "route53_zone_name": "example.com" if context.hostname else "",
            "name_prefix": context.name_prefix,
            "aws_region": context.region,
        },
        aws_s3_bucket={"state": {"bucket": context.state_bucket}},
        aws_iam_role={"execution": {"arn": context.execution_role_arn}},
        aws_cloudfront_origin_access_control={"function": {"id": context.origin_access_control_id}},
        aws_acm_certificate={"demo": [{"arn": context.certificate_arn}]},
        aws_iam_openid_connect_provider={"github": [{"arn": context.oidc_provider_arn}]},
        data={
            "aws_partition": {"current": {"partition": context.partition}},
            "aws_caller_identity": {"current": {"account_id": context.account_id}},
            "aws_iam_openid_connect_provider": {"github": []},
        },
    )
    deploy_role = root.resource("aws_iam_role.deploy")
    execution_role = root.resource("aws_iam_role.execution")
    execution_policy = root.resource("aws_iam_role_policy.execution")
    deploy_policy = root.resource("aws_iam_role_policy.deploy")
    return {
        "deploy": json.loads(evaluator.evaluate(deploy_policy.attributes["policy"])),
        "trust": json.loads(evaluator.evaluate(deploy_role.attributes["assume_role_policy"])),
        "execution": json.loads(evaluator.evaluate(execution_policy.attributes["policy"])),
        "execution_trust": json.loads(
            evaluator.evaluate(execution_role.attributes["assume_role_policy"])
        ),
        "dropped": evaluator.scope["local"]["deploy_policy_dropped_sids"],
        "max_session": evaluator.evaluate(deploy_role.attributes["max_session_duration"]),
    }


class TestIamTfAgreesWithTheRuleR81:
    @pytest.mark.parametrize("name", STAGE_NAMES)
    def test_ac34_iam_tf_renders_the_deploy_policy_exactly_as_r81_says(self, name: str) -> None:
        context = STAGES[name]
        assert iam_tf_documents(context)["deploy"] == render_deploy(context)

    @pytest.mark.parametrize("name", STAGE_NAMES)
    def test_ac34_iam_tf_drops_the_same_sids_under_the_same_conditions(self, name: str) -> None:
        context = STAGES[name]
        expected = ([CREATE_SID, TAG_ON_CREATE_SID] if context.pinned else []) + (
            [] if context.hostname else [CERTIFICATE_SID]
        )
        assert iam_tf_documents(context)["dropped"] == expected

    @pytest.mark.parametrize("name", STAGE_NAMES)
    def test_r81_iam_tf_renders_the_trust_and_execution_documents_as_the_rule_does(
        self, name: str
    ) -> None:
        context = STAGES[name]
        documents = iam_tf_documents(context)
        assert documents["trust"] == render_trust(context)
        assert documents["execution"] == render_execution(context)

    def test_ac34_control_the_comparison_sees_a_different_drop_rule(self) -> None:
        """If iam.tf kept the create statement after pinning, the documents
        would differ — so the equality above is not two empty sides."""
        context = STAGES["pinned"]
        kept = json.loads(render_text(DEPLOY_TEMPLATE.read_text(), context.deploy_values()))
        kept["Statement"] = [s for s in kept["Statement"] if s["Sid"] != CERTIFICATE_SID]
        assert kept != render_deploy(context)
        assert iam_tf_documents(context)["deploy"] != kept

    @pytest.mark.parametrize("create", [True, False], ids=["created", "looked-up"])
    def test_r81_r82_the_trust_names_whichever_provider_the_stage_has(self, create: bool) -> None:
        """An account holds one GitHub OIDC provider: it is created, or an
        existing one is looked up (R81). The trust policy must name the one
        that exists in either case."""
        created = "arn:aws:iam::123456789012:oidc-provider/created"
        found = "arn:aws:iam::123456789012:oidc-provider/looked-up"
        root = read_root(BOOTSTRAP)
        evaluator = root_evaluator(
            root,
            {
                "github_oidc_subjects": SUBJECTS,
                "demo_budget_amount": 5,
                "budget_alert_email": "owner@example.com",
                "create_oidc_provider": create,
            },
            aws_iam_openid_connect_provider={"github": [{"arn": created}] if create else []},
            data={
                "aws_iam_openid_connect_provider": {"github": [] if create else [{"arn": found}]}
            },
        )
        role = root.resource("aws_iam_role.deploy")
        trust = json.loads(evaluator.evaluate(role.attributes["assume_role_policy"]))
        assert trust["Statement"][0]["Principal"] == {"Federated": created if create else found}

    def test_r82_maximum_session_duration_is_one_hour(self) -> None:
        assert iam_tf_documents(Context())["max_session"] == 3600


# --- R83, R92: the deploy policy --------------------------------------------------------


class TestDeployPolicyR83:
    @pytest.mark.parametrize("name", STAGE_NAMES)
    def test_ac29_every_stage_is_within_r83_and_r92(self, name: str) -> None:
        context = STAGES[name]
        assert deploy_policy_problems(render_deploy(context), context) == []

    @pytest.mark.parametrize("name", STAGE_NAMES)
    def test_r83_the_actions_are_exactly_r83s_list_for_the_stage(self, name: str) -> None:
        """Stronger than R83's ceiling, and labelled so: the deploy also has
        every action it is allowed, so the first real deploy is not refused
        for one a statement left out (64 before pinning, 63 after, plus two
        with a hostname)."""
        context = STAGES[name]
        actions = deploy_actions(render_deploy(context))
        assert actions == r83_list(context)
        expected = 64 - (1 if context.pinned else 0) + (2 if context.hostname else 0)
        assert len(actions) == expected

    @pytest.mark.parametrize("name", STAGE_NAMES)
    def test_ac29_no_action_is_forbidden_and_none_is_a_wildcard(self, name: str) -> None:
        actions = deploy_actions(render_deploy(STAGES[name]))
        assert [action for action in actions if forbidden_reason(action)] == []
        assert not any("*" in action or "?" in action for action in actions)

    def test_ac29_only_the_unscoped_reads_name_every_resource(self) -> None:
        document = render_deploy(STAGES["first-application-hostname"])
        star = sorted(
            action
            for s in statements(document)
            if "*" in as_list(s["Resource"])
            for action in as_list(s["Action"])
        )
        assert star == sorted(
            [
                "cloudfront:CreateDistribution",  # S53: no resource-level permission
                "sts:GetCallerIdentity",
                "logs:DescribeLogGroups",
                "cloudfront:ListCachePolicies",
                "cloudfront:GetCachePolicy",
                "cloudfront:ListOriginRequestPolicies",
                "cloudfront:GetOriginRequestPolicy",
                "cloudfront:ListResponseHeadersPolicies",
                "cloudfront:GetResponseHeadersPolicy",
            ]
        )

    def test_r83_the_policy_fits_the_inline_size_limit(self) -> None:
        for context in STAGES.values():
            assert len(json.dumps(render_deploy(context), separators=(",", ":"))) < 10_240


class TestPinningR92:
    def test_ac34_before_pinning_create_only_under_the_request_tag(self) -> None:
        context = STAGES["first-application"]
        create = statement(render_deploy(context), CREATE_SID)
        assert as_list(create["Action"]) == [CREATE_DISTRIBUTION]
        assert create["Condition"] == {
            "StringEquals": {"aws:RequestTag/project": "draftsmith-demo"},
            "ForAllValues:StringEquals": {"aws:TagKeys": ["project"]},
        }
        assert create["Resource"] == "*"  # S53, 2026-12-21

    @pytest.mark.parametrize("name", STAGE_NAMES)
    def test_ac34_every_other_distribution_action_only_under_the_resource_tag(
        self, name: str
    ) -> None:
        document = render_deploy(STAGES[name])
        distribution_statements = [
            s
            for s in statements(document)
            if set(as_list(s["Action"])) & DISTRIBUTION_ACTIONS and s["Sid"] != TAG_ON_CREATE_SID
        ]
        assert len(distribution_statements) == 1
        (found,) = distribution_statements
        assert set(as_list(found["Action"])) == DISTRIBUTION_ACTIONS
        assert found["Condition"] == {
            "StringEquals": {"aws:ResourceTag/project": "draftsmith-demo"}
        }

    @pytest.mark.parametrize("name", ["pinned", "pinned-hostname"])
    def test_ac34_pinned_no_create_and_one_distribution_arn_never_a_wildcard(
        self, name: str
    ) -> None:
        document = render_deploy(STAGES[name])
        assert CREATE_DISTRIBUTION not in deploy_actions(document)
        resources = {
            resource
            for s in statements(document)
            if set(as_list(s["Action"])) & DISTRIBUTION_ACTIONS
            for resource in as_list(s["Resource"])
        }
        assert resources == {"arn:aws:cloudfront::123456789012:distribution/E1DEMODIST0001"}

    @pytest.mark.parametrize("name", STAGE_NAMES)
    def test_ac34_no_route53_no_acm_write_no_origin_access_control_write(self, name: str) -> None:
        actions = deploy_actions(render_deploy(STAGES[name]))
        assert not any(
            action.lower().startswith(("route53:", "route53domains:")) for action in actions
        )
        assert {a for a in actions if a.startswith("acm:")} <= {
            "acm:DescribeCertificate",
            "acm:ListTagsForCertificate",
        }
        oac = {a for a in actions if "OriginAccessControl" in a}
        assert oac == {
            "cloudfront:GetOriginAccessControl",
            "cloudfront:GetOriginAccessControlConfig",
        }

    def test_r92_the_certificate_read_names_only_the_issued_certificate(self) -> None:
        context = STAGES["pinned-hostname"]
        found = statement(render_deploy(context), CERTIFICATE_SID)
        assert found["Resource"] == context.certificate_arn


# --- Violating documents, each rejected by the same judgement --------------------------------


def mutated(stage: str, change: Any) -> tuple[dict[str, Any], Context]:
    context = STAGES[stage]
    document = copy.deepcopy(render_deploy(context))
    change(document, context)
    return document, context


def add_statement(sid: str, action: Any, resource: Any, **extra: Any) -> Any:
    def change(document: dict[str, Any], context: Context) -> None:
        document["Statement"].append(
            {"Sid": sid, "Effect": "Allow", "Action": action, "Resource": resource, **extra}
        )

    return change


def edit(sid: str, **fields: Any) -> Any:
    def change(document: dict[str, Any], context: Context) -> None:
        found = statement(document, sid)
        for key, value in fields.items():
            if value is None:
                found.pop(key, None)
            else:
                found[key] = value

    return change


def keep_create_after_pinning(document: dict[str, Any], context: Context) -> None:
    raw = json.loads(render_text(DEPLOY_TEMPLATE.read_text(), context.deploy_values()))
    document["Statement"].append(statement(raw, CREATE_SID))


def wildcard_distribution(document: dict[str, Any], context: Context) -> None:
    found = statement(document, "TaggedDemoDistribution")
    found["Resource"] = "arn:aws:cloudfront::123456789012:distribution/*"


ARN_FN = "arn:aws:lambda:us-east-1:123456789012:function:draftsmith-demo"

VIOLATIONS = {
    "iam-create-role": ("first-application", add_statement("X", "iam:CreateRole", "*")),
    "iam-attach-policy": (
        "pinned",
        add_statement(
            "X", "iam:PutRolePolicy", "arn:aws:iam::123456789012:role/draftsmith-demo-exec"
        ),
    ),
    "dynamodb-scan": (
        "pinned",
        add_statement(
            "X",
            "dynamodb:Scan",
            "arn:aws:dynamodb:us-east-1:123456789012:table/draftsmith-demo-sessions",
        ),
    ),
    "dynamodb-getitem": (
        "first-application",
        edit(
            "DemoSessionTable",
            Action=["dynamodb:DescribeTable", "dynamodb:GetItem"],
        ),
    ),
    "bedrock-invoke": ("pinned", add_statement("X", "bedrock:InvokeModel", "*")),
    "star-resource-on-lambda": ("first-application", edit("DemoFunction", Resource="*")),
    "other-function": (
        "pinned",
        edit("DemoFunction", Resource="arn:aws:lambda:us-east-1:123456789012:function:payroll"),
    ),
    "lambda-star-action": ("pinned", edit("DemoFunction", Action="lambda:*")),
    "lambda-invoke": ("pinned", add_statement("X", "lambda:InvokeFunction", ARN_FN)),
    "star-action": ("pinned", add_statement("X", "*", "*")),
    "logs-read": (
        "pinned",
        add_statement(
            "X",
            "logs:GetLogEvents",
            "arn:aws:logs:us-east-1:123456789012:log-group:/aws/lambda/draftsmith-demo:*",
        ),
    ),
    "untagged-update-on-star": (
        "first-application",
        add_statement(
            "X", "cloudfront:UpdateDistribution", "arn:aws:cloudfront::123456789012:distribution/*"
        ),
    ),
    "distribution-tag-dropped": ("pinned", edit("TaggedDemoDistribution", Condition=None)),
    "create-without-request-tag": ("first-application", edit(CREATE_SID, Condition=None)),
    "create-under-resource-tag": (
        "first-application",
        edit(
            CREATE_SID, Condition={"StringEquals": {"aws:ResourceTag/project": "draftsmith-demo"}}
        ),
    ),
    "pinned-keeps-create": ("pinned", keep_create_after_pinning),
    "pinned-wildcard-distribution": ("pinned", wildcard_distribution),
    "route53-change-records": (
        "pinned-hostname",
        add_statement("X", "route53:ChangeResourceRecordSets", "arn:aws:route53:::hostedzone/Z1"),
    ),
    "acm-request-certificate": (
        "pinned-hostname",
        add_statement("X", "acm:RequestCertificate", "*"),
    ),
    "oac-update": (
        "pinned",
        add_statement(
            "X",
            "cloudfront:UpdateOriginAccessControl",
            "arn:aws:cloudfront::123456789012:origin-access-control/E2OACEXAMPLE01",
        ),
    ),
    "associate-alias": (
        "pinned",
        add_statement(
            "X",
            "cloudfront:AssociateAlias",
            "arn:aws:cloudfront::123456789012:distribution/E1DEMODIST0001",
        ),
    ),
    "passrole-unconditioned": ("pinned", edit("ExecutionRolePassToLambda", Condition=None)),
    "passrole-any-role": ("pinned", edit("ExecutionRolePassToLambda", Resource="*")),
    "state-bucket-any-prefix": ("pinned", edit("StateBucketListDemoPrefix", Condition=None)),
    "state-objects-anywhere": (
        "pinned",
        edit(
            "StateObjectsUnderDemo", Resource="arn:aws:s3:::draftsmith-demo-tfstate-123456789012/*"
        ),
    ),
    "certificate-read-without-hostname": (
        "pinned",
        add_statement("X", "acm:DescribeCertificate", "*"),
    ),
    "deny-statement": ("pinned", edit("CallerIdentity", Effect="Deny")),
    "not-action": ("pinned", edit("DescribeLogGroups", Action=None, NotAction="logs:GetLogEvents")),
    "secrets": ("pinned", add_statement("X", "secretsmanager:GetSecretValue", "*")),
    "ssm-lowercase": ("pinned", add_statement("X", "SSM:GetParameter", "*")),
}


class TestDeployJudgementRejectsViolationsAC29:
    @pytest.mark.parametrize("name", sorted(VIOLATIONS))
    def test_ac29_ac34_a_violating_document_is_rejected(self, name: str) -> None:
        stage, change = VIOLATIONS[name]
        document, context = mutated(stage, change)
        assert deploy_policy_problems(document, context) != [], name

    def test_ac29_control_the_unmutated_stage_documents_pass(self) -> None:
        for stage in {stage for stage, _ in VIOLATIONS.values()}:
            assert deploy_policy_problems(render_deploy(STAGES[stage]), STAGES[stage]) == []

    def test_r92_a_document_judged_against_the_wrong_stage_is_rejected(self) -> None:
        """The stage matters: the first application's document has a create
        statement and a wildcard distribution, both wrong once pinned."""
        assert deploy_policy_problems(render_deploy(STAGES["first-application"]), STAGES["pinned"])
        assert deploy_policy_problems(render_deploy(STAGES["pinned-hostname"]), STAGES["pinned"]), (
            "a certificate read without a hostname"
        )


# --- R82: the trust policy -------------------------------------------------------------------


def trust_violation(change: Any) -> dict[str, Any]:
    document = copy.deepcopy(render_trust(Context()))
    change(document["Statement"][0])
    return document


TRUST_VIOLATIONS = {
    "string-like-wildcard-subject": lambda s: s["Condition"].update(
        {"StringLike": {SUB: "repo:owner/*"}}
    ),
    "string-like-instead": lambda s: s.__setitem__(
        "Condition", {"StringLike": s["Condition"]["StringEquals"]}
    ),
    "no-ref": lambda s: s["Condition"]["StringEquals"].pop(
        "token.actions.githubusercontent.com:ref"
    ),
    "ref-any-branch": lambda s: s["Condition"]["StringEquals"].__setitem__(
        "token.actions.githubusercontent.com:ref", "refs/heads/feature"
    ),
    "no-aud": lambda s: s["Condition"]["StringEquals"].pop(
        "token.actions.githubusercontent.com:aud"
    ),
    "wildcard-subject": lambda s: s["Condition"]["StringEquals"].__setitem__(SUB, ["repo:owner/*"]),
    "extra-subject": lambda s: s["Condition"]["StringEquals"].__setitem__(
        SUB, [*SUBJECTS, "repo:attacker/fork:ref:refs/heads/main"]
    ),
    "any-principal": lambda s: s.__setitem__("Principal", {"AWS": "*"}),
    "assume-role": lambda s: s.__setitem__("Action", "sts:AssumeRole"),
    "no-condition": lambda s: s.pop("Condition"),
}


class TestTrustPolicyR82:
    def test_ac29_the_trust_policy_uses_only_string_equals_on_aud_sub_and_ref(self) -> None:
        context = Context()
        document = render_trust(context)
        assert trust_policy_problems(document, context, SUBJECTS) == []
        (only,) = statements(document)
        assert set(only["Condition"]) == {"StringEquals"}
        assert "StringLike" not in json.dumps(document)

    def test_r82_the_subjects_render_as_a_json_array(self) -> None:
        subjects = ["repo:a/b:environment:hosted-demo", "repo:a/b:ref:refs/heads/main"]
        document = render_trust(Context(), subjects)
        assert statements(document)[0]["Condition"]["StringEquals"][SUB] == subjects
        assert trust_policy_problems(document, Context(), subjects) == []

    @pytest.mark.parametrize("name", sorted(TRUST_VIOLATIONS))
    def test_ac29_a_violating_trust_policy_is_rejected(self, name: str) -> None:
        document = trust_violation(TRUST_VIOLATIONS[name])
        assert trust_policy_problems(document, Context(), SUBJECTS) != []


# --- R84: the execution role -------------------------------------------------------------------


EXECUTION_VIOLATIONS = {
    "sixth-action": lambda d: d["Statement"][0]["Action"].append("dynamodb:Scan"),
    "query": lambda d: d["Statement"][0]["Action"].append("dynamodb:Query"),
    "bedrock": lambda d: d["Statement"].append(
        {"Sid": "X", "Effect": "Allow", "Action": "bedrock:InvokeModel", "Resource": "*"}
    ),
    "create-log-group": lambda d: d["Statement"][1]["Action"].append("logs:CreateLogGroup"),
    "star-table": lambda d: d["Statement"][0].__setitem__("Resource", "*"),
    "other-table": lambda d: d["Statement"][0].__setitem__(
        "Resource", "arn:aws:dynamodb:us-east-1:123456789012:table/payroll"
    ),
    "missing-action": lambda d: d["Statement"][1]["Action"].remove("logs:PutLogEvents"),
    "wildcard-action": lambda d: d["Statement"][0].__setitem__("Action", "dynamodb:*"),
}


class TestExecutionRoleR84:
    @pytest.mark.parametrize("name", STAGE_NAMES)
    def test_ac29_the_execution_policy_is_exactly_r84s_five(self, name: str) -> None:
        context = STAGES[name]
        document = render_execution(context)
        assert execution_policy_problems(document, context) == []
        actions = {a for s in statements(document) for a in as_list(s["Action"])}
        assert actions == EXECUTION_ACTIONS and len(actions) == 5

    @pytest.mark.parametrize("name", sorted(EXECUTION_VIOLATIONS))
    def test_ac29_a_violating_execution_policy_is_rejected(self, name: str) -> None:
        document = copy.deepcopy(render_execution(Context()))
        EXECUTION_VIOLATIONS[name](document)
        assert execution_policy_problems(document, Context()) != []

    def test_r84_trusted_by_lambda_only(self) -> None:
        document = iam_tf_documents(Context())["execution_trust"]
        assert execution_trust_problems(document) == []
        broader = copy.deepcopy(document)
        broader["Statement"][0]["Principal"] = {
            "Service": ["lambda.amazonaws.com", "ec2.amazonaws.com"]
        }
        assert execution_trust_problems(broader) != []


class TestForbiddenReason:
    @pytest.mark.parametrize(
        ("action", "forbidden"),
        [
            ("iam:CreateRole", True),
            ("iam:GetRole", False),
            ("IAM:PassRole", False),
            ("dynamodb:Scan", True),
            ("dynamodb:DescribeTable", False),
            ("route53:ChangeResourceRecordSets", True),
            ("route53domains:TransferDomain", True),
            ("acm:DeleteCertificate", True),
            ("acm:DescribeCertificate", False),
            ("cloudfront:DeleteOriginAccessControl", True),
            ("cloudfront:GetOriginAccessControl", False),
            ("cloudfront:CopyDistribution", True),
            ("lambda:InvokeFunctionUrl", True),
            ("logs:StartQuery", True),
            ("s3:*", True),
            ("cloudfront:Get*", True),
            ("kms:Decrypt", True),
            ("lambda:GetFunction", False),
        ],
    )
    def test_r83_the_forbidden_list_reads_as_written(self, action: str, forbidden: bool) -> None:
        assert (forbidden_reason(action) is not None) is forbidden


# --- The judgements' other branches, and the reason each named violation is rejected for ------
#
# "Rejected" above means "some problem was reported". For the violations AC29
# and AC34 name, the problem must be the one the criterion is about — a
# document rejected for an unrelated slip in the sample would prove nothing.

NAMED_REASONS = {
    # AC29
    "iam-create-role": "iam:CreateRole is forbidden (an iam action other than",
    "dynamodb-scan": "dynamodb:Scan is forbidden",
    "bedrock-invoke": "bedrock:InvokeModel is forbidden (the bedrock service)",
    "star-resource-on-lambda": "lambda:UpdateFunctionCode on * is outside its R83 scope",
    # AC34
    "untagged-update-on-star": "a distribution action without the resource-tag condition",
    "pinned-keeps-create": "cloudfront:CreateDistribution is not in R83's list for this stage",
    "route53-change-records": "route53:ChangeResourceRecordSets is forbidden (the route53 service)",
    # the task's own examples
    "lambda-star-action": "lambda:* is forbidden (a wildcard action)",
    "distribution-tag-dropped": "a distribution action without the resource-tag condition",
    "pinned-wildcard-distribution": "a wildcard distribution after pinning",
}

MORE_VIOLATIONS = {
    "old-policy-version": (
        "pinned",
        lambda d, c: d.__setitem__("Version", "2008-10-17"),
        "Version is not 2012-10-17",
    ),
    "extra-top-level-key": (
        "pinned",
        lambda d, c: d.__setitem__("Id", "x"),
        "top-level keys",
    ),
    "duplicate-sid": (
        "pinned",
        add_statement("CallerIdentity", "sts:GetCallerIdentity", "*"),
        "duplicate Sid",
    ),
    "principal-in-an-identity-policy": (
        "pinned",
        edit("CallerIdentity", Principal="*"),
        "an identity policy names a Principal",
    ),
    "not-resource": (
        "pinned",
        edit("DemoFunction", Resource=None, NotResource="arn:aws:lambda:*:*:function:other"),
        "NotResource",
    ),
    "condition-where-none-belongs": (
        "pinned",
        edit("DemoFunction", Condition={"StringEquals": {"aws:RequestedRegion": "us-east-1"}}),
        "an unexpected condition",
    ),
    "resource-tag-by-string-like": (
        "pinned",
        edit(
            "TaggedDemoDistribution",
            Condition={"StringLike": {"aws:ResourceTag/project": "draftsmith-*"}},
        ),
        "StringLike outside the state-prefix listing",
    ),
    "resource-tag-negated": (
        "first-application",
        edit(
            "TaggedDemoDistribution",
            Condition={"StringNotEquals": {"aws:ResourceTag/project": "draftsmith-demo"}},
        ),
        "condition operator StringNotEquals",
    ),
    "resource-tag-if-exists": (
        "first-application",
        edit(
            "TaggedDemoDistribution",
            Condition={"StringEqualsIfExists": {"aws:ResourceTag/project": "draftsmith-demo"}},
        ),
        "condition operator StringEqualsIfExists",
    ),
    "resource-tag-for-another-project": (
        "first-application",
        edit(
            "TaggedDemoDistribution",
            Condition={"StringEquals": {"aws:ResourceTag/project": "payroll"}},
        ),
        "a distribution action without the resource-tag condition",
    ),
    "resource-tag-plus-a-second-key": (
        "first-application",
        edit(
            "TaggedDemoDistribution",
            Condition={
                "StringEquals": {"aws:ResourceTag/project": "draftsmith-demo"},
                "Null": {"aws:ResourceTag/project": "true"},
            },
        ),
        "a distribution action without the resource-tag condition",
    ),
    "passrole-to-another-service": (
        "pinned",
        edit(
            "ExecutionRolePassToLambda",
            Condition={"StringEquals": {"iam:PassedToService": "ec2.amazonaws.com"}},
        ),
        "PassRole not conditioned on lambda.amazonaws.com",
    ),
    "list-bucket-any-prefix-pattern": (
        "pinned",
        edit("StateBucketListDemoPrefix", Condition={"StringLike": {"s3:prefix": ["*"]}}),
        "ListBucket not confined to the demo/ prefix",
    ),
    "state-objects-in-another-bucket": (
        "pinned",
        edit("StateObjectsUnderDemo", Resource="arn:aws:s3:::other-bucket/demo/*"),
        "is outside its R83 scope",
    ),
    "empty-action": ("pinned", edit("CallerIdentity", Action=[]), "no Action or no Resource"),
    "mixed-scopes-in-one-statement": (
        "pinned",
        edit("DescribeLogGroups", Action=["logs:DescribeLogGroups", "iam:GetRole"]),
        "actions with different scopes share one statement",
    ),
}


class TestRejectedForTheNamedReason:
    @pytest.mark.parametrize("name", sorted(NAMED_REASONS))
    def test_ac29_ac34_each_named_violation_is_rejected_for_its_own_reason(self, name: str) -> None:
        stage, change = VIOLATIONS[name]
        document, context = mutated(stage, change)
        problems = deploy_policy_problems(document, context)
        assert any(NAMED_REASONS[name] in problem for problem in problems), problems

    @pytest.mark.parametrize("name", sorted(MORE_VIOLATIONS))
    def test_r83_r92_more_violations_each_rejected_for_its_reason(self, name: str) -> None:
        stage, change, reason = MORE_VIOLATIONS[name]
        document, context = mutated(stage, change)
        problems = deploy_policy_problems(document, context)
        assert any(reason in problem for problem in problems), problems

    def test_r82_a_second_statement_in_the_trust_policy_is_rejected(self) -> None:
        document = copy.deepcopy(render_trust(Context()))
        second = copy.deepcopy(document["Statement"][0])
        second["Sid"] = "Second"
        document["Statement"].append(second)
        assert "2 statements, not one" in trust_policy_problems(document, Context(), SUBJECTS)

    def test_r82_string_like_is_seen_wherever_it_sits(self) -> None:
        """AC29 names a ``StringLike`` subject with a wildcard; it is rejected
        as ``StringLike`` and, separately, as a wildcard subject under
        ``StringEquals`` — two rules, each shown alone."""
        like = trust_violation(TRUST_VIOLATIONS["string-like-wildcard-subject"])
        assert "StringLike appears" in trust_policy_problems(like, Context(), SUBJECTS)
        wild = trust_violation(TRUST_VIOLATIONS["wildcard-subject"])
        problems = trust_policy_problems(wild, Context(), SUBJECTS)
        assert "StringLike appears" not in problems
        assert any("is not an exact repo: subject" in problem for problem in problems)
        nested = copy.deepcopy(render_trust(Context()))
        nested["Statement"][0]["Condition"]["ForAnyValue:StringLike"] = {SUB: "repo:owner/*"}
        assert "StringLike appears" in trust_policy_problems(nested, Context(), SUBJECTS)

    @pytest.mark.parametrize(
        ("change", "reason"),
        [
            (
                lambda d: d["Statement"][0].__setitem__("Condition", {"Bool": {"x": "true"}}),
                "unexpected Condition or Principal",
            ),
            (
                lambda d: d["Statement"][0].__setitem__("Principal", "*"),
                "unexpected Condition or Principal",
            ),
            (lambda d: d["Statement"][0].__setitem__("Effect", "Deny"), "Effect is not Allow"),
        ],
        ids=["condition", "principal", "deny"],
    )
    def test_r84_the_execution_judgement_sees_more_than_actions(
        self, change: Any, reason: str
    ) -> None:
        document = copy.deepcopy(render_execution(Context()))
        change(document)
        problems = execution_policy_problems(document, Context())
        assert any(reason in problem for problem in problems), problems

    @pytest.mark.parametrize(
        ("change", "reason"),
        [
            (lambda d: d["Statement"].append(dict(d["Statement"][0], Sid="B")), "one statement"),
            (
                lambda d: d["Statement"][0].__setitem__("Action", "sts:AssumeRoleWithWebIdentity"),
                "Action is",
            ),
            (
                lambda d: d["Statement"][0].__setitem__(
                    "Condition", {"StringEquals": {"aws:SourceAccount": "123456789012"}}
                ),
                "a condition on the Lambda trust",
            ),
            (lambda d: d["Statement"][0].__setitem__("Principal", {"AWS": "*"}), "Principal is"),
        ],
        ids=["second-statement", "other-action", "condition", "any-principal"],
    )
    def test_r84_the_execution_trust_judgement_has_teeth(self, change: Any, reason: str) -> None:
        document = copy.deepcopy(iam_tf_documents(Context())["execution_trust"])
        change(document)
        problems = execution_trust_problems(document)
        assert any(reason in problem for problem in problems), problems


class TestRenderingRefusesWhatR81DoesNotDescribe:
    def test_r81_a_directive_or_an_escape_is_not_rendered(self) -> None:
        for text in ('{"a": "%{ if x }y%{ endif }"}', '{"a": "$${name_prefix}"}'):
            with pytest.raises(AssertionError):
                render_text(text, Context().deploy_values())

    def test_r81_a_placeholder_with_no_value_is_an_error_not_an_empty_string(self) -> None:
        with pytest.raises(KeyError):
            render_text('{"a": "${nobody_supplies_this}"}', Context().deploy_values())

    def test_r81_the_array_placeholder_takes_an_array_and_nothing_else(self) -> None:
        with pytest.raises(TypeError):
            render_text('{"a": ${github_oidc_subjects}}', {"github_oidc_subjects": "repo:a/b"})
        rendered = render_text('{"a": ${github_oidc_subjects}}', {"github_oidc_subjects": ["x"]})
        assert json.loads(rendered) == {"a": ["x"]}

    @pytest.mark.parametrize("template", TEMPLATES, ids=lambda path: path.name)
    def test_r81_no_template_holds_an_escaped_placeholder(self, template: Any) -> None:
        assert "$${" not in template.read_text(encoding="utf-8")

    def test_r81_every_statement_of_the_deploy_template_has_a_sid(self) -> None:
        """``iam.tf`` filters on ``statement.Sid``; a statement without one
        could not be dropped by R81's rule, and Terraform would fail on it."""
        raw = json.loads(render_text(DEPLOY_TEMPLATE.read_text(), Context().deploy_values()))
        assert all(isinstance(s.get("Sid"), str) and s["Sid"] for s in raw["Statement"])
        assert len(raw["Statement"]) == 17  # S53 tag-on-create; S54 the two Lambda statements
