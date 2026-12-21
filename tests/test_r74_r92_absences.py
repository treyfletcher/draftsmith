"""R74-R79, R81, R83-R84, R90 (AC28, AC29, AC34): what the two roots must not contain.

Much of what the spec pins about the Terraform roots is an absence: no range
key, index or stream on the table; no layer, VPC, tracing or dead-letter
configuration on the function; no CORS on the Function URL; no logging, no
function association and no custom cache settings on the distribution; no
managed policy on either role; no alternative name on the certificate; no
fallback when the zone lookup finds nothing. An assertion that something is
absent passes just as well when the check looks in the wrong place, so every
rule here is one row of a table that is used twice: the judgement runs on the
real root and must find nothing, and then on a copy of the root with exactly
that thing added, where it must name it.

Three absences are about the reading itself rather than about a requirement.
The offline checks read ``*.tf`` files and static nested blocks, so anything
Terraform would load and they would not — a ``*.tf.json`` file, an override
file, a ``dynamic`` block that generates a nested block — is refused outright
instead of going unseen (R80 (c): "an added resource of any type fails").
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from .hcl_eval import Block, read_root

REPO_ROOT = Path(__file__).resolve().parent.parent
DEMO = REPO_ROOT / "infra" / "demo"
BOOTSTRAP = REPO_ROOT / "infra" / "bootstrap"
ROOTS = {"demo": DEMO, "bootstrap": BOOTSTRAP}


@dataclass(frozen=True)
class Absent:
    """One thing a block must not hold, and a sample of it."""

    root: str
    address: str  # "aws_x.y", or "data.aws_x.y"; "provider" means every provider block
    within: tuple[str, ...]  # nested blocks to descend into first
    kind: str  # "attribute" or "block"
    name: str
    sample: str  # HCL that adds it, indented for the place it goes
    why: str

    @property
    def id(self) -> str:
        where = ".".join((self.address, *self.within))
        return f"{self.root}:{where}:{self.name}"


def attribute(root: str, address: str, name: str, value: str, why: str, *within: str) -> Absent:
    indent = "  " * (1 + len(within))
    return Absent(root, address, within, "attribute", name, f"{indent}{name} = {value}\n", why)


def block(root: str, address: str, name: str, why: str, *within: str, body: str = "") -> Absent:
    indent = "  " * (1 + len(within))
    inner = f"{indent}  {body}\n" if body else ""
    return Absent(
        root, address, within, "block", name, f"{indent}{name} {{\n{inner}{indent}}}\n", why
    )


DEMO_RESOURCES = (
    "aws_dynamodb_table.sessions",
    "aws_cloudwatch_log_group.function",
    "aws_lambda_function.demo",
    "aws_lambda_function_url.demo",
    "aws_lambda_permission.cloudfront_invoke_url",
    "aws_lambda_permission.cloudfront_invoke_function",
    "aws_cloudfront_distribution.demo",
)
TABLE = "aws_dynamodb_table.sessions"
FUNCTION = "aws_lambda_function.demo"
DISTRIBUTION = "aws_cloudfront_distribution.demo"

ABSENCES: list[Absent] = [
    # R74: the seven resources exist exactly once each — none conditional, none multiplied.
    *(
        attribute("demo", address, "count", "0", "R74: the inventory is exact")
        for address in DEMO_RESOURCES
    ),
    *(
        attribute("demo", address, "for_each", "toset([])", "R74: the inventory is exact")
        for address in DEMO_RESOURCES
    ),
    # R75: single hash key, no range key, index or stream.
    attribute("demo", TABLE, "range_key", '"created_at"', "R75: no range key"),
    attribute("demo", TABLE, "stream_enabled", "true", "R75: no stream"),
    attribute("demo", TABLE, "stream_view_type", '"NEW_IMAGE"', "R75: no stream"),
    block("demo", TABLE, "global_secondary_index", "R75: no index", body='name = "by_x"'),
    block("demo", TABLE, "local_secondary_index", "R75: no index", body='name = "by_x"'),
    block("demo", TABLE, "replica", "R75: no stream (a replica needs one)"),
    # R76: no layer, VPC, tracing or dead-letter configuration.
    attribute("demo", FUNCTION, "layers", '["arn:aws:lambda:us-east-1:1:layer:x:1"]', "R76"),
    block("demo", FUNCTION, "vpc_config", "R76: no VPC"),
    block("demo", FUNCTION, "tracing_config", "R76: no tracing", body='mode = "Active"'),
    block("demo", FUNCTION, "dead_letter_config", "R76: no dead-letter configuration"),
    # R77: no CORS block on the Function URL.
    block("demo", "aws_lambda_function_url.demo", "cors", "R77: no CORS"),
    # R78: no logging configuration; managed policies only; no function association.
    block("demo", DISTRIBUTION, "logging_config", "R78: no logging", body='bucket = "x"'),
    block("demo", DISTRIBUTION, "origin_group", "R78: one origin"),
    *(
        block("demo", DISTRIBUTION, name, f"R78: {why}", behaviour)
        for behaviour in ("default_cache_behavior", "ordered_cache_behavior")
        for name, why in (
            ("forwarded_values", "only managed policies (no legacy cache settings)"),
            ("function_association", "no function association"),
            ("lambda_function_association", "no function association"),
        )
    ),
    *(
        attribute("demo", DISTRIBUTION, name, "86400", "R78: only managed policies", behaviour)
        for behaviour in ("default_cache_behavior", "ordered_cache_behavior")
        for name in ("min_ttl", "default_ttl", "max_ttl")
    ),
    # R83, R84: each role's permissions are its one inline policy document and nothing else.
    *(
        attribute(
            "bootstrap",
            role,
            "managed_policy_arns",
            '["arn:aws:iam::aws:policy/AdministratorAccess"]',
            "R83/R84: the role's permissions are pinned to its inline policy",
        )
        for role in ("aws_iam_role.deploy", "aws_iam_role.execution")
    ),
    *(
        block(
            "bootstrap",
            role,
            "inline_policy",
            "R83/R84: the role's permissions are pinned to its inline policy",
            body='name = "extra"',
        )
        for role in ("aws_iam_role.deploy", "aws_iam_role.execution")
    ),
    # R90: exactly custom_domain — no wildcard, no alternative name; a public zone by name.
    attribute(
        "bootstrap",
        "aws_acm_certificate.demo",
        "subject_alternative_names",
        '["*.example.com"]',
        "R90: no alternative name",
    ),
    attribute("bootstrap", "data.aws_route53_zone.demo", "zone_id", '"Z1"', "R90: by name"),
    attribute("bootstrap", "data.aws_route53_zone.demo", "vpc_id", '"vpc-1"', "R90: public"),
    # Security considerations, "Secrets. There are none": no credential in a provider block.
    *(
        attribute(root, "provider", name, '"x"', "Secrets: there are none")
        for root in ROOTS
        for name in ("access_key", "secret_key", "token", "profile")
    ),
    *(
        block(root, "provider", name, "Secrets: the pipeline's role comes from OIDC, not here")
        for root in ROOTS
        for name in ("assume_role", "assume_role_with_web_identity")
    ),
]


def blocks_at(root: Any, rule: Absent) -> list[Block]:
    """The blocks a rule looks into: the addressed block, then each ``within`` step."""
    if rule.address == "provider":
        found = root.of_kind("provider")
    elif rule.address.startswith("data."):
        found = [root.data[rule.address.removeprefix("data.")]]
    else:
        found = [root.resource(rule.address)]
    for step in rule.within:
        found = [child for parent in found for child in parent.children(step)]
    if not found:
        raise AssertionError(f"{rule.id}: nothing to look into")
    return found


def absence_problems(path: Path, rules: list[Absent]) -> list[str]:
    root = read_root(path)
    problems = []
    for rule in rules:
        if ROOTS[rule.root].name != path.name:
            continue
        for found in blocks_at(root, rule):
            present = (
                rule.name in found.attributes
                if rule.kind == "attribute"
                else bool(found.children(rule.name))
            )
            if present:
                problems.append(f"{rule.id} is present ({rule.why})")
    return problems


def copy_root(tmp_path: Path, source: Path) -> Path:
    copy = tmp_path / source.name
    shutil.copytree(source, copy, ignore=shutil.ignore_patterns(".terraform", "tests"))
    return copy


HEADER = {
    "provider": re.compile(r'^provider "aws" \{\n', re.MULTILINE),
}


def header_pattern(address: str) -> re.Pattern[str]:
    if address == "provider":
        return HEADER["provider"]
    kind = "data" if address.startswith("data.") else "resource"
    resource_type, name = address.removeprefix("data.").split(".")
    return re.compile(rf'^{kind} "{resource_type}" "{name}" \{{\n', re.MULTILINE)


def add_to_copy(copy: Path, rule: Absent) -> None:
    """Insert the rule's sample as the first thing inside the block it names."""
    pattern = header_pattern(rule.address)
    for path in sorted(copy.glob("*.tf")):
        text = path.read_text(encoding="utf-8")
        match = pattern.search(text)
        if match is None:
            continue
        position = match.end()
        for depth, step in enumerate(rule.within, 1):
            opener = re.compile(rf"^{'  ' * depth}{step} \{{\n", re.MULTILINE)
            inner = opener.search(text, position)
            assert inner is not None, f"{rule.id}: no {step} block"
            position = inner.end()
        path.write_text(text[:position] + rule.sample + text[position:], encoding="utf-8")
        return
    raise AssertionError(f"{rule.id}: {rule.address} is not declared")


class TestNothingForbiddenIsPresent:
    @pytest.mark.parametrize("name", list(ROOTS))
    def test_r74_r90_the_root_holds_none_of_what_the_spec_rules_out(self, name: str) -> None:
        assert absence_problems(ROOTS[name], ABSENCES) == []

    @pytest.mark.parametrize("rule", ABSENCES, ids=[rule.id for rule in ABSENCES])
    def test_r74_r90_the_same_check_names_it_when_it_is_there(
        self, tmp_path: Path, rule: Absent
    ) -> None:
        copy = copy_root(tmp_path, ROOTS[rule.root])
        assert absence_problems(copy, ABSENCES) == [], "the unchanged copy is clean"
        add_to_copy(copy, rule)
        problems = absence_problems(copy, ABSENCES)
        assert len(problems) == 1 and problems[0].startswith(f"{rule.id} is present"), problems

    def test_the_table_covers_each_requirement_that_states_an_absence(self) -> None:
        """A row deleted from the table deletes its check and its control
        together, so the table's own coverage is pinned."""
        reasons = {rule.why.split(":")[0].split("/")[0] for rule in ABSENCES}
        assert reasons == {"R74", "R75", "R76", "R77", "R78", "R83", "R90", "Secrets"}
        assert len(ABSENCES) == 58
        assert len({rule.id for rule in ABSENCES}) == len(ABSENCES)


# --- R79, R92: nothing tells Terraform to leave a pinned value alone ------------------------------


def ignore_changes_problems(path: Path) -> list[str]:
    """``lifecycle { ignore_changes = [...] }`` makes Terraform keep whatever
    a resource already has. On the function it would leave the old reserved
    concurrency in place when the kill switch is thrown (R79); on the deploy
    role's policy it would leave the unpinned document in place at the second
    application (R92). A fresh apply — which is all a ``terraform test`` run
    is — cannot show either. One use is required and pinned elsewhere: the
    distribution ignores ``web_acl_id`` and nothing else (R78)."""
    problems = []
    for address, found in sorted(read_root(path).resources.items()):
        for lifecycle in found.children("lifecycle"):
            if "ignore_changes" not in lifecycle.attributes:
                continue
            names = [
                str(tree.children[0])
                for tree in lifecycle.attributes["ignore_changes"].iter_subtrees()
                if tree.data in {"identifier", "keyword"}
            ]
            if (path.name, address) == ("demo", DISTRIBUTION) and names == ["web_acl_id"]:
                continue
            problems.append(f"{address} ignores changes to {', '.join(names) or 'something'}")
    return problems


IGNORE_SAMPLES = {
    "the-kill-switch-on-the-function": (
        "demo",
        FUNCTION,
        "  lifecycle {\n    ignore_changes = [reserved_concurrent_executions]\n  }\n",
    ),
    "the-ceilings-on-the-table": (
        "demo",
        TABLE,
        "  lifecycle {\n    ignore_changes = [on_demand_throughput]\n  }\n",
    ),
    "everything-on-the-function-url": (
        "demo",
        "aws_lambda_function_url.demo",
        "  lifecycle {\n    ignore_changes = all\n  }\n",
    ),
    "the-pinned-policy-on-the-deploy-role": (
        "bootstrap",
        "aws_iam_role_policy.deploy",
        "  lifecycle {\n    ignore_changes = [policy]\n  }\n",
    ),
    "the-trust-policy-on-the-deploy-role": (
        "bootstrap",
        "aws_iam_role.deploy",
        "  lifecycle {\n    ignore_changes = [assume_role_policy]\n  }\n",
    ),
}


class TestNothingIsLeftAsItWas:
    @pytest.mark.parametrize("name", list(ROOTS))
    def test_r79_r92_no_resource_ignores_changes_but_the_distributions_web_acl(
        self, name: str
    ) -> None:
        assert ignore_changes_problems(ROOTS[name]) == []

    @pytest.mark.parametrize("case", list(IGNORE_SAMPLES))
    def test_r79_r92_the_same_check_sees_an_ignored_change(self, tmp_path: Path, case: str) -> None:
        name, address, sample = IGNORE_SAMPLES[case]
        copy = copy_root(tmp_path, ROOTS[name])
        add_to_copy(copy, Absent(name, address, (), "block", "lifecycle", sample, ""))
        problems = ignore_changes_problems(copy)
        assert len(problems) == 1 and problems[0].startswith(f"{address} ignores changes to")

    def test_r78_the_distribution_ignoring_more_than_its_web_acl_is_seen(
        self, tmp_path: Path
    ) -> None:
        """``enabled`` beside ``web_acl_id`` would stop the kill switch
        disabling the distribution."""
        copy = copy_root(tmp_path, DEMO)
        main = copy / "main.tf"
        text = main.read_text(encoding="utf-8")
        assert text.count("    ignore_changes = [web_acl_id]\n") == 1
        main.write_text(
            text.replace("ignore_changes = [web_acl_id]", "ignore_changes = [web_acl_id, enabled]"),
            encoding="utf-8",
        )
        assert ignore_changes_problems(copy) == [
            f"{DISTRIBUTION} ignores changes to web_acl_id, enabled"
        ]


# --- What the offline reading cannot follow is refused ------------------------------------------


def walk(blocks: list[Block]) -> list[Block]:
    found = []
    for item in blocks:
        found.append(item)
        found.extend(walk(item.blocks))
    return found


def dynamic_block_problems(path: Path) -> list[str]:
    """A ``dynamic "x"`` block generates nested ``x`` blocks that
    ``children("x")`` does not see, so every absence above (and every
    "exactly one" elsewhere) would pass over it. Neither root has one."""
    return [
        f"{outer.kind} {'.'.join(outer.labels)}: dynamic {' '.join(inner.labels)}"
        for outer in read_root(path).blocks
        for inner in walk(outer.blocks)
        if inner.kind == "dynamic"
    ]


DYNAMIC_SAMPLES = {
    "cors-on-the-function-url": (
        "demo",
        "aws_lambda_function_url.demo",
        '  dynamic "cors" {\n    for_each = [1]\n    content {\n'
        '      allow_origins = ["*"]\n    }\n  }\n',
    ),
    "index-on-the-table": (
        "demo",
        TABLE,
        '  dynamic "global_secondary_index" {\n    for_each = ["by_x"]\n    content {\n'
        "      name = global_secondary_index.value\n    }\n  }\n",
    ),
    "second-notification-set-on-the-budget": (
        "bootstrap",
        "aws_budgets_budget.demo",
        '  dynamic "notification" {\n    for_each = []\n    content {\n'
        "      threshold = 1\n    }\n  }\n",
    ),
}


#: The one directory each root may hold besides ``.terraform/`` (R80 (e), S51).
ROOT_DIRECTORIES = {"demo": frozenset({"tests"}), "bootstrap": frozenset({"policies"})}


def root_file_problems(path: Path) -> list[str]:
    """Everything Terraform would load from the directory is something
    ``read_root`` reads: plain ``*.tf`` files only. JSON configuration,
    override files (merged into existing blocks, so they change a resource
    without adding one) and automatic variable files are refused.

    Directories are allowed per root (S51): the bootstrap's ``policies/``
    (R81) and the demo's ``tests/`` (R80 (a)), plus the git-ignored
    ``.terraform/`` cache. (Reviewer, 2026-12-21: this was one set for both
    roots, so a ``tests/`` in the bootstrap or a ``policies/`` in the demo
    passed.)"""
    allowed_directories = ROOT_DIRECTORIES.get(path.name, frozenset()) | {".terraform"}
    problems = []
    for entry in sorted(path.iterdir()):
        name = entry.name
        if entry.is_dir():
            if name not in allowed_directories:
                problems.append(f"directory {name}")
        elif name == "override.tf" or name.endswith("_override.tf"):
            problems.append(f"override file {name}")
        elif name.endswith(".tf") or name == ".terraform.lock.hcl":
            continue
        else:
            problems.append(f"file {name} is not a .tf file")
    return problems


FILE_SAMPLES = {
    "resource.tf.json": '{"resource": {"aws_iam_role": {"sneaky": {"name": "x"}}}}\n',
    "override.tf": (
        'resource "aws_lambda_function_url" "demo" {\n  authorization_type = "NONE"\n}\n'
    ),
    "url_override.tf": 'resource "aws_lambda_function_url" "demo" {\n}\n',
    "override.tf.json": "{}\n",
    "terraform.tfvars": "reserved_concurrency = 1000\n",
    "ceilings.auto.tfvars": "reserved_concurrency = 1000\n",
    "ceilings.auto.tfvars.json": '{"reserved_concurrency": 1000}\n',
    "terraform.tfvars.json": '{"reserved_concurrency": 1000}\n',
    "main.tofu": "",
}


def test_directory_problems(path: Path) -> list[str]:
    """``terraform test`` loads ``*.tftest.hcl`` and ``*.tftest.json``; the
    job counts ``run`` blocks in the former only, and the offline checks read
    only those."""
    problems = []
    for entry in sorted(path.iterdir()):
        if entry.is_dir():
            if entry.name != "fixtures":
                problems.append(f"directory {entry.name}")
        elif not entry.name.endswith(".tftest.hcl"):
            problems.append(f"file {entry.name} is not a .tftest.hcl file")
    return problems


test_directory_problems.__test__ = False  # type: ignore[attr-defined]


class TestTheReadingIsComplete:
    @pytest.mark.parametrize("name", list(ROOTS))
    def test_r80_no_dynamic_block_in_either_root(self, name: str) -> None:
        assert dynamic_block_problems(ROOTS[name]) == []

    @pytest.mark.parametrize("case", list(DYNAMIC_SAMPLES))
    def test_r80_a_dynamic_block_is_seen_where_the_static_check_is_blind(
        self, tmp_path: Path, case: str
    ) -> None:
        name, address, sample = DYNAMIC_SAMPLES[case]
        copy = copy_root(tmp_path, ROOTS[name])
        rule = Absent(name, address, (), "block", "dynamic", sample, "")
        add_to_copy(copy, rule)
        assert absence_problems(copy, ABSENCES) == [], "the premise: the static check misses it"
        assert len(dynamic_block_problems(copy)) == 1

    @pytest.mark.parametrize("name", list(ROOTS))
    def test_r80_each_root_holds_only_files_the_offline_checks_read(self, name: str) -> None:
        assert root_file_problems(ROOTS[name]) == []
        assert read_root(ROOTS[name]).blocks

    @pytest.mark.parametrize("name", list(ROOTS))
    @pytest.mark.parametrize("sample", list(FILE_SAMPLES))
    def test_ac28_ac29_a_file_terraform_loads_and_the_checks_do_not_is_refused(
        self, tmp_path: Path, name: str, sample: str
    ) -> None:
        copy = copy_root(tmp_path, ROOTS[name])
        assert root_file_problems(copy) == []
        (copy / sample).write_text(FILE_SAMPLES[sample], encoding="utf-8")
        assert len(root_file_problems(copy)) == 1

    def test_r80_an_unexpected_directory_in_a_root_is_refused(self, tmp_path: Path) -> None:
        copy = copy_root(tmp_path, DEMO)
        (copy / "modules" / "extra").mkdir(parents=True)
        assert root_file_problems(copy) == ["directory modules"]

    def test_r80_the_test_directory_holds_only_hcl_test_files(self, tmp_path: Path) -> None:
        assert test_directory_problems(DEMO / "tests") == []
        copy = tmp_path / "tests"
        shutil.copytree(DEMO / "tests", copy)
        (copy / "hidden.tftest.json").write_text("{}\n", encoding="utf-8")
        (copy / "mocks").mkdir()
        assert test_directory_problems(copy) == [
            "file hidden.tftest.json is not a .tftest.hcl file",
            "directory mocks",
        ]


# --- R90: nothing is substituted when a lookup finds nothing -------------------------------------

FALLBACKS = ("try", "coalesce", "coalescelist", "can", "lookup", "one", "concat")
#: Where a function from the list is used for something that is not a fallback
#: for an absent zone, certificate or distribution — each one read and listed.
FALLBACK_ALLOWED = {
    # validations test a value's shape with can(regex(...))
    ("variables.tf", "can"),
    # the OIDC provider is created or looked up, never both (R81); one() of the two lists
    ("iam.tf", "one"),
    ("iam.tf", "concat"),
    # the deploy policy's list of dropped Sids (R81)
    # the tag postcondition reads a tag that may be missing: lookup(..., "") == name_prefix,
    # which refuses a distribution without the tag (R92)
    ("edge.tf", "lookup"),
    # the certificate's single validation option (R90 (b))
    ("edge.tf", "one"),
}


def fallback_problems(files: dict[str, str]) -> list[str]:
    """AC34: "nothing substituted when it is absent". Every use of a function
    that can turn a missing value into a present one, outside the uses read
    and listed above."""
    problems = []
    for name, text in sorted(files.items()):
        code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
        for function in FALLBACKS:
            if re.search(rf"\b{function}\s*\(", code) and (name, function) not in FALLBACK_ALLOWED:
                problems.append(f"{name} calls {function}()")
    return problems


def bootstrap_texts() -> dict[str, str]:
    return {path.name: path.read_text(encoding="utf-8") for path in sorted(BOOTSTRAP.glob("*.tf"))}


class TestNoFallbackR90:
    def test_ac34_no_lookup_in_the_bootstrap_has_a_fallback(self) -> None:
        texts = bootstrap_texts()
        assert len(texts) >= 5
        assert fallback_problems(texts) == []

    @pytest.mark.parametrize(
        ("name", "line"),
        [
            (
                "edge.tf",
                "  zone_id = try(data.aws_route53_zone.demo[0].zone_id, var.fallback_zone)",
            ),
            ("edge.tf", '  zone_id = coalesce(data.aws_route53_zone.demo[0].zone_id, "Z1")'),
            ("edge.tf", "  x = can(data.aws_route53_zone.demo[0].zone_id) ? 1 : 0"),
            ("edge.tf", "  ids = coalescelist(data.aws_route53_zone.demo[*].zone_id, [])"),
            ("outputs.tf", '  value = try(aws_acm_certificate.demo[0].arn, "")'),
            ("billing.tf", "  values = concat([local.cost_tag_filter], [])"),
            ("state.tf", "  bucket = one(aws_s3_bucket.state[*].id)"),
            ("main.tf", '  x = lookup(var.tags, "project", "")'),
        ],
    )
    def test_ac34_the_same_scan_sees_a_fallback(self, name: str, line: str) -> None:
        texts = bootstrap_texts()
        texts[name] += f"\nlocals {{\n{line}\n}}\n"
        assert len(fallback_problems(texts)) == 1

    def test_ac34_a_fallback_named_only_in_a_comment_is_not_one(self) -> None:
        texts = bootstrap_texts()
        texts["edge.tf"] += "\n# never try(...) here\n"
        assert fallback_problems(texts) == []

    def test_ac34_each_allowed_use_exists(self) -> None:
        """An allowance for a use that is gone would let a new one in unread."""
        texts = bootstrap_texts()
        for name, function in sorted(FALLBACK_ALLOWED):
            code = "\n".join(line.split("#", 1)[0] for line in texts[name].splitlines())
            assert re.search(rf"\b{function}\s*\(", code), (name, function)


# --- R80 (e), item by item ----------------------------------------------------------------------
#
# R80 (e) (ratified 2026-12-20, S48) lists what the offline checks refuse.
# AC28 asks for each prohibition to be shown failing on a sample. The checks
# live beside the requirement they serve; this table names, for each item of
# R80 (e) as written, the sample that breaks it and the judgement that must
# say so, and runs them — so an item cannot lose its control unnoticed.


def _r80e_root_file(name: str, text: str) -> Any:
    def run(tmp_path: Path) -> list[str]:
        copy = copy_root(tmp_path, DEMO)
        (copy / name).write_text(text, encoding="utf-8")
        return root_file_problems(copy)

    return run


def _r80e_root_directory(tmp_path: Path) -> list[str]:
    copy = copy_root(tmp_path, BOOTSTRAP)
    (copy / "modules").mkdir()
    return root_file_problems(copy)


def _r80e_tests_entry(name: str, directory: bool = False) -> Any:
    def run(tmp_path: Path) -> list[str]:
        copy = tmp_path / "tests"
        shutil.copytree(DEMO / "tests", copy)
        if directory:
            (copy / name).mkdir()
        else:
            (copy / name).write_text("{}\n", encoding="utf-8")
        return test_directory_problems(copy)

    return run


def _r80e_ignore(case: str) -> Any:
    def run(tmp_path: Path) -> list[str]:
        name, address, sample = IGNORE_SAMPLES[case]
        copy = copy_root(tmp_path, ROOTS[name])
        add_to_copy(copy, Absent(name, address, (), "block", "lifecycle", sample, ""))
        return ignore_changes_problems(copy)

    return run


def _r80e_dynamic(case: str) -> Any:
    def run(tmp_path: Path) -> list[str]:
        name, address, sample = DYNAMIC_SAMPLES[case]
        copy = copy_root(tmp_path, ROOTS[name])
        add_to_copy(copy, Absent(name, address, (), "block", "dynamic", sample, ""))
        return dynamic_block_problems(copy)

    return run


def _r80e_workflow(job_name: str, old: str, new: str) -> Any:
    def run(tmp_path: Path) -> list[str]:
        from .test_infra_package_ci_wiring import (
            WORKFLOW,
            blocking_problems,
            job,
            replace_in_job,
            workflow_problems,
        )

        text = WORKFLOW.read_text(encoding="utf-8")
        if job_name:
            text = replace_in_job(text, job_name, old, new)
            return blocking_problems(job_name, job(job_name, text))
        assert text.count(old) == 1, old
        return workflow_problems(text.replace(old, new))

    return run


PACKAGE_HEAD = "  package:\n    runs-on: ubuntu-latest\n"
INFRA_HEAD = "  infra:\n    runs-on: ubuntu-latest\n"
FMT_STEP = "      - name: terraform fmt -check\n"

R80E = {
    "ignore_changes on the function": _r80e_ignore("the-kill-switch-on-the-function"),
    "ignore_changes on the deploy policy": _r80e_ignore("the-pinned-policy-on-the-deploy-role"),
    "a dynamic block in the demo root": _r80e_dynamic("cors-on-the-function-url"),
    "a dynamic block in the bootstrap root": _r80e_dynamic("second-notification-set-on-the-budget"),
    "a *.tf.json file": _r80e_root_file("resource.tf.json", FILE_SAMPLES["resource.tf.json"]),
    "an override.tf": _r80e_root_file("override.tf", FILE_SAMPLES["override.tf"]),
    "a *_override.tf": _r80e_root_file("url_override.tf", FILE_SAMPLES["url_override.tf"]),
    "a terraform.tfvars": _r80e_root_file("terraform.tfvars", FILE_SAMPLES["terraform.tfvars"]),
    "a *.auto.tfvars": _r80e_root_file(
        "ceilings.auto.tfvars", FILE_SAMPLES["ceilings.auto.tfvars"]
    ),
    "an unexpected directory in a root": _r80e_root_directory,
    "a non-.tftest.hcl file under infra/demo/tests": _r80e_tests_entry("x.tftest.json"),
    "a directory other than fixtures/ under infra/demo/tests": _r80e_tests_entry("mocks", True),
    "a job key but runs-on and steps (package)": _r80e_workflow(
        "package", PACKAGE_HEAD, PACKAGE_HEAD + "    timeout-minutes: 5\n"
    ),
    "a job key but runs-on and steps (infra)": _r80e_workflow(
        "infra", INFRA_HEAD, INFRA_HEAD + "    env:\n      X: y\n"
    ),
    "a step key but name, uses, with and run": _r80e_workflow(
        "infra", FMT_STEP, FMT_STEP + "        timeout-minutes: 5\n"
    ),
    "a workflow-level env": _r80e_workflow("", "\njobs:\n", "\nenv:\n  X: y\n\njobs:\n"),
    "a workflow-level defaults": _r80e_workflow(
        "", "\njobs:\n", "\ndefaults:\n  run:\n    shell: bash {0}\n\njobs:\n"
    ),
    "a pull_request trigger with a branch filter": _r80e_workflow(
        "", "  pull_request:\n", "  pull_request:\n    branches: [main]\n"
    ),
    "a pull_request trigger with a path filter": _r80e_workflow(
        "", "  pull_request:\n", "  pull_request:\n    paths-ignore: ['infra/**']\n"
    ),
}


class TestEachR80eProhibitionFailsOnASample:
    @pytest.mark.parametrize("item", list(R80E))
    def test_ac28_r80e_the_prohibition_fails_on_its_sample(self, tmp_path: Path, item: str) -> None:
        assert R80E[item](tmp_path) != [], item

    def test_ac28_r80e_control_the_same_judgements_pass_the_repository(self) -> None:
        from .test_infra_package_ci_wiring import (
            WORKFLOW,
            blocking_problems,
            job,
            workflow_problems,
        )

        text = WORKFLOW.read_text(encoding="utf-8")
        assert workflow_problems(text) == []
        for name in ("package", "infra"):
            assert blocking_problems(name, job(name, text)) == []
        for path in ROOTS.values():
            assert root_file_problems(path) == []
            assert dynamic_block_problems(path) == []
            assert ignore_changes_problems(path) == []
        assert test_directory_problems(DEMO / "tests") == []
