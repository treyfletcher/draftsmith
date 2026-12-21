"""R81, R85, R90-R92 (AC29 inventory, AC34, AC36): the bootstrap root read offline.

The bootstrap is applied by hand and only validated in CI, so nothing but
these tests looks at what it would create. Counts, validations and
postconditions are evaluated with ``tests/hcl_eval.py`` in the four stages of
R90/R92 (pinned or not, hostname or not); each scan is shown to fire on a
sample that breaks it. The policy documents themselves are
``test_r81_r84_policies.py``'s.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from .hcl_eval import (
    Block,
    Evaluator,
    Ref,
    evaluate,
    read_file,
    read_root,
    root_evaluator,
    validation_passes,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
BOOTSTRAP = REPO_ROOT / "infra" / "bootstrap"
DEMO = REPO_ROOT / "infra" / "demo"

INVENTORY = {
    "aws_iam_openid_connect_provider.github",
    "aws_iam_role.deploy",
    "aws_iam_role_policy.deploy",
    "aws_iam_role.execution",
    "aws_iam_role_policy.execution",
    "aws_s3_bucket.state",
    "aws_s3_bucket_versioning.state",
    "aws_s3_bucket_server_side_encryption_configuration.state",
    "aws_s3_bucket_public_access_block.state",
    "aws_s3_bucket_policy.state",
    "aws_cloudfront_origin_access_control.function",
    "aws_budgets_budget.demo",
    "aws_acm_certificate.demo",
    "aws_route53_record.certificate_validation",
    "aws_acm_certificate_validation.demo",
    "aws_route53_record.alias_a",
    "aws_route53_record.alias_aaaa",
}
#: S52 (2026-12-21): the increment-7 activation is forgotten, never destroyed.
#: (Reviewer: this replaces ``aws_ce_cost_allocation_tag.project`` in the
#: inventory above, and its row in ``COUNTED`` below, as the ruling requires.)
RETIRED_COST_TAG = "aws_ce_cost_allocation_tag.project"
DATA = {
    "aws_caller_identity.current",
    "aws_partition.current",
    "aws_iam_openid_connect_provider.github",
    "aws_route53_zone.demo",
    "aws_cloudfront_distribution.demo",
}
REQUIRED = {
    "github_oidc_subjects": ["repo:owner/draftsmith:environment:hosted-demo"],
    "demo_budget_amount": 5,
    "budget_alert_email": "owner@example.com",
}
DOMAIN = "draftsmith.example.com"
ZONE = "example.com"
DISTRIBUTION = "E1DEMODIST0001"

# (pinned, hostname) -> bootstrap variables
STAGES = {
    "first-application": {},
    "first-application-hostname": {"custom_domain": DOMAIN, "route53_zone_name": ZONE},
    "pinned": {"distribution_id": DISTRIBUTION},
    "pinned-hostname": {
        "custom_domain": DOMAIN,
        "route53_zone_name": ZONE,
        "distribution_id": DISTRIBUTION,
    },
}


@pytest.fixture(scope="module")
def root() -> Any:
    return read_root(BOOTSTRAP)


def evaluator(root: Any, **variables: Any) -> Any:
    return root_evaluator(root, {**REQUIRED, **variables})


def inventory_problems(root: Any) -> list[str]:
    problems = []
    if set(root.resources) != INVENTORY:
        problems.append(f"resources differ from R81's: {sorted(set(root.resources) ^ INVENTORY)}")
    if set(root.data) != DATA:
        problems.append(f"data sources differ: {sorted(set(root.data) ^ DATA)}")
    allowed = {
        "terraform",
        "provider",
        "variable",
        "output",
        "locals",
        "resource",
        "data",
        "removed",
    }
    problems.extend(f"a {kind} block" for kind in sorted(root.kinds() - allowed))
    return problems + removed_block_problems(root)


def traversal(tree: Any) -> str:
    """A bare reference such as ``aws_x.y``, read without evaluating it."""
    names = [str(t.children[0]) for t in tree.iter_subtrees_topdown() if t.data == "identifier"]
    if tree.data != "expr_term" or not names:
        return "<not a reference>"
    return ".".join(names)


def removed_block_problems(root: Any) -> list[str]:
    """S52, AC36: exactly one ``removed`` block, for the retired cost-tag
    activation, with ``lifecycle { destroy = false }`` and nothing else."""
    blocks = root.of_kind("removed")
    if len(blocks) != 1:
        return [f"{len(blocks)} removed blocks, not exactly one"]
    (block,) = blocks
    problems = []
    if set(block.attributes) != {"from"} or traversal(block.attributes["from"]) != RETIRED_COST_TAG:
        problems.append(f"the removed block is not exactly from = {RETIRED_COST_TAG}")
    lifecycles = block.children("lifecycle")
    if [b.kind for b in block.blocks] != ["lifecycle"] or len(lifecycles) != 1:
        problems.append("the removed block does not hold exactly one lifecycle block")
    else:
        (lifecycle,) = lifecycles
        destroy = lifecycle.attributes.get("destroy")
        literal = (
            []
            if destroy is None
            else [t for t in destroy.iter_subtrees() if t.data == "literal_value"]
        )
        if (
            set(lifecycle.attributes) != {"destroy"}
            or lifecycle.blocks
            or len(literal) != 1
            or str(literal[0].children[0]) != "false"
        ):
            problems.append("the removed block's lifecycle is not exactly destroy = false")
    return problems


def with_self(ev: Evaluator, value: Any) -> Evaluator:
    """``ev`` with ``self`` bound, as in a postcondition."""
    return Evaluator({**ev.scope, "self": value}, module_path=ev.module_path)


def copy_with(tmp_path: Path, name: str, text: str) -> Path:
    copy = tmp_path / "bootstrap"
    shutil.copytree(BOOTSTRAP, copy, ignore=shutil.ignore_patterns(".terraform*"))
    (copy / name).write_text(text, encoding="utf-8")
    return copy


# --- R81: the closed inventory --------------------------------------------------------------------


class TestInventoryR81:
    def test_ac29_the_inventory_is_exactly_r81s(self, root: Any) -> None:
        assert set(root.resources) == INVENTORY
        assert set(root.data) == DATA
        assert inventory_problems(root) == []

    @pytest.mark.parametrize(
        "extra",
        [
            'resource "aws_route53_zone" "z" {\n  name = "example.com"\n}\n',
            'resource "aws_iam_user" "u" {\n  name = "x"\n}\n',
            'resource "aws_cloudfront_distribution" "d" {\n  enabled = true\n}\n',
            'resource "aws_iam_role" "third" {\n  name = "x"\n}\n',
            'data "aws_s3_bucket" "other" {\n  bucket = "x"\n}\n',
            'module "m" {\n  source = "./m"\n}\n',
            'import {\n  to = aws_route53_zone.z\n  id = "Z1"\n}\n',
        ],
    )
    def test_ac29_an_added_block_fails_the_inventory(self, tmp_path: Path, extra: str) -> None:
        assert inventory_problems(read_root(copy_with(tmp_path, "extra.tf", extra))) != []

    def test_r81_variables_and_which_have_no_default(self, root: Any) -> None:
        assert set(root.variables) == {
            "aws_region",
            "name_prefix",
            "create_oidc_provider",
            "github_oidc_subjects",
            "custom_domain",
            "route53_zone_name",
            "distribution_id",
            "demo_budget_amount",
            "budget_alert_email",
        }
        ev = evaluator(root)
        defaults = {
            name: ev.evaluate(block.attributes["default"])
            for name, block in root.variables.items()
            if "default" in block.attributes
        }
        assert defaults == {
            "aws_region": "us-east-1",
            "name_prefix": "draftsmith-demo",
            "create_oidc_provider": True,
            "custom_domain": "",
            "route53_zone_name": "",
            "distribution_id": "",
        }

    def test_r81_outputs(self, root: Any) -> None:
        assert set(root.outputs) == {
            "deploy_role_arn",
            "execution_role_arn",
            "state_bucket",
            "origin_access_control_id",
            "acm_certificate_arn",
        }

    @pytest.mark.parametrize(
        ("name", "reference"),
        [
            ("deploy_role_arn", "aws_iam_role.deploy.arn"),
            ("execution_role_arn", "aws_iam_role.execution.arn"),
            ("state_bucket", "aws_s3_bucket.state.bucket"),
            ("origin_access_control_id", "aws_cloudfront_origin_access_control.function.id"),
        ],
    )
    def test_r81_each_output_is_the_value_its_name_says(
        self, root: Any, name: str, reference: str
    ) -> None:
        """``execution_role_arn`` becomes the function's role and
        ``deploy_role_arn`` the role the pipeline assumes: the two exchanged
        would run the demo's code with the pipeline's permissions."""
        value = evaluator(root).evaluate(root.outputs[name].attributes["value"])
        assert value == Ref(reference)

    @pytest.mark.parametrize("stage", list(STAGES))
    def test_r90_the_certificate_output_is_empty_exactly_without_a_hostname(
        self, root: Any, stage: str
    ) -> None:
        ev = root_evaluator(
            root,
            {**REQUIRED, **STAGES[stage]},
            aws_acm_certificate_validation={"demo": [{"certificate_arn": "arn:cert"}]},
        )
        value = ev.evaluate(root.outputs["acm_certificate_arn"].attributes["value"])
        assert value == ("arn:cert" if "custom_domain" in STAGES[stage] else "")

    def test_r81_versions_match_the_demo_root(self, root: Any) -> None:
        demo = read_root(DEMO)
        (mine,) = root.of_kind("terraform")
        (theirs,) = demo.of_kind("terraform")
        ev = evaluator(root)
        assert ev.evaluate(mine.attributes["required_version"]) == ">= 1.11, < 2.0.0"
        assert ev.evaluate(mine.child("required_providers").attributes["aws"]) == {
            "source": "hashicorp/aws",
            "version": "~> 6.0",
        }
        demo_ev = root_evaluator(demo, {})
        assert demo_ev.evaluate(theirs.child("required_providers").attributes["aws"]) == (
            ev.evaluate(mine.child("required_providers").attributes["aws"])
        )
        assert mine.children("backend") == [], "the bootstrap's state stays local with the owner"


# --- R90/R92: what each stage declares ------------------------------------------------------------

COUNTED = {
    # address -> (needs hostname, needs pinned); None = the OIDC switch
    "aws_acm_certificate.demo": (True, False),
    "aws_route53_record.certificate_validation": (True, False),
    "aws_acm_certificate_validation.demo": (True, False),
    "data.aws_route53_zone.demo": (True, False),
    "aws_route53_record.alias_a": (True, True),
    "aws_route53_record.alias_aaaa": (True, True),
    "data.aws_cloudfront_distribution.demo": (False, True),
}


def block_at(root: Any, address: str) -> Block:
    if address.startswith("data."):
        return root.data[address.removeprefix("data.")]
    return root.resource(address)


class TestStagesR90R92:
    @pytest.mark.parametrize("stage", list(STAGES))
    @pytest.mark.parametrize("address", list(COUNTED))
    def test_r90_r91_r92_each_conditional_block_exists_in_exactly_its_stages(
        self, root: Any, stage: str, address: str
    ) -> None:
        hostname = "custom_domain" in STAGES[stage]
        pinned = "distribution_id" in STAGES[stage]
        needs_hostname, needs_pinned = COUNTED[address]
        expected = int((hostname or not needs_hostname) and (pinned or not needs_pinned))
        count = evaluator(root, **STAGES[stage]).evaluate(
            block_at(root, address).attributes["count"]
        )
        assert count == expected

    def test_r81_every_other_block_is_unconditional(self, root: Any) -> None:
        counted = {f"data.{a}" for a, b in root.data.items() if "count" in b.attributes} | {
            a for a, b in root.resources.items() if "count" in b.attributes
        }
        assert counted == set(COUNTED) | {
            "aws_iam_openid_connect_provider.github",
            "data.aws_iam_openid_connect_provider.github",
        }
        for block in [*root.resources.values(), *root.data.values()]:
            assert "for_each" not in block.attributes

    @pytest.mark.parametrize("create", [True, False])
    def test_r81_the_oidc_provider_is_created_or_looked_up_never_both(
        self, root: Any, create: bool
    ) -> None:
        ev = evaluator(root, create_oidc_provider=create)
        made = ev.evaluate(
            root.resource("aws_iam_openid_connect_provider.github").attributes["count"]
        )
        found = ev.evaluate(root.data["aws_iam_openid_connect_provider.github"].attributes["count"])
        assert (made, found) == ((1, 0) if create else (0, 1))

    def test_r82_the_oidc_provider_is_githubs_with_the_sts_audience(self, root: Any) -> None:
        ev = evaluator(root)
        provider = root.resource("aws_iam_openid_connect_provider.github")
        assert (
            ev.evaluate(provider.attributes["url"]) == "https://token.actions.githubusercontent.com"
        )
        assert ev.evaluate(provider.attributes["client_id_list"]) == ["sts.amazonaws.com"]
        lookup = root.data["aws_iam_openid_connect_provider.github"]
        assert ev.evaluate(lookup.attributes["url"]) == ev.evaluate(provider.attributes["url"])


# --- R90: certificate, zone and records -----------------------------------------------------------


def record_problems(root: Any) -> list[str]:
    """R90: every record carries the literal ``allow_overwrite = false``."""
    problems = []
    for address, block in root.resources.items():
        if not address.startswith("aws_route53_record."):
            continue
        tree = block.attributes.get("allow_overwrite")
        if tree is None:
            problems.append(f"{address} leaves allow_overwrite unset")
            continue
        literal = [t for t in tree.iter_subtrees() if t.data == "literal_value"]
        if tree.data != "expr_term" or len(literal) != 1 or str(literal[0].children[0]) != "false":
            problems.append(f"{address} allow_overwrite is not the literal false")
    return problems


SAMPLE_RECORD = """
resource "aws_route53_record" "extra" {{
  zone_id = "Z1"
  name    = "x.example.com"
  type    = "TXT"
  ttl     = 60
  records = ["x"]
{line}
}}
"""


class TestCertificateAndDnsR90:
    def test_ac34_every_record_refuses_to_overwrite(self, root: Any) -> None:
        records = [a for a in root.resources if a.startswith("aws_route53_record.")]
        assert len(records) == 3
        assert record_problems(root) == []

    @pytest.mark.parametrize(
        "line",
        [
            "  allow_overwrite = true",
            "",
            "  allow_overwrite = var.create_oidc_provider",
            "  allow_overwrite = !false",
        ],
    )
    def test_ac34_the_same_check_rejects_a_record_that_could_overwrite(
        self, tmp_path: Path, line: str
    ) -> None:
        copy = copy_with(tmp_path, "extra.tf", SAMPLE_RECORD.format(line=line))
        assert record_problems(read_root(copy)) != []

    def test_ac34_the_certificate_is_exactly_the_domain_in_us_east_1(self, root: Any) -> None:
        certificate = root.resource("aws_acm_certificate.demo")
        ev = evaluator(root, **STAGES["first-application-hostname"])
        assert ev.evaluate(certificate.attributes["domain_name"]) == DOMAIN
        assert ev.evaluate(certificate.attributes["validation_method"]) == "DNS"
        assert ev.evaluate(certificate.attributes["provider"]) == Ref("aws.us_east_1")
        assert "subject_alternative_names" not in certificate.attributes
        assert certificate.children("validation_option") == []
        validation = root.resource("aws_acm_certificate_validation.demo")
        assert ev.evaluate(validation.attributes["provider"]) == Ref("aws.us_east_1")

    def test_r90_issuance_waits_on_the_validation_record(self, root: Any) -> None:
        """R90 (b): "creates the validation record in the zone and waits for
        issuance" — the waiting resource must name this certificate and this
        record, or apply returns before the certificate can be used."""
        validation = root.resource("aws_acm_certificate_validation.demo")
        ev = evaluator(root, **STAGES["first-application-hostname"])
        assert ev.evaluate(validation.attributes["certificate_arn"]) == Ref(
            "aws_acm_certificate.demo[0].arn"
        )
        assert ev.evaluate(validation.attributes["validation_record_fqdns"]) == [
            Ref("aws_route53_record.certificate_validation[0].fqdn")
        ]
        output = root.outputs["acm_certificate_arn"].attributes["value"]
        assert ev.evaluate(output) == Ref("aws_acm_certificate_validation.demo[0].certificate_arn")

    def test_r90_the_us_east_1_provider_is_pinned_to_that_region(self, root: Any) -> None:
        providers = {
            evaluator(root).evaluate(p.attributes["alias"]) if "alias" in p.attributes else None: p
            for p in root.of_kind("provider")
        }
        assert set(providers) == {None, "us_east_1"}
        ev = evaluator(root, aws_region="eu-west-1")
        assert ev.evaluate(providers["us_east_1"].attributes["region"]) == "us-east-1"
        assert ev.evaluate(providers[None].attributes["region"]) == "eu-west-1"

    def test_ac34_the_zone_lookup_is_public_by_name_and_checked(self, root: Any) -> None:
        zone = root.data["aws_route53_zone.demo"]
        ev = evaluator(root, **STAGES["first-application-hostname"])
        assert ev.evaluate(zone.attributes["name"]) == ZONE
        assert ev.evaluate(zone.attributes["private_zone"]) is False
        assert set(zone.attributes) == {"count", "name", "private_zone"}
        (condition,) = zone.child("lifecycle").children("postcondition")
        check = condition.attributes["condition"]
        assert with_self(ev, {"zone_id": "Z1", "private_zone": False}).evaluate(check) is True
        assert with_self(ev, {"zone_id": "Z1", "private_zone": True}).evaluate(check) is False
        assert with_self(ev, {"zone_id": "", "private_zone": False}).evaluate(check) is False

    def test_ac34_nothing_is_substituted_when_the_zone_is_absent(self) -> None:
        for path in sorted(BOOTSTRAP.glob("*.tf")):
            text = path.read_text(encoding="utf-8")
            for function in ("try", "coalesce", "coalescelist", "can"):
                if path.name == "variables.tf" and function == "can":
                    continue  # validations use can(regex(...)), not as a fallback
                assert not re.search(rf"\b{function}\s*\(", text), (path.name, function)

    def test_r90_the_validation_record_is_the_certificates(self, root: Any) -> None:
        record = root.resource("aws_route53_record.certificate_validation")
        ev = root_evaluator(
            root,
            {**REQUIRED, **STAGES["first-application-hostname"]},
            aws_acm_certificate={
                "demo": [
                    {
                        "domain_validation_options": [
                            {
                                "resource_record_name": "_x.draftsmith.example.com.",
                                "resource_record_type": "CNAME",
                                "resource_record_value": "_y.acm-validations.aws.",
                            }
                        ]
                    }
                ]
            },
            data={"aws_route53_zone": {"demo": [{"zone_id": "Z1"}]}},
        )
        assert ev.evaluate(record.attributes["name"]) == "_x.draftsmith.example.com."
        assert ev.evaluate(record.attributes["type"]) == "CNAME"
        assert ev.evaluate(record.attributes["records"]) == ["_y.acm-validations.aws."]
        assert ev.evaluate(record.attributes["zone_id"]) == "Z1"

    @pytest.mark.parametrize(("address", "kind"), [("alias_a", "A"), ("alias_aaaa", "AAAA")])
    def test_r90_the_alias_records_name_the_domain_and_point_at_the_looked_up_distribution(
        self, root: Any, address: str, kind: str
    ) -> None:
        record = root.resource(f"aws_route53_record.{address}")
        ev = root_evaluator(
            root,
            {**REQUIRED, **STAGES["pinned-hostname"]},
            data={
                "aws_route53_zone": {"demo": [{"zone_id": "Z1"}]},
                "aws_cloudfront_distribution": {
                    "demo": [
                        {"domain_name": "d1.cloudfront.net", "hosted_zone_id": "Z2FDTNDATAQYW2"}
                    ]
                },
            },
        )
        assert ev.evaluate(record.attributes["name"]) == DOMAIN
        assert ev.evaluate(record.attributes["type"]) == kind
        assert ev.evaluate(record.attributes["zone_id"]) == "Z1"
        alias = record.child("alias")
        assert ev.evaluate(alias.attributes["name"]) == "d1.cloudfront.net"
        assert ev.evaluate(alias.attributes["zone_id"]) == "Z2FDTNDATAQYW2"
        assert "records" not in record.attributes


# --- R92/R90 (c): the second application's checks on the distribution -----------------------------


class TestDistributionLookupR92:
    @pytest.fixture()
    def conditions(self, root: Any) -> list[Any]:
        lookup = root.data["aws_cloudfront_distribution.demo"]
        return [
            c.attributes["condition"] for c in lookup.child("lifecycle").children("postcondition")
        ]

    def passes(self, root: Any, conditions: list[Any], stage: str, **distribution: Any) -> bool:
        ev = with_self(
            evaluator(root, **STAGES[stage]), {"aliases": [], "tags": {}, **distribution}
        )
        return all(ev.evaluate(condition) is True for condition in conditions)

    def test_r92_the_lookup_is_by_the_given_id(self, root: Any) -> None:
        lookup = root.data["aws_cloudfront_distribution.demo"]
        assert evaluator(root, **STAGES["pinned"]).evaluate(lookup.attributes["id"]) == DISTRIBUTION

    @pytest.mark.parametrize("stage", ["pinned", "pinned-hostname"])
    def test_ac34_a_distribution_without_the_tag_is_refused_with_and_without_a_hostname(
        self, root: Any, conditions: list[Any], stage: str
    ) -> None:
        aliases = [DOMAIN]
        assert self.passes(
            root, conditions, stage, aliases=aliases, tags={"project": "draftsmith-demo"}
        )
        assert not self.passes(root, conditions, stage, aliases=aliases, tags={})
        assert not self.passes(root, conditions, stage, aliases=aliases, tags={"project": "other"})
        assert not self.passes(
            root, conditions, stage, aliases=aliases, tags={"Project": "draftsmith-demo"}
        )

    def test_r90_with_a_hostname_the_distribution_must_list_it(
        self, root: Any, conditions: list[Any]
    ) -> None:
        tags = {"project": "draftsmith-demo"}
        assert not self.passes(root, conditions, "pinned-hostname", aliases=[], tags=tags)
        assert not self.passes(
            root, conditions, "pinned-hostname", aliases=["other.example.com"], tags=tags
        )
        assert self.passes(root, conditions, "pinned", aliases=[], tags=tags)

    def test_r92_the_tag_check_follows_the_name_prefix(
        self, root: Any, conditions: list[Any]
    ) -> None:
        ev = evaluator(root, name_prefix="other-demo", **STAGES["pinned"])
        assert with_self(ev, {"aliases": [], "tags": {"project": "other-demo"}}).evaluate(
            conditions[0]
        )
        assert not with_self(ev, {"aliases": [], "tags": {"project": "draftsmith-demo"}}).evaluate(
            conditions[0]
        )


# --- Validations ----------------------------------------------------------------------------------

VALIDATIONS = [
    ("custom_domain", "", {}, True),
    ("custom_domain", DOMAIN, {"route53_zone_name": ZONE}, True),
    ("custom_domain", "a.b.example.com", {"route53_zone_name": ZONE}, True),
    ("custom_domain", ZONE, {"route53_zone_name": ZONE}, False),
    ("custom_domain", "draftsmith.other.com", {"route53_zone_name": ZONE}, False),
    ("custom_domain", "notexample.com", {"route53_zone_name": ZONE}, False),
    ("custom_domain", DOMAIN, {"route53_zone_name": ""}, False),
    ("custom_domain", DOMAIN, {}, False),
    ("custom_domain", "*.example.com", {"route53_zone_name": ZONE}, False),
    ("custom_domain", "Draftsmith.example.com", {"route53_zone_name": ZONE}, False),
    ("custom_domain", DOMAIN + ".", {"route53_zone_name": ZONE}, False),
    ("custom_domain", "-x.example.com", {"route53_zone_name": ZONE}, False),
    ("route53_zone_name", "", {}, True),
    ("route53_zone_name", ZONE, {}, True),
    ("route53_zone_name", ZONE + ".", {}, False),
    ("route53_zone_name", "Example.com", {}, False),
    ("github_oidc_subjects", ["repo:owner/draftsmith:environment:hosted-demo"], {}, True),
    ("github_oidc_subjects", [], {}, False),
    ("github_oidc_subjects", ["repo:owner/*"], {}, False),
    ("github_oidc_subjects", ["repo:owner/draftsmith:ref:refs/heads/ma?n"], {}, False),
    ("github_oidc_subjects", ["owner/draftsmith:environment:hosted-demo"], {}, False),
    (
        "github_oidc_subjects",
        ["repo:owner/draftsmith:environment:hosted-demo", "repo:*"],
        {},
        False,
    ),
    ("distribution_id", "", {}, True),
    ("distribution_id", DISTRIBUTION, {}, True),
    ("distribution_id", "e1demodist0001", {}, False),
    ("distribution_id", "arn:aws:cloudfront::123456789012:distribution/E1", {}, False),
    ("distribution_id", "*", {}, False),
    ("demo_budget_amount", 5, {}, True),
    ("demo_budget_amount", 0.5, {}, True),
    ("demo_budget_amount", 0, {}, False),
    ("demo_budget_amount", -1, {}, False),
    ("budget_alert_email", "owner@example.com", {}, True),
    ("budget_alert_email", "owner", {}, False),
    ("budget_alert_email", "owner@localhost", {}, False),
    ("budget_alert_email", "an owner@example.com", {}, False),
    ("budget_alert_email", "", {}, False),
    ("name_prefix", "draftsmith-demo", {}, True),
    ("name_prefix", "Draftsmith", {}, False),
]


@pytest.mark.parametrize(
    ("name", "value", "others", "ok"),
    VALIDATIONS,
    ids=[f"{n}={v!r}"[:60] for n, v, _, _ in VALIDATIONS],
)
def test_ac34_each_bootstrap_validation_accepts_and_rejects(
    root: Any, name: str, value: Any, others: dict[str, Any], ok: bool
) -> None:
    context = {k: v for k, v in {**REQUIRED, **others}.items() if k != name}
    assert validation_passes(root, name, value, **context) is ok


# --- R81: origin access control and state bucket --------------------------------------------------


class TestOriginAccessControlAndStateR81:
    def test_r77_r81_the_origin_access_control_has_the_three_settings(self, root: Any) -> None:
        control = root.resource("aws_cloudfront_origin_access_control.function")
        ev = evaluator(root, name_prefix="p-demo")
        assert ev.evaluate(control.attributes["name"]) == "p-demo-function"
        assert ev.evaluate(control.attributes["origin_access_control_origin_type"]) == "lambda"
        assert ev.evaluate(control.attributes["signing_behavior"]) == "always"
        assert ev.evaluate(control.attributes["signing_protocol"]) == "sigv4"

    def test_r81_the_state_bucket(self, root: Any) -> None:
        ev = root_evaluator(
            root,
            {**REQUIRED, "name_prefix": "p-demo"},
            data={"aws_caller_identity": {"current": {"account_id": "123456789012"}}},
            aws_s3_bucket={"state": {"id": "bucket-id", "arn": "arn:aws:s3:::b"}},
        )
        bucket = root.resource("aws_s3_bucket.state")
        assert ev.evaluate(bucket.attributes["bucket"]) == "p-demo-tfstate-123456789012"
        assert ev.evaluate(bucket.attributes["force_destroy"]) is False
        versioning = root.resource("aws_s3_bucket_versioning.state")
        assert (
            ev.evaluate(versioning.child("versioning_configuration").attributes["status"])
            == "Enabled"
        )
        encryption = root.resource("aws_s3_bucket_server_side_encryption_configuration.state")
        default = encryption.child("rule").child("apply_server_side_encryption_by_default")
        assert ev.evaluate(default.attributes["sse_algorithm"]) in {"AES256", "aws:kms"}
        block = root.resource("aws_s3_bucket_public_access_block.state")
        for flag in (
            "block_public_acls",
            "block_public_policy",
            "ignore_public_acls",
            "restrict_public_buckets",
        ):
            assert ev.evaluate(block.attributes[flag]) is True, flag
        for address in (
            "aws_s3_bucket_versioning.state",
            "aws_s3_bucket_server_side_encryption_configuration.state",
            "aws_s3_bucket_public_access_block.state",
            "aws_s3_bucket_policy.state",
        ):
            assert ev.evaluate(root.resource(address).attributes["bucket"]) == "bucket-id"

    def test_r81_the_bucket_policy_only_denies_insecure_transport(self, root: Any) -> None:
        ev = root_evaluator(
            root, REQUIRED, aws_s3_bucket={"state": {"id": "b", "arn": "arn:aws:s3:::b"}}
        )
        policy = json.loads(
            ev.evaluate(root.resource("aws_s3_bucket_policy.state").attributes["policy"])
        )
        (statement,) = policy["Statement"]
        assert statement["Effect"] == "Deny"
        assert statement["Condition"] == {"Bool": {"aws:SecureTransport": "false"}}
        assert sorted(statement["Resource"]) == ["arn:aws:s3:::b", "arn:aws:s3:::b/*"]
        assert statement["Action"] == "s3:*" and statement["Principal"] == "*"


def role_problems(root: Any) -> list[str]:
    """R81: the two roles are named for the prefix and each inline policy is
    attached to its own role — a deploy policy on the execution role would
    hand the function the pipeline's permissions, and the documents alone
    (``test_r81_r84_policies.py``) would not show it."""
    ev = evaluator(root, name_prefix="p-demo")
    problems = []
    for address, name in (
        ("aws_iam_role.deploy", "p-demo-deploy"),
        ("aws_iam_role.execution", "p-demo-exec"),
        ("aws_iam_role_policy.deploy", "p-demo-deploy"),
        ("aws_iam_role_policy.execution", "p-demo-exec"),
    ):
        if ev.evaluate(root.resource(address).attributes["name"]) != name:
            problems.append(f"{address} is not named {name}")
    for policy, role in (
        ("aws_iam_role_policy.deploy", "aws_iam_role.deploy"),
        ("aws_iam_role_policy.execution", "aws_iam_role.execution"),
    ):
        attached = ev.evaluate(root.resource(policy).attributes["role"])
        if attached != Ref(f"{role}.id"):
            problems.append(f"{policy} is attached to {attached}, not {role}")
    return problems


ROLE_BREAKS = {
    "deploy-policy-on-the-execution-role": (
        "  role   = aws_iam_role.deploy.id\n",
        "  role   = aws_iam_role.execution.id\n",
    ),
    "execution-policy-on-the-deploy-role": (
        "  role = aws_iam_role.execution.id\n",
        "  role = aws_iam_role.deploy.id\n",
    ),
    "deploy-role-not-named-for-the-prefix": (
        '  name                 = "${var.name_prefix}-deploy"\n',
        '  name                 = "deploy"\n',
    ),
    "execution-role-named-as-the-deploy-role": (
        '  name        = "${var.name_prefix}-exec"\n',
        '  name        = "${var.name_prefix}-deploy"\n',
    ),
}


class TestRolesR81:
    def test_r81_each_role_is_named_for_the_prefix_and_carries_its_own_policy(
        self, root: Any
    ) -> None:
        assert role_problems(root) == []

    @pytest.mark.parametrize("case", list(ROLE_BREAKS))
    def test_r81_the_same_check_sees_a_swapped_or_renamed_role(
        self, tmp_path: Path, case: str
    ) -> None:
        old, new = ROLE_BREAKS[case]
        copy = tmp_path / "bootstrap"
        shutil.copytree(BOOTSTRAP, copy, ignore=shutil.ignore_patterns(".terraform*"))
        iam = copy / "iam.tf"
        text = iam.read_text(encoding="utf-8")
        assert text.count(old) == 1, old
        iam.write_text(text.replace(old, new), encoding="utf-8")
        assert role_problems(read_root(copy)) != []


# --- R85, R91: budget and tag (AC36) --------------------------------------------------------------


class TestBudgetR85:
    @pytest.fixture()
    def budget(self, root: Any) -> Block:
        return root.resource("aws_budgets_budget.demo")

    def test_r85_a_monthly_cost_budget_named_for_the_prefix(self, root: Any, budget: Block) -> None:
        ev = evaluator(root, name_prefix="p-demo", demo_budget_amount=7)
        assert ev.evaluate(budget.attributes["name"]) == "p-demo"
        assert ev.evaluate(budget.attributes["budget_type"]) == "COST"
        assert ev.evaluate(budget.attributes["time_unit"]) == "MONTHLY"
        assert ev.evaluate(budget.attributes["limit_unit"]) == "USD"
        assert ev.evaluate(budget.attributes["limit_amount"]) == "7"
        assert budget.children("planned_limit") == []

    def test_ac36_the_budget_filters_by_the_project_tag(self, root: Any, budget: Block) -> None:
        (cost_filter,) = budget.children("cost_filter")
        for prefix in ("draftsmith-demo", "p-demo"):
            ev = evaluator(root, name_prefix=prefix)
            assert ev.evaluate(cost_filter.attributes["name"]) == "TagKeyValue"
            assert ev.evaluate(cost_filter.attributes["values"]) == [f"user:project${prefix}"]
        assert "cost_filters" not in budget.attributes

    def test_ac29_ac36_the_three_notifications(self, root: Any, budget: Block) -> None:
        ev = evaluator(root, budget_alert_email="someone@example.org")
        seen = []
        for notification in budget.children("notification"):
            values = {k: ev.evaluate(v) for k, v in notification.attributes.items()}
            assert values["comparison_operator"] == "GREATER_THAN"
            assert values["threshold_type"] == "PERCENTAGE"
            assert values["subscriber_email_addresses"] == ["someone@example.org"]
            assert "subscriber_sns_topic_arns" not in values
            seen.append((values["threshold"], values["notification_type"]))
        assert sorted(seen) == [(50, "ACTUAL"), (100, "ACTUAL"), (100, "FORECASTED")]

    def test_r91_s52_the_retired_activation_is_forgotten_not_destroyed(self, root: Any) -> None:
        """Replaces the increment-7 test of the activation resource (S52)."""
        assert RETIRED_COST_TAG not in root.resources
        assert removed_block_problems(root) == []


def committed_files() -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=True
    )
    return [name for name in result.stdout.decode().split("\0") if name]


VARIABLE_FILE = re.compile(r"(\.tfvars|\.tfvars\.json)$")
SECRET_ASSIGNMENT = re.compile(
    r"""(?:TF_VAR_)?(demo_budget_amount|budget_alert_email)["']?\s*[:=]\s*["']?[\w$.@-]+"""
)


def budget_value_problems(files: dict[str, str], budget_amount: Any) -> list[str]:
    """AC36: no committed amount or address. ``files`` maps committed paths to
    their text; ``budget_amount`` is the budget's ``limit_amount`` tree."""
    problems = [
        f"{name} is a committed variables file" for name in files if VARIABLE_FILE.search(name)
    ]
    numbers = [t for t in budget_amount.iter_subtrees() if t.data in {"int_lit", "float_lit"}]
    strings = [t for t in budget_amount.iter_subtrees() if t.data == "string_part"]
    if numbers or strings:
        problems.append("the budget's limit_amount holds a literal")
    for name, text in files.items():
        if name.startswith(("docs/", "tests/")) or name.endswith(".md"):
            continue
        for match in SECRET_ASSIGNMENT.finditer(text):
            line = text[: match.start()].count("\n") + 1
            problems.append(f"{name}:{line} assigns {match.group(1)}")
    return problems


def tracked_infra_and_ci_text() -> dict[str, str]:
    files = {}
    for name in committed_files():
        path = REPO_ROOT / name
        wanted = VARIABLE_FILE.search(name) or name.startswith((".github/", "infra/", "hosting/"))
        if wanted and path.is_file():
            files[name] = path.read_text(encoding="utf-8", errors="replace")
    return files


class TestNoCommittedBudgetValuesAC36:
    def test_ac36_amount_and_address_have_no_default(self, root: Any) -> None:
        for name in ("demo_budget_amount", "budget_alert_email"):
            assert "default" not in root.variables[name].attributes
            assert evaluator(root).evaluate(root.variables[name].attributes["nullable"]) is False

    def test_ac36_nothing_commits_an_amount_or_address(self, root: Any) -> None:
        amount = root.resource("aws_budgets_budget.demo").attributes["limit_amount"]
        assert budget_value_problems(tracked_infra_and_ci_text(), amount) == []

    @pytest.mark.parametrize(
        ("name", "text"),
        [
            ("infra/bootstrap/terraform.tfvars", 'name_prefix = "x"\n'),
            ("infra/bootstrap/owner.auto.tfvars", "demo_budget_amount = 5\n"),
            ("infra/bootstrap/owner.tfvars.json", '{"demo_budget_amount": 5}\n'),
            (".github/workflows/bootstrap.yml", "env:\n  TF_VAR_demo_budget_amount: 5\n"),
            (".github/workflows/bootstrap.yml", 'env:\n  TF_VAR_budget_alert_email: "a@b.co"\n'),
            ("infra/bootstrap/billing.tf", 'locals {\n  budget_alert_email = "a@b.co"\n}\n'),
        ],
    )
    def test_ac36_the_same_scan_fails_on_a_sample_with_a_value(
        self, root: Any, name: str, text: str
    ) -> None:
        amount = root.resource("aws_budgets_budget.demo").attributes["limit_amount"]
        files = {**tracked_infra_and_ci_text(), name: text}
        assert budget_value_problems(files, amount) != []

    @pytest.mark.parametrize(
        "literal", ["5", '"5"', "tostring(5)", "tostring(var.demo_budget_amount + 1)"]
    )
    def test_ac36_the_same_scan_fails_on_a_literal_amount_in_the_budget(
        self, tmp_path: Path, literal: str
    ) -> None:
        copy = tmp_path / "bootstrap"
        shutil.copytree(BOOTSTRAP, copy, ignore=shutil.ignore_patterns(".terraform*"))
        billing = copy / "billing.tf"
        text = billing.read_text(encoding="utf-8")
        assert "limit_amount = tostring(var.demo_budget_amount)" in text
        billing.write_text(
            text.replace(
                "limit_amount = tostring(var.demo_budget_amount)", f"limit_amount = {literal}"
            ),
            encoding="utf-8",
        )
        amount = read_root(copy).resource("aws_budgets_budget.demo").attributes["limit_amount"]
        assert budget_value_problems({}, amount) != []


# --- Security considerations, "Secrets. There are none" -------------------------------------------

EXAMPLE_ACCOUNT = "123456789012"  # the documentation account id the test files use
IDENTITY_PATTERNS = {
    "an AWS access key id": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "a private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "an e-mail address": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}"),
    # twelve digits standing alone — not inside a hash, nor the last group of a UUID
    "an AWS account id": re.compile(r"(?<![0-9A-Za-z])(?<![0-9a-f]{4}-)[0-9]{12}(?![0-9A-Za-z])"),
}


def identity_problems(files: dict[str, str]) -> list[str]:
    """Nothing committed under ``infra/``, ``hosting/`` or ``.github/`` is a
    credential or identifies the owner's account or mailbox: the account id
    comes from the caller's identity at apply time and the address is an
    uncommitted input (R81, R85)."""
    problems = []
    for name, text in sorted(files.items()):
        for label, pattern in IDENTITY_PATTERNS.items():
            for match in pattern.finditer(text):
                if match.group(0) == EXAMPLE_ACCOUNT:
                    continue
                line = text[: match.start()].count("\n") + 1
                problems.append(f"{name}:{line} holds {label}")
    return problems


class TestNothingCommittedIsACredentialOrAnIdentity:
    def test_secrets_no_key_account_or_address_under_infra_hosting_or_the_workflows(self) -> None:
        files = tracked_infra_and_ci_text()
        assert len(files) >= 25, "the scan reads the roots, the scripts and the workflow"
        assert {
            "infra/bootstrap/iam.tf",
            "hosting/requirements.lock",
            ".github/workflows/ci.yml",
        } <= (set(files))
        assert identity_problems(files) == []

    @pytest.mark.parametrize(
        ("text", "label"),
        [
            ('access_key = "AKIAIOSFODNN7EXAMPLE"\n', "an AWS access key id"),
            ("-----BEGIN OPENSSH PRIVATE KEY-----\n", "a private key"),
            ("-----BEGIN PRIVATE KEY-----\n", "a private key"),
            ('subscriber_email_addresses = ["someone@example.org"]\n', "an e-mail address"),
            ('account_id = "210987654321"\n', "an AWS account id"),
            ("arn:aws:iam::210987654321:role/x\n", "an AWS account id"),
            ('bucket = "draftsmith-demo-tfstate-210987654321"\n', "an AWS account id"),
        ],
    )
    def test_secrets_the_same_scan_sees_one(self, text: str, label: str) -> None:
        problems = identity_problems({"infra/bootstrap/extra.tf": text})
        assert problems == [f"infra/bootstrap/extra.tf:1 holds {label}"]

    def test_secrets_the_scan_does_not_mistake_a_hash_or_an_action_pin_for_one(self) -> None:
        harmless = (
            "    --hash=sha256:123456789012ab" + "0" * 50 + "\n"
            '    "zh:116da9e475b3ea531f3bece1554acd8cd0ef3818df67101306be80873d835d7e",\n'
            "      - uses: actions/checkout@v4\n"
            "arn:aws:iam::123456789012:role/draftsmith-demo-exec\n"
            "arn:aws:acm:us-east-1:123456789012:certificate/0bd1f2c3-1111-2222-3333-444455556666\n"
        )
        assert identity_problems({"x": harmless}) == []


# --- R91: default tags in both roots --------------------------------------------------------------


class TestDefaultTagsR91:
    @pytest.mark.parametrize("prefix", ["draftsmith-demo", "p-demo"])
    def test_ac36_every_provider_of_both_roots_tags_project_with_its_prefix(
        self, prefix: str
    ) -> None:
        for path in (DEMO, BOOTSTRAP):
            root = read_root(path)
            variables = {"name_prefix": prefix}
            if path == BOOTSTRAP:
                variables.update(REQUIRED)
            else:
                variables.update(
                    package_path="p.zip",
                    execution_role_arn="arn:aws:iam::123456789012:role/x",
                    origin_access_control_id="E2",
                )
            ev = root_evaluator(root, variables)
            providers = root.of_kind("provider")
            assert providers
            for provider in providers:
                tags = ev.evaluate(provider.child("default_tags").attributes["tags"])
                assert tags == {"project": prefix}, path.name


#: R91's own list of what carries the tag, as the addresses that declare it.
R91_NAMED = {
    "demo": {
        "aws_lambda_function.demo",
        "aws_dynamodb_table.sessions",
        "aws_cloudwatch_log_group.function",
        "aws_cloudfront_distribution.demo",
    },
    "bootstrap": {
        "aws_iam_role.deploy",
        "aws_iam_role.execution",
        "aws_s3_bucket.state",
        "aws_acm_certificate.demo",
        "aws_budgets_budget.demo",
    },
}
TAG_SENTINEL = "sentinel-prefix"


def tag_variables(path: Path) -> dict[str, Any]:
    """Enough variables to evaluate either root, with a ``name_prefix`` no file contains."""
    if path.name == "demo":
        required: dict[str, Any] = {
            "package_path": "p.zip",
            "execution_role_arn": "arn:aws:iam::123456789012:role/x",
            "origin_access_control_id": "E2",
        }
    else:
        required = dict(REQUIRED)
    return {**required, "name_prefix": TAG_SENTINEL}


def provider_key(block: Block) -> str:
    if "alias" not in block.attributes:
        return "aws"
    return f"aws.{evaluate(block.attributes['alias'])}"


def tag_problems(path: Path) -> list[str]:
    """R91: the tag ``project = <name_prefix>`` reaches every resource through
    provider default tags. So: every provider configuration's default tags
    are exactly ``{project = name_prefix}`` (AC36 as ratified 2026-12-20) and
    it ignores none; every resource uses a provider configuration
    this root declares; no resource replaces the tag's value or sets
    ``tags_all``; and the resources R91 names are declared. A resource may add
    tags of its own — R91 does not forbid that — as long as ``project`` is not
    among them with another value."""
    root = read_root(path)
    ev = root_evaluator(root, tag_variables(path))
    problems = []
    declared = set()
    for provider in root.of_kind("provider"):
        key = provider_key(provider)
        declared.add(key)
        defaults = provider.children("default_tags")
        if len(defaults) != 1 or "tags" not in defaults[0].attributes:
            problems.append(f"provider {key} has no default_tags")
        else:
            tags = ev.evaluate(defaults[0].attributes["tags"])
            if tags != {"project": TAG_SENTINEL}:
                problems.append(f"provider {key} does not tag exactly project = name_prefix")
        if provider.children("ignore_tags") or "ignore_tags" in provider.attributes:
            problems.append(f"provider {key} ignores tags")
    if "aws" not in declared:
        problems.append("no default provider configuration")
    for address, block in sorted(root.resources.items()):
        used = "aws"
        if "provider" in block.attributes:
            reference = ev.evaluate(block.attributes["provider"])
            used = reference.path if isinstance(reference, Ref) else repr(reference)
        if used not in declared:
            problems.append(f"{address} uses {used}, which this root does not configure")
        if "tags_all" in block.attributes:
            problems.append(f"{address} sets tags_all")
        if "tags" in block.attributes:
            tags = ev.evaluate(block.attributes["tags"])
            if not isinstance(tags, dict):
                problems.append(f"{address} sets tags this check cannot follow")
            elif tags.get("project", TAG_SENTINEL) != TAG_SENTINEL:
                problems.append(f"{address} replaces the project tag")
    missing = R91_NAMED[path.name] - set(root.resources)
    problems.extend(f"{address}, which R91 names, is not declared" for address in sorted(missing))
    return problems


def tagged_copy(tmp_path: Path, source: Path, old: str, new: str, extra: str = "") -> Path:
    """A copy of a root, under the root's own name, with one change."""
    copy = tmp_path / source.name
    shutil.copytree(source, copy, ignore=shutil.ignore_patterns(".terraform*", "tests"))
    if old:
        texts = {path: path.read_text(encoding="utf-8") for path in sorted(copy.glob("*.tf"))}
        holders = [path for path, text in texts.items() if old in text]
        assert len(holders) == 1, f"{old!r} is in {len(holders)} files"
        holders[0].write_text(texts[holders[0]].replace(old, new, 1), encoding="utf-8")
    if extra:
        (copy / "extra.tf").write_text(extra, encoding="utf-8")
    return copy


US_EAST_1_PROVIDER = (
    'provider "aws" {\n  alias  = "us_east_1"\n  region = "us-east-1"\n\n'
    "  default_tags {\n    tags = {\n      project = var.name_prefix\n    }\n  }\n}\n"
)
DEMO_PROVIDER_TAGS = "  default_tags {\n    tags = {\n      project = var.name_prefix\n    }\n  }\n"

# (root, text to replace, replacement, file to add) -> each loses or changes the tag somewhere
TAG_BREAKS: dict[str, tuple[Path, str, str, str]] = {
    "resource-replaces-the-tag": (
        BOOTSTRAP,
        "",
        "",
        'resource "aws_s3_bucket" "x" {\n  bucket = "x"\n'
        '  tags = {\n    project = "other"\n  }\n}\n',
    ),
    "state-bucket-replaces-the-tag": (
        BOOTSTRAP,
        "  force_destroy = false\n",
        '  force_destroy = false\n  tags = {\n    project = "shared"\n  }\n',
        "",
    ),
    "resource-sets-tags-all": (
        DEMO,
        '  name              = "/aws/lambda/${var.name_prefix}"\n',
        '  name              = "/aws/lambda/${var.name_prefix}"\n  tags_all = {}\n',
        "",
    ),
    "resource-tags-not-a-literal-map": (
        DEMO,
        '  name              = "/aws/lambda/${var.name_prefix}"\n',
        '  name              = "/aws/lambda/${var.name_prefix}"\n'
        "  tags = aws_dynamodb_table.sessions.tags_all\n",
        "",
    ),
    "provider-ignores-the-tag": (
        BOOTSTRAP,
        "",
        "",
        'provider "aws" {\n  alias = "x"\n\n  default_tags {\n    tags = {\n'
        "      project = var.name_prefix\n    }\n  }\n\n"
        '  ignore_tags {\n    keys = ["project"]\n  }\n}\n',
    ),
    "aliased-provider-loses-its-default-tags": (
        BOOTSTRAP,
        US_EAST_1_PROVIDER,
        'provider "aws" {\n  alias  = "us_east_1"\n  region = "us-east-1"\n}\n',
        "",
    ),
    "demo-provider-loses-its-default-tags": (DEMO, DEMO_PROVIDER_TAGS, "", ""),
    "default-tag-is-a-literal": (
        DEMO,
        "      project = var.name_prefix\n",
        '      project = "draftsmith-demo"\n',
        "",
    ),
    "default-tag-under-another-key": (
        DEMO,
        "      project = var.name_prefix\n",
        "      Project = var.name_prefix\n",
        "",
    ),
    "a-second-default-tag": (
        DEMO,
        "      project = var.name_prefix\n",
        '      project = var.name_prefix\n      owner   = "x"\n',
        "",
    ),
    "resource-on-an-untagged-provider": (
        BOOTSTRAP,
        "",
        "",
        'provider "aws" {\n  alias  = "bare"\n  region = "us-east-1"\n}\n\n'
        'resource "aws_s3_bucket" "x" {\n  provider = aws.bare\n  bucket   = "x"\n}\n',
    ),
    "resource-on-an-undeclared-provider": (
        BOOTSTRAP,
        "  provider = aws.us_east_1\n\n  domain_name ",
        "  provider = aws.elsewhere\n\n  domain_name ",
        "",
    ),
}


class TestTagsReachEveryResourceR91:
    @pytest.mark.parametrize("path", [DEMO, BOOTSTRAP], ids=["demo", "bootstrap"])
    def test_r91_the_default_tag_reaches_every_resource_of_the_root(self, path: Path) -> None:
        assert tag_problems(path) == []

    @pytest.mark.parametrize("case", list(TAG_BREAKS))
    def test_r91_the_same_check_sees_a_resource_or_provider_that_loses_the_tag(
        self, tmp_path: Path, case: str
    ) -> None:
        source, old, new, extra = TAG_BREAKS[case]
        assert tag_problems(tagged_copy(tmp_path, source, old, new, extra)) != [], case

    def test_r91_control_an_unchanged_copy_and_a_resource_with_other_tags_pass(
        self, tmp_path: Path
    ) -> None:
        """The copies above fail for their change, not for being copies. A
        resource that adds a tag of its own or repeats the project tag with
        the same value still carries the cost tag; R91 does not forbid it.
        (A second *default* tag is a break since AC36 was ratified on
        2026-12-20 as "exactly {project = …}".)"""
        assert tag_problems(tagged_copy(tmp_path / "plain", BOOTSTRAP, "", "")) == []
        extra = (
            'resource "aws_s3_bucket" "x" {\n  bucket = "x"\n  tags = {\n'
            '    Name    = "x"\n    project = var.name_prefix\n  }\n}\n'
        )
        assert tag_problems(tagged_copy(tmp_path / "extra", BOOTSTRAP, "", "", extra)) == []

    @pytest.mark.parametrize("name", ["demo", "bootstrap"])
    def test_r91_the_resources_r91_names_are_the_taggable_ones_this_check_covers(
        self, name: str
    ) -> None:
        """R91 lists nine; a root that stopped declaring one would otherwise
        leave the list checking nothing."""
        root = read_root(DEMO if name == "demo" else BOOTSTRAP)
        assert R91_NAMED[name] <= set(root.resources)
        assert sum(len(v) for v in R91_NAMED.values()) == 9


# --- R81: ignored files and provider locks --------------------------------------------------------


class TestIgnoredFilesR81:
    @pytest.mark.parametrize(
        "path",
        [
            "infra/bootstrap/terraform.tfstate",
            "infra/bootstrap/terraform.tfstate.backup",
            "infra/bootstrap/owner.tfvars",
            "infra/demo/.terraform/providers/x",
            "infra/bootstrap/.terraform/terraform.tfstate",
        ],
    )
    def test_r81_state_variables_and_caches_are_ignored(self, path: str) -> None:
        result = subprocess.run(
            ["git", "check-ignore", "--no-index", "-q", path], cwd=REPO_ROOT, check=False
        )
        assert result.returncode == 0, path

    @pytest.mark.parametrize(
        "path",
        [
            "infra/demo/.terraform.lock.hcl",
            "infra/bootstrap/.terraform.lock.hcl",
            "infra/demo/main.tf",
        ],
    )
    def test_r81_the_lock_files_and_sources_are_not_ignored(self, path: str) -> None:
        result = subprocess.run(
            ["git", "check-ignore", "--no-index", "-q", path], cwd=REPO_ROOT, check=False
        )
        assert result.returncode == 1, path

    def test_r81_no_state_or_variables_file_is_committed(self) -> None:
        bad = [
            n for n in committed_files() if re.search(r"\.tfstate|\.tfvars|(^|/)\.terraform/", n)
        ]
        assert bad == []


LOCK_HEADER = (
    '# This file is maintained automatically by "terraform init".\n'
    "# Manual edits may be lost in future updates.\n"
)
H1 = re.compile(r"^h1:[A-Za-z0-9+/]{43}=$")
ZH = re.compile(r"^zh:[0-9a-f]{64}$")


def lock_problems(path: Path) -> list[str]:
    """R81's provider lock: generated, one provider, matching the root's
    constraint, hashed for more than one platform."""
    problems = []
    text = path.read_text(encoding="utf-8")
    if not text.startswith(LOCK_HEADER):
        problems.append("not the header terraform writes")
    blocks = read_file(path)
    if [(b.kind, b.labels) for b in blocks] != [
        ("provider", ("registry.terraform.io/hashicorp/aws",))
    ]:
        return [*problems, f"blocks {[(b.kind, b.labels) for b in blocks]}"]
    (provider,) = blocks
    values = {name: evaluate(tree) for name, tree in provider.attributes.items()}
    if set(values) != {"version", "constraints", "hashes"}:
        problems.append(f"attributes {sorted(values)}")
        return problems
    if not re.fullmatch(r"6\.\d+\.\d+", values["version"]):
        problems.append(f"version {values['version']} is not within ~> 6.0")
    if values["constraints"] != "~> 6.0":
        problems.append(f"constraints {values['constraints']!r}")
    hashes = values["hashes"]
    if hashes != sorted(set(hashes)):
        problems.append("hashes are not terraform's sorted, distinct list")
    h1 = [h for h in hashes if H1.match(h)]
    zh = [h for h in hashes if ZH.match(h)]
    if len(h1) + len(zh) != len(hashes):
        problems.append("a hash of neither h1: nor zh: form")
    if len(h1) < 2:
        problems.append(f"{len(h1)} h1: hashes: fewer than the two locked platforms")
    if len(zh) < 2:
        problems.append("fewer than two zh: hashes")
    return problems


class TestProviderLocksR81:
    @pytest.mark.parametrize("root_path", [DEMO, BOOTSTRAP], ids=["demo", "bootstrap"])
    def test_r81_each_root_commits_a_well_formed_lock(self, root_path: Path) -> None:
        lock = root_path / ".terraform.lock.hcl"
        assert ".terraform.lock.hcl" in {
            Path(n).name for n in committed_files() if n.startswith("infra/")
        }
        assert f"{lock.relative_to(REPO_ROOT)}" in committed_files()
        assert lock_problems(lock) == []

    def test_r81_both_roots_lock_the_same_provider_build(self) -> None:
        assert (DEMO / ".terraform.lock.hcl").read_bytes() == (
            BOOTSTRAP / ".terraform.lock.hcl"
        ).read_bytes()

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ('constraints = "~> 6.0"', 'constraints = "~> 5.0"'),
            ('version     = "6.75.0"', 'version     = "5.99.0"'),
            ("# This file is maintained", "# Written by hand"),
        ],
    )
    def test_r81_the_lock_check_rejects_a_damaged_lock(
        self, tmp_path: Path, old: str, new: str
    ) -> None:
        copy = tmp_path / "demo"
        shutil.copytree(DEMO, copy, ignore=shutil.ignore_patterns("tests", ".terraform"))
        lock = copy / ".terraform.lock.hcl"
        text = lock.read_text(encoding="utf-8")
        assert old in text
        lock.chmod(0o644)
        lock.write_text(text.replace(old, new), encoding="utf-8")
        assert lock_problems(lock) != []

    def test_r81_the_lock_check_rejects_a_single_platform_lock(self, tmp_path: Path) -> None:
        copy = tmp_path / "demo"
        shutil.copytree(DEMO, copy, ignore=shutil.ignore_patterns("tests", ".terraform"))
        lock = copy / ".terraform.lock.hcl"
        lines = lock.read_text(encoding="utf-8").splitlines(keepends=True)
        first_h1 = next(i for i, line in enumerate(lines) if '"h1:' in line)
        del lines[first_h1]
        lock.chmod(0o644)
        lock.write_text("".join(lines), encoding="utf-8")
        assert lock_problems(lock) != []
