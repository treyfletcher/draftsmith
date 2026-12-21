"""R74-R80 (AC28, offline half): the demo Terraform root read as data.

Terraform cannot run here; the ``infra`` job runs ``fmt``, ``validate`` and the
``terraform test`` files under ``infra/demo/tests/`` with a mocked provider.
This file is R80 (c) and (d): the root parsed and its expressions evaluated
(``tests/hcl_eval.py``), so an inventory, a literal, a validation or the kill
switch is checked by what it evaluates to, and every scan is shown to fire on
a sample that breaks it.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from draftsmith.web import dynamo, hosted

from .hcl_eval import Block, Ref, read_root, root_evaluator, validation_passes

REPO_ROOT = Path(__file__).resolve().parent.parent
DEMO = REPO_ROOT / "infra" / "demo"
BOOTSTRAP = REPO_ROOT / "infra" / "bootstrap"

INVENTORY = {
    "aws_dynamodb_table.sessions",
    "aws_cloudwatch_log_group.function",
    "aws_lambda_function.demo",
    "aws_lambda_function_url.demo",
    "aws_lambda_permission.cloudfront_invoke_url",
    "aws_lambda_permission.cloudfront_invoke_function",
    "aws_cloudfront_distribution.demo",
}
MANAGED_POLICY_DATA = {
    "aws_cloudfront_cache_policy.caching_disabled": "Managed-CachingDisabled",
    "aws_cloudfront_cache_policy.caching_optimized": "Managed-CachingOptimized",
    "aws_cloudfront_origin_request_policy.all_viewer_except_host_header": (
        "Managed-AllViewerExceptHostHeader"
    ),
    "aws_cloudfront_response_headers_policy.security_headers": "Managed-SecurityHeadersPolicy",
}
REQUIRED = {
    "package_path": "dist/draftsmith-lambda.zip",
    "execution_role_arn": "arn:aws:iam::123456789012:role/draftsmith-demo-exec",
    "origin_access_control_id": "E2OACEXAMPLE01",
}
CERTIFICATE = "arn:aws:acm:us-east-1:123456789012:certificate/0bd1f2c3-1111-2222-3333-444455556666"


@pytest.fixture(scope="module")
def root() -> Any:
    return read_root(DEMO)


def evaluator(root: Any, **variables: Any) -> Any:
    return root_evaluator(root, {**REQUIRED, **variables})


def attr(root: Any, block: Block, name: str, **variables: Any) -> Any:
    return evaluator(root, **variables).evaluate(block.attributes[name])


def inventory_problems(root: Any) -> list[str]:
    """R74's closed inventory, as one judgement a sample can be put to."""
    problems = []
    resources = set(root.resources)
    if resources != INVENTORY:
        problems.append(f"resources {sorted(resources ^ INVENTORY)} differ from R74's seven")
    data = {
        address
        for address in root.data
        if address.split(".")[0]
        not in {
            "aws_cloudfront_cache_policy",
            "aws_cloudfront_origin_request_policy",
            "aws_cloudfront_response_headers_policy",
        }
    }
    if data:
        problems.append(f"data sources other than managed-policy lookups: {sorted(data)}")
    allowed = {"terraform", "provider", "variable", "output", "locals", "resource", "data"}
    for kind in root.kinds() - allowed:
        problems.append(f"a {kind} block")
    return problems


# --- R74: layout and inventory ---------------------------------------------------------


class TestLayoutR74:
    def test_r74_the_inventory_is_exactly_the_seven_resources(self, root: Any) -> None:
        assert set(root.resources) == INVENTORY
        assert inventory_problems(root) == []

    def test_r74_data_sources_only_look_up_managed_policies_by_name(self, root: Any) -> None:
        assert set(root.data) == set(MANAGED_POLICY_DATA)
        for address, name in MANAGED_POLICY_DATA.items():
            block = root.data[address]
            assert set(block.attributes) == {"name"}
            assert attr(root, block, "name") == name

    @pytest.mark.parametrize(
        "extra",
        [
            'resource "aws_iam_role" "sneaky" {\n  name = "x"\n}\n',
            'resource "aws_cloudfront_origin_access_control" "own" {\n  name = "x"\n}\n',
            'resource "aws_route53_record" "r" {\n  name = "x"\n}\n',
            'resource "aws_acm_certificate" "c" {\n  domain_name = "x"\n}\n',
            'resource "aws_s3_bucket" "b" {\n  bucket = "x"\n}\n',
            'data "aws_iam_policy_document" "d" {\n}\n',
            'module "m" {\n  source = "./m"\n}\n',
            'import {\n  to = aws_s3_bucket.b\n  id = "x"\n}\n',
        ],
    )
    def test_ac28_an_added_block_of_any_type_fails_the_inventory(
        self, tmp_path: Path, extra: str
    ) -> None:
        copy = tmp_path / "demo"
        shutil.copytree(DEMO, copy, ignore=shutil.ignore_patterns("tests", ".terraform*"))
        (copy / "extra.tf").write_text(extra, encoding="utf-8")
        assert inventory_problems(read_root(copy)) != []

    def test_r74_versions_backend_and_default_tags(self, root: Any) -> None:
        (terraform,) = root.of_kind("terraform")
        assert attr(root, terraform, "required_version") == ">= 1.11, < 2.0.0"
        aws = attr(root, terraform.child("required_providers"), "aws")
        assert aws == {"source": "hashicorp/aws", "version": "~> 6.0"}
        backend = terraform.child("backend")
        assert backend.labels == ("s3",) and backend.attributes == {} and backend.blocks == []
        (provider,) = root.of_kind("provider")
        assert provider.labels == ("aws",)
        tags = attr(root, provider.child("default_tags"), "tags", name_prefix="other-demo")
        assert tags == {"project": "other-demo"}

    def test_r74_variables_and_defaults(self, root: Any) -> None:
        expected = {
            "aws_region": "us-east-1",
            "name_prefix": "draftsmith-demo",
            "package_path": None,
            "execution_role_arn": None,
            "origin_access_control_id": None,
            "reserved_concurrency": 5,
            "max_read_request_units": 50,
            "max_write_request_units": 25,
            "log_retention_days": 14,
            "custom_domain": "",
            "acm_certificate_arn": "",
            "demo_enabled": True,
        }
        assert set(root.variables) == set(expected)
        for name, default in expected.items():
            block = root.variables[name]
            if default is None:
                assert "default" not in block.attributes, name
            else:
                assert attr(root, block, "default") == default, name

    def test_r74_outputs(self, root: Any) -> None:
        assert set(root.outputs) == {
            "demo_url",
            "distribution_id",
            "distribution_arn",
            "distribution_domain_name",
            "function_name",
            "function_url",
            "table_name",
            "log_group_name",
        }

    def test_r74_both_roots_default_name_prefix_to_the_same_value(self, root: Any) -> None:
        bootstrap = read_root(BOOTSTRAP)
        mine = attr(root, root.variables["name_prefix"], "default")
        theirs = root_evaluator(bootstrap, {}).evaluate(
            bootstrap.variables["name_prefix"].attributes["default"]
        )
        assert mine == theirs == "draftsmith-demo"
        assert (
            root.variables["name_prefix"].child("validation").attributes["condition"]
            == (bootstrap.variables["name_prefix"].child("validation").attributes["condition"])
        )


# --- R79: validations, evaluated --------------------------------------------------------

VALIDATIONS = [
    ("reserved_concurrency", 1, {}, True),
    ("reserved_concurrency", 10, {}, True),
    ("reserved_concurrency", 0, {}, False),
    ("reserved_concurrency", 11, {}, False),
    ("reserved_concurrency", 2.5, {}, False),
    ("max_read_request_units", 100, {}, True),
    ("max_read_request_units", 101, {}, False),
    ("max_read_request_units", 0, {}, False),
    ("max_write_request_units", 101, {}, False),
    ("max_write_request_units", 1, {}, True),
    ("log_retention_days", 14, {}, True),
    ("log_retention_days", 2, {}, False),
    ("log_retention_days", 0, {}, False),
    *(("log_retention_days", days, {}, True) for days in (1, 3, 5, 7, 30)),
    *(("log_retention_days", days, {}, False) for days in (60, 90, 365, 3653, -1, 14.5)),
    ("name_prefix", "draftsmith-demo", {}, True),
    ("name_prefix", "Draftsmith", {}, False),
    ("name_prefix", "ab", {}, False),
    ("name_prefix", "a" + "b" * 31, {}, False),
    ("execution_role_arn", REQUIRED["execution_role_arn"], {}, True),
    ("execution_role_arn", "arn:aws:iam::123456789012:user/x", {}, False),
    ("origin_access_control_id", "E2OACEXAMPLE01", {}, True),
    ("origin_access_control_id", "e2oac", {}, False),
    ("custom_domain", "", {"acm_certificate_arn": ""}, True),
    ("custom_domain", "draftsmith.example.com", {"acm_certificate_arn": CERTIFICATE}, True),
    ("custom_domain", "draftsmith.example.com", {"acm_certificate_arn": ""}, False),
    ("custom_domain", "", {"acm_certificate_arn": CERTIFICATE}, False),
    ("acm_certificate_arn", CERTIFICATE, {}, True),
    ("acm_certificate_arn", "", {}, True),
    ("acm_certificate_arn", CERTIFICATE.replace("us-east-1", "eu-west-1"), {}, False),
    ("acm_certificate_arn", "arn:aws:iam::123456789012:role/x", {}, False),
]


class TestValidationsR79:
    @pytest.mark.parametrize(
        ("name", "value", "others", "ok"),
        VALIDATIONS,
        ids=[f"{n}={v!r}"[:60] for n, v, _, _ in VALIDATIONS],
    )
    def test_r79_each_validation_accepts_and_rejects_as_r74_says(
        self, root: Any, name: str, value: Any, others: dict[str, Any], ok: bool
    ) -> None:
        assert validation_passes(root, name, value, **others) is ok

    @pytest.mark.parametrize(
        "name", ["reserved_concurrency", "max_read_request_units", "max_write_request_units"]
    )
    def test_r79_every_ceiling_is_non_nullable_with_a_default(self, root: Any, name: str) -> None:
        block = root.variables[name]
        assert attr(root, block, "nullable") is False
        assert "default" in block.attributes


# --- R75: the table ----------------------------------------------------------------------


class TestTableR75:
    def test_r75_name_key_billing_maxima_ttl_and_no_backups(self, root: Any) -> None:
        table = root.resource("aws_dynamodb_table.sessions")
        ev = evaluator(
            root, name_prefix="p-demo", max_read_request_units=7, max_write_request_units=3
        )
        assert ev.evaluate(table.attributes["name"]) == "p-demo-sessions"
        assert ev.evaluate(table.attributes["hash_key"]) == dynamo.PARTITION_KEY == "session_id"
        assert "range_key" not in table.attributes
        assert [ev.evaluate(a.attributes["name"]) for a in table.children("attribute")] == [
            dynamo.PARTITION_KEY
        ]
        assert ev.evaluate(table.child("attribute").attributes["type"]) == "S"
        assert ev.evaluate(table.attributes["billing_mode"]) == "PAY_PER_REQUEST"
        throughput = table.child("on_demand_throughput")
        assert ev.evaluate(throughput.attributes["max_read_request_units"]) == 7
        assert ev.evaluate(throughput.attributes["max_write_request_units"]) == 3
        ttl = table.child("ttl")
        assert ev.evaluate(ttl.attributes["attribute_name"]) == dynamo.TTL_ATTRIBUTE == "expires_at"
        assert ev.evaluate(ttl.attributes["enabled"]) is True
        assert ev.evaluate(table.child("point_in_time_recovery").attributes["enabled"]) is False
        assert ev.evaluate(table.attributes["deletion_protection_enabled"]) is False
        for absent in ("global_secondary_index", "local_secondary_index", "replica"):
            assert table.children(absent) == [], absent
        for absent in ("stream_enabled", "stream_view_type", "range_key"):
            assert absent not in table.attributes, absent


# --- R76: the function ------------------------------------------------------------------


class TestFunctionR76:
    @pytest.fixture()
    def function(self, root: Any) -> Block:
        return root.resource("aws_lambda_function.demo")

    def test_r76_name_runtime_architecture_handler_role(self, root: Any, function: Block) -> None:
        ev = evaluator(root, name_prefix="p-demo")
        assert ev.evaluate(function.attributes["function_name"]) == "p-demo"
        assert ev.evaluate(function.attributes["runtime"]) == "python3.12"
        assert ev.evaluate(function.attributes["architectures"]) == ["x86_64"]
        assert ev.evaluate(function.attributes["handler"]) == "lambda_handler.handler"
        assert ev.evaluate(function.attributes["role"]) == REQUIRED["execution_role_arn"]
        assert ev.evaluate(function.attributes["filename"]) == REQUIRED["package_path"]

    def test_r76_memory_and_timeout_are_literals(self, function: Block) -> None:
        for name, number in (("memory_size", 512), ("timeout", 10)):
            tree = function.attributes[name]
            assert tree.data == "expr_term", name
            (literal,) = [c for c in tree.children if hasattr(c, "data")]
            assert literal.data == "int_lit" and int(literal.children[0]) == number, name

    @pytest.mark.parametrize(
        ("enabled", "reserved", "expected"),
        [(True, 5, 5), (True, 1, 1), (False, 5, 0), (False, 10, 0)],
    )
    def test_r79_concurrency_follows_the_kill_switch_and_is_never_unset(
        self, root: Any, function: Block, enabled: bool, reserved: int, expected: int
    ) -> None:
        value = attr(
            root,
            function,
            "reserved_concurrent_executions",
            demo_enabled=enabled,
            reserved_concurrency=reserved,
        )
        assert value == expected and value is not None

    def test_r76_the_environment_has_exactly_one_key(self, root: Any, function: Block) -> None:
        variables = attr(root, function.child("environment"), "variables")
        assert list(variables) == [hosted.TABLE_ENV] == ["DRAFTSMITH_SESSIONS_TABLE"]
        assert variables[hosted.TABLE_ENV] == Ref("aws_dynamodb_table.sessions.name")

    def test_r76_json_logs_at_warn_into_the_managed_group(self, root: Any, function: Block) -> None:
        logging = function.child("logging_config")
        ev = evaluator(root)
        assert ev.evaluate(logging.attributes["log_format"]) == "JSON"
        assert ev.evaluate(logging.attributes["application_log_level"]) == "WARN"
        assert ev.evaluate(logging.attributes["system_log_level"]) == "WARN"
        assert ev.evaluate(logging.attributes["log_group"]) == Ref(
            "aws_cloudwatch_log_group.function.name"
        )
        group = root.resource("aws_cloudwatch_log_group.function")
        ev = evaluator(root, name_prefix="p-demo", log_retention_days=7)
        assert ev.evaluate(group.attributes["name"]) == "/aws/lambda/p-demo"
        assert ev.evaluate(group.attributes["retention_in_days"]) == 7

    def test_r76_no_layer_vpc_tracing_or_dead_letter(self, function: Block) -> None:
        assert "layers" not in function.attributes
        for absent in ("vpc_config", "tracing_config", "dead_letter_config", "file_system_config"):
            assert function.children(absent) == [], absent


# --- R77: CloudFront is the only way in ---------------------------------------------------


def forbidden_string_problems(text: str) -> list[str]:
    """R77: neither ``NONE`` as an authorization type nor ``"*"`` as a
    principal, anywhere in the root's text — comments included."""
    problems = []
    if re.search(r'"NONE"', text):
        problems.append('"NONE"')
    if re.search(r'"\*"', text):
        problems.append('"*"')
    return problems


def demo_text() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted(DEMO.glob("*.tf")))


class TestOnlyThroughCloudFrontR77:
    def test_r77_the_function_url_needs_iam_and_is_buffered_with_no_cors(self, root: Any) -> None:
        url = root.resource("aws_lambda_function_url.demo")
        ev = evaluator(root)
        assert ev.evaluate(url.attributes["authorization_type"]) == "AWS_IAM"
        assert ev.evaluate(url.attributes["invoke_mode"]) == "BUFFERED"
        assert url.children("cors") == []

    @pytest.mark.parametrize(
        ("address", "action"),
        [
            ("aws_lambda_permission.cloudfront_invoke_url", "lambda:InvokeFunctionUrl"),
            ("aws_lambda_permission.cloudfront_invoke_function", "lambda:InvokeFunction"),
        ],
    )
    def test_r77_each_permission_is_for_cloudfront_and_this_distribution(
        self, root: Any, address: str, action: str
    ) -> None:
        permission = root.resource(address)
        ev = evaluator(root)
        assert ev.evaluate(permission.attributes["action"]) == action
        assert ev.evaluate(permission.attributes["principal"]) == "cloudfront.amazonaws.com"
        assert ev.evaluate(permission.attributes["source_arn"]) == Ref(
            "aws_cloudfront_distribution.demo.arn"
        )
        assert ev.evaluate(permission.attributes["function_name"]) == Ref(
            "aws_lambda_function.demo.function_name"
        )
        for absent in ("source_account", "principal_org_id", "event_source_token"):
            assert absent not in permission.attributes
        if action == "lambda:InvokeFunctionUrl":
            assert ev.evaluate(permission.attributes["function_url_auth_type"]) == "AWS_IAM"

    def test_r77_the_resource_policy_is_exactly_the_two_permissions(self, root: Any) -> None:
        permissions = [a for a in root.resources if a.startswith("aws_lambda_permission.")]
        assert sorted(permissions) == [
            "aws_lambda_permission.cloudfront_invoke_function",
            "aws_lambda_permission.cloudfront_invoke_url",
        ]
        for address in permissions:
            assert "count" not in root.resources[address].attributes
            assert "for_each" not in root.resources[address].attributes

    def test_ac28_neither_forbidden_string_appears_in_the_root(self) -> None:
        assert forbidden_string_problems(demo_text()) == []

    @pytest.mark.parametrize(
        "sample",
        [
            'authorization_type = "NONE"',
            'function_url_auth_type = "NONE"',
            'principal = "*"',
            'Principal = "*"',
            '# a comment with "*" in it',
        ],
    )
    def test_ac28_the_same_scan_rejects_a_sample_that_has_one(self, sample: str) -> None:
        assert forbidden_string_problems(demo_text() + "\n" + sample + "\n") != []

    def test_r77_the_origin_uses_the_bootstraps_access_control_and_none_is_declared_here(
        self, root: Any
    ) -> None:
        origin = root.resource("aws_cloudfront_distribution.demo").child("origin")
        assert (
            attr(root, origin, "origin_access_control_id") == REQUIRED["origin_access_control_id"]
        )
        assert not any(a.startswith("aws_cloudfront_origin_access_control") for a in root.resources)


# --- R78: the distribution ------------------------------------------------------------------

#: R78's managed policies for each behaviour, as the data source each must name.
BEHAVIOUR_POLICIES = {
    "default_cache_behavior": {
        "cache_policy_id": "Managed-CachingDisabled",
        "origin_request_policy_id": "Managed-AllViewerExceptHostHeader",
        "response_headers_policy_id": "Managed-SecurityHeadersPolicy",
    },
    "ordered_cache_behavior": {
        "cache_policy_id": "Managed-CachingOptimized",
        "origin_request_policy_id": "Managed-AllViewerExceptHostHeader",
        "response_headers_policy_id": "Managed-SecurityHeadersPolicy",
    },
}


def behaviour_policy_problems(root: Any) -> list[str]:
    """R80 (c) as amended (S44): which managed policy each behaviour uses,
    read from the configuration — the wiring the mocked runs cannot see.
    Each policy must be a reference to one of this root's lookups, and that
    lookup must ask for the managed policy R78 names."""
    problems = []
    distribution = root.resource("aws_cloudfront_distribution.demo")
    ev = evaluator(root)
    for kind, wanted in BEHAVIOUR_POLICIES.items():
        behaviours = distribution.children(kind)
        if len(behaviours) != 1:
            problems.append(f"{len(behaviours)} {kind} blocks")
            continue
        for attribute, policy in wanted.items():
            tree = behaviours[0].attributes.get(attribute)
            reference = None if tree is None else ev.evaluate(tree)
            if not (isinstance(reference, Ref) and reference.path.startswith("data.")):
                problems.append(f"{kind}.{attribute} is not a managed-policy lookup")
                continue
            address = reference.path.removeprefix("data.").removesuffix(".id")
            lookup = root.data.get(address)
            name = None if lookup is None else ev.evaluate(lookup.attributes["name"])
            if not reference.path.endswith(".id") or name != policy:
                problems.append(f"{kind}.{attribute} uses {name or reference.path}, not {policy}")
    return problems


POLICY_BREAKS = {
    "default-behaviour-caches": (
        "    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_disabled.id\n",
        "    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_optimized.id\n",
    ),
    "static-behaviour-never-caches": (
        "    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_optimized.id\n",
        "    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_disabled.id\n",
    ),
    "caching-disabled-lookup-renamed": (
        '  name = "Managed-CachingDisabled"\n',
        '  name = "Managed-CachingOptimized"\n',
    ),
    "origin-request-lookup-renamed": (
        '  name = "Managed-AllViewerExceptHostHeader"\n',
        '  name = "Managed-AllViewer"\n',
    ),
    "a-literal-policy-id": (
        "    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_disabled.id\n",
        '    cache_policy_id            = "658327ea-f89d-4fab-a63d-7e88639e58f6"\n',
    ),
    "the-lookups-arn-not-its-id": (
        "    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_disabled.id\n",
        "    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_disabled.arn\n",
    ),
}


class TestBehaviourPoliciesR80c:
    def test_ac28_each_behaviour_uses_the_managed_policies_r78_names(self, root: Any) -> None:
        assert behaviour_policy_problems(root) == []

    @pytest.mark.parametrize("case", list(POLICY_BREAKS))
    def test_ac28_the_same_reading_fails_when_a_behaviour_is_rewired(
        self, tmp_path: Path, case: str
    ) -> None:
        """AC28 (amended 2026-12-20): "shown to fail when the default
        behaviour is pointed at the caching policy" — the first sample."""
        old, new = POLICY_BREAKS[case]
        copy = tmp_path / "demo"
        shutil.copytree(DEMO, copy, ignore=shutil.ignore_patterns("tests", ".terraform*"))
        main = copy / "main.tf"
        text = main.read_text(encoding="utf-8")
        assert text.count(old) == 1, old
        main.write_text(text.replace(old, new), encoding="utf-8")
        assert behaviour_policy_problems(read_root(copy)) != []


SEVEN_METHODS = ["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"]


class TestDistributionR78:
    @pytest.fixture()
    def distribution(self, root: Any) -> Block:
        return root.resource("aws_cloudfront_distribution.demo")

    def policy_name(self, root: Any, reference: Any) -> str:
        assert isinstance(reference, Ref) and reference.path.startswith("data.")
        address = reference.path.removeprefix("data.").removesuffix(".id")
        return MANAGED_POLICY_DATA[address]

    def test_r78_one_origin_https_only_tls12(self, root: Any, distribution: Block) -> None:
        (origin,) = distribution.children("origin")
        custom = origin.child("custom_origin_config")
        ev = evaluator(root)
        assert ev.evaluate(custom.attributes["origin_protocol_policy"]) == "https-only"
        assert ev.evaluate(custom.attributes["origin_ssl_protocols"]) == ["TLSv1.2"]
        host = root_evaluator(
            root,
            REQUIRED,
            aws_lambda_function_url={
                "demo": {"function_url": "https://abc.lambda-url.us-east-1.on.aws/"}
            },
        ).evaluate(origin.attributes["domain_name"])
        assert host == "abc.lambda-url.us-east-1.on.aws"

    def test_r78_the_default_behaviour_never_caches(self, root: Any, distribution: Block) -> None:
        behaviour = distribution.child("default_cache_behavior")
        ev = evaluator(root)
        assert self.policy_name(root, ev.evaluate(behaviour.attributes["cache_policy_id"])) == (
            "Managed-CachingDisabled"
        )
        assert self.policy_name(
            root, ev.evaluate(behaviour.attributes["origin_request_policy_id"])
        ) == ("Managed-AllViewerExceptHostHeader")
        assert self.policy_name(
            root, ev.evaluate(behaviour.attributes["response_headers_policy_id"])
        ) == ("Managed-SecurityHeadersPolicy")
        assert sorted(ev.evaluate(behaviour.attributes["allowed_methods"])) == SEVEN_METHODS
        assert ev.evaluate(behaviour.attributes["viewer_protocol_policy"]) == "redirect-to-https"
        assert ev.evaluate(behaviour.attributes["compress"]) is True
        for legacy in ("forwarded_values", "lambda_function_association", "function_association"):
            assert behaviour.children(legacy) == [], legacy
        for legacy in ("min_ttl", "default_ttl", "max_ttl"):
            assert legacy not in behaviour.attributes

    def test_r78_exactly_one_ordered_behaviour_for_static_files(
        self, root: Any, distribution: Block
    ) -> None:
        (ordered,) = distribution.children("ordered_cache_behavior")
        ev = evaluator(root)
        assert ev.evaluate(ordered.attributes["path_pattern"]) == "/static/*"
        assert sorted(ev.evaluate(ordered.attributes["allowed_methods"])) == ["GET", "HEAD"]
        assert self.policy_name(root, ev.evaluate(ordered.attributes["cache_policy_id"])) == (
            "Managed-CachingOptimized"
        )
        assert ev.evaluate(ordered.attributes["origin_request_policy_id"]) == ev.evaluate(
            distribution.child("default_cache_behavior").attributes["origin_request_policy_id"]
        )
        assert ev.evaluate(ordered.attributes["response_headers_policy_id"]) == ev.evaluate(
            distribution.child("default_cache_behavior").attributes["response_headers_policy_id"]
        )
        assert ev.evaluate(ordered.attributes["viewer_protocol_policy"]) == "redirect-to-https"
        for legacy in ("forwarded_values", "lambda_function_association", "function_association"):
            assert ordered.children(legacy) == []

    def test_r78_price_class_ipv6_enabled_and_no_logging(
        self, root: Any, distribution: Block
    ) -> None:
        ev = evaluator(root, demo_enabled=False)
        assert ev.evaluate(distribution.attributes["price_class"]) == "PriceClass_100"
        assert ev.evaluate(distribution.attributes["is_ipv6_enabled"]) is True
        assert ev.evaluate(distribution.attributes["enabled"]) is False
        assert evaluator(root).evaluate(distribution.attributes["enabled"]) is True
        assert distribution.children("logging_config") == []
        assert "web_acl_id" not in distribution.attributes

    def test_r78_default_certificate_and_no_alias_without_a_domain(
        self, root: Any, distribution: Block
    ) -> None:
        ev = evaluator(root)
        certificate = distribution.child("viewer_certificate")
        values = {name: ev.evaluate(tree) for name, tree in certificate.attributes.items()}
        assert values["cloudfront_default_certificate"] is True
        assert values.get("acm_certificate_arn") is None
        assert ev.evaluate(distribution.attributes["aliases"]) == []

    def test_r78_with_a_domain_that_alias_that_certificate_sni_and_tls12_2021(
        self, root: Any, distribution: Block
    ) -> None:
        ev = evaluator(
            root, custom_domain="draftsmith.example.com", acm_certificate_arn=CERTIFICATE
        )
        certificate = distribution.child("viewer_certificate")
        values = {name: ev.evaluate(tree) for name, tree in certificate.attributes.items()}
        assert values == {
            "cloudfront_default_certificate": False,
            "acm_certificate_arn": CERTIFICATE,
            "ssl_support_method": "sni-only",
            "minimum_protocol_version": "TLSv1.2_2021",
        }
        assert ev.evaluate(distribution.attributes["aliases"]) == ["draftsmith.example.com"]

    def test_r78_the_web_acl_association_is_ignored(self, root: Any, distribution: Block) -> None:
        lifecycle = distribution.child("lifecycle")
        ignored = lifecycle.attributes["ignore_changes"]
        names = [str(t.children[0]) for t in ignored.iter_subtrees() if t.data == "identifier"]
        assert names == ["web_acl_id"]

    def test_r78_only_managed_policies_are_used(self, root: Any) -> None:
        custom = [
            a
            for a in root.resources
            if a.split(".")[0]
            in {
                "aws_cloudfront_cache_policy",
                "aws_cloudfront_origin_request_policy",
                "aws_cloudfront_response_headers_policy",
                "aws_cloudfront_function",
            }
        ]
        assert custom == []


OUTPUT_REFERENCES = {
    "distribution_id": "aws_cloudfront_distribution.demo.id",
    "distribution_arn": "aws_cloudfront_distribution.demo.arn",
    "distribution_domain_name": "aws_cloudfront_distribution.demo.domain_name",
    "function_name": "aws_lambda_function.demo.function_name",
    "function_url": "aws_lambda_function_url.demo.function_url",
    "table_name": "aws_dynamodb_table.sessions.name",
    "log_group_name": "aws_cloudwatch_log_group.function.name",
}


class TestOutputs:
    @pytest.mark.parametrize("name", sorted(OUTPUT_REFERENCES))
    def test_r74_each_output_is_the_value_its_name_says(self, root: Any, name: str) -> None:
        """The outputs are the interface increment 8 deploys and checks
        through (the bootstrap is pinned to ``distribution_id``, R92)."""
        value = evaluator(root).evaluate(root.outputs[name].attributes["value"])
        assert value == Ref(OUTPUT_REFERENCES[name])

    def test_r74_every_output_is_accounted_for(self, root: Any) -> None:
        assert set(root.outputs) == set(OUTPUT_REFERENCES) | {"demo_url"}

    def test_r74_demo_url_follows_the_custom_domain(self, root: Any) -> None:
        output = root.outputs["demo_url"]
        with_domain = evaluator(
            root, custom_domain="d.example.com", acm_certificate_arn=CERTIFICATE
        )
        assert with_domain.evaluate(output.attributes["value"]) == "https://d.example.com/"
        without = root_evaluator(
            root,
            REQUIRED,
            aws_cloudfront_distribution={"demo": {"domain_name": "d1.cloudfront.net"}},
        )
        assert without.evaluate(output.attributes["value"]) == "https://d1.cloudfront.net/"
