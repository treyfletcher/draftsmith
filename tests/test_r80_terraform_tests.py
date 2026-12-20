"""R80 (a), (b): the ``terraform test`` files under ``infra/demo/tests/``, checked offline.

Terraform cannot run here, so the files first execute in CI's ``infra`` job.
They must not reach it vacuous or broken, so this module reads them as data
and *evaluates* them against the root with ``tests/hcl_eval.py``:

* every ``assert`` of every ``apply`` run is evaluated with the run's
  variables, the root's configuration and the files' overrides, and must hold
  — so a change to ``infra/demo`` that the runs would catch in CI is caught
  here first, and an assertion that could never pass is caught before CI;
* every negative run's ``expect_failures`` must equal the set of variables
  whose validations its values break, and the control run breaks none;
* an override may set only attributes the root leaves to the provider, so no
  assertion can be satisfied by an override instead of the configuration;
* every resource attribute an assertion reads is listed in ``RELIED_ON`` with
  the schema shape it is assumed to have. Those are the provider facts only
  CI can confirm; the list is derived from what the evaluation actually read,
  so it cannot fall behind the files.

The job's own counting (``awk '/^run[[:space:]]+"/'``) is compared with the
parsed run blocks, so a run the count would miss fails here.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from .hcl_eval import (
    Block,
    Evaluator,
    Lazy,
    Ref,
    Unresolved,
    evaluate,
    read_file,
    read_root,
    root_evaluator,
    validation_passes,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEMO = REPO_ROOT / "infra" / "demo"
TESTS_DIR = DEMO / "tests"

#: Every resource or data attribute the runs read, with the shape it is
#: assumed to have in hashicorp/aws 6.x. Only CI's ``terraform test`` can
#: confirm these (R80 (a)); the report lists them.
RELIED_ON: dict[str, str] = {
    "aws_lambda_function.function_name": "string, configured",
    "aws_lambda_function.runtime": "string, configured",
    "aws_lambda_function.architectures": "list(string), configured",
    "aws_lambda_function.handler": "string, configured",
    "aws_lambda_function.memory_size": "number, configured",
    "aws_lambda_function.timeout": "number, configured",
    "aws_lambda_function.reserved_concurrent_executions": "number, configured",
    "aws_lambda_function.role": "string, configured",
    "aws_lambda_function.environment": "nested block, list (max 1)",
    "aws_lambda_function.environment.variables": "map(string), configured",
    "aws_lambda_function.logging_config": "nested block, list (max 1)",
    "aws_lambda_function.logging_config.log_format": "string, configured",
    "aws_lambda_function.logging_config.log_group": "string, configured",
    "aws_cloudwatch_log_group.name": "string, configured",
    "aws_cloudwatch_log_group.retention_in_days": "number, configured",
    "aws_dynamodb_table.name": "string, configured",
    "aws_dynamodb_table.hash_key": "string, configured",
    "aws_dynamodb_table.billing_mode": "string, configured",
    "aws_dynamodb_table.on_demand_throughput": "nested block, list (max 1)",
    "aws_dynamodb_table.on_demand_throughput.max_read_request_units": "number, configured",
    "aws_dynamodb_table.on_demand_throughput.max_write_request_units": "number, configured",
    "aws_dynamodb_table.ttl": "nested block, list (max 1)",
    "aws_dynamodb_table.ttl.attribute_name": "string, configured",
    "aws_dynamodb_table.ttl.enabled": "bool, configured",
    "aws_lambda_function_url.authorization_type": "string, configured",
    "aws_lambda_function_url.invoke_mode": "string, configured",
    "aws_lambda_function_url.function_url": "string, computed (overridden)",
    "aws_lambda_permission.action": "string, configured",
    "aws_lambda_permission.principal": "string, configured",
    "aws_lambda_permission.source_arn": "string, configured from the distribution's arn",
    "aws_lambda_permission.function_url_auth_type": "string, configured",
    "aws_cloudfront_distribution.arn": "string, computed (overridden)",
    "aws_cloudfront_distribution.domain_name": "string, computed (overridden)",
    "aws_cloudfront_distribution.enabled": "bool, configured",
    "aws_cloudfront_distribution.price_class": "string, configured",
    "aws_cloudfront_distribution.aliases": "set(string), configured",
    "aws_cloudfront_distribution.origin": "nested block, set (one element)",
    "aws_cloudfront_distribution.origin.domain_name": "string, configured",
    "aws_cloudfront_distribution.origin.origin_access_control_id": "string, configured",
    "aws_cloudfront_distribution.default_cache_behavior": "nested block, list (max 1)",
    "aws_cloudfront_distribution.default_cache_behavior.cache_policy_id": "string, configured",
    "aws_cloudfront_distribution.default_cache_behavior.origin_request_policy_id": "string",
    "aws_cloudfront_distribution.default_cache_behavior.response_headers_policy_id": "string",
    "aws_cloudfront_distribution.default_cache_behavior.allowed_methods": "set(string)",
    "aws_cloudfront_distribution.default_cache_behavior.viewer_protocol_policy": "string",
    "aws_cloudfront_distribution.ordered_cache_behavior": "nested block, list",
    "aws_cloudfront_distribution.ordered_cache_behavior.path_pattern": "string, configured",
    "aws_cloudfront_distribution.ordered_cache_behavior.cache_policy_id": "string, configured",
    "aws_cloudfront_distribution.ordered_cache_behavior.allowed_methods": "set(string)",
    "aws_cloudfront_distribution.ordered_cache_behavior.viewer_protocol_policy": "string",
    "aws_cloudfront_distribution.viewer_certificate": "nested block, list (max 1)",
    "aws_cloudfront_distribution.viewer_certificate.cloudfront_default_certificate": "bool",
    "aws_cloudfront_distribution.viewer_certificate.acm_certificate_arn": "string, configured",
    "aws_cloudfront_distribution.viewer_certificate.ssl_support_method": "string, configured",
    "aws_cloudfront_distribution.viewer_certificate.minimum_protocol_version": "string",
    "data.aws_cloudfront_cache_policy.id": "string, computed (overridden)",
    "data.aws_cloudfront_origin_request_policy.id": "string, computed (overridden)",
    "data.aws_cloudfront_response_headers_policy.id": "string, computed (overridden)",
}

SET_TYPED = {path for path, shape in RELIED_ON.items() if shape.startswith("set(")}

#: R80 (a)'s list, as the attributes the runs must read between them.
R80_A_READS = {
    "aws_lambda_function.memory_size",
    "aws_lambda_function.timeout",
    "aws_lambda_function.runtime",
    "aws_lambda_function.handler",
    "aws_lambda_function.architectures",
    "aws_lambda_function.reserved_concurrent_executions",
    "aws_lambda_function.environment.variables",
    "aws_lambda_function_url.authorization_type",
    "aws_lambda_permission.principal",
    "aws_lambda_permission.source_arn",
    "aws_lambda_permission.action",
    "aws_dynamodb_table.hash_key",
    "aws_dynamodb_table.ttl.attribute_name",
    "aws_dynamodb_table.billing_mode",
    "aws_dynamodb_table.on_demand_throughput.max_read_request_units",
    "aws_dynamodb_table.on_demand_throughput.max_write_request_units",
    "aws_cloudfront_distribution.default_cache_behavior.cache_policy_id",
    "aws_cloudfront_distribution.default_cache_behavior.allowed_methods",
    "aws_cloudfront_distribution.default_cache_behavior.viewer_protocol_policy",
    "aws_cloudfront_distribution.ordered_cache_behavior.cache_policy_id",
    "aws_cloudfront_distribution.ordered_cache_behavior.allowed_methods",
    "aws_cloudfront_distribution.ordered_cache_behavior.viewer_protocol_policy",
    "aws_cloudfront_distribution.viewer_certificate.cloudfront_default_certificate",
    "aws_cloudfront_distribution.viewer_certificate.acm_certificate_arn",
    "aws_cloudfront_distribution.viewer_certificate.minimum_protocol_version",
    "aws_cloudfront_distribution.aliases",
    "aws_cloudfront_distribution.enabled",
}

#: R80 (a)'s negative runs: the variable that must fail, and a test of the values given.
R80_A_NEGATIVES: list[tuple[str, str, Callable[[Mapping[str, Any]], bool]]] = [
    ("concurrency 0", "reserved_concurrency", lambda v: v.get("reserved_concurrency") == 0),
    ("concurrency 11", "reserved_concurrency", lambda v: v.get("reserved_concurrency") == 11),
    (
        "read throughput 101",
        "max_read_request_units",
        lambda v: v.get("max_read_request_units") == 101,
    ),
    (
        "domain without certificate",
        "custom_domain",
        lambda v: bool(v.get("custom_domain")) and not v.get("acm_certificate_arn"),
    ),
    (
        "certificate without domain",
        "custom_domain",
        lambda v: (
            not v.get("custom_domain")
            and str(v.get("acm_certificate_arn", "")).startswith("arn:aws:acm:us-east-1:")
        ),
    ),
    (
        "certificate outside us-east-1",
        "acm_certificate_arn",
        lambda v: (
            bool(v.get("custom_domain"))
            and str(v.get("acm_certificate_arn", "")).startswith("arn:aws:acm:")
            and ":us-east-1:" not in str(v.get("acm_certificate_arn"))
        ),
    ),
]


# --- Reading the test files ----------------------------------------------------------------


@dataclass
class TfTestFile:
    path: Path
    blocks: list[Block]

    def of_kind(self, kind: str) -> list[Block]:
        return [block for block in self.blocks if block.kind == kind]

    @property
    def runs(self) -> list[Block]:
        return self.of_kind("run")


def read_test_files(directory: Path = TESTS_DIR) -> list[TfTestFile]:
    return [TfTestFile(path, read_file(path)) for path in sorted(directory.glob("*.tftest.hcl"))]


def constant(tree: Any) -> Any:
    return evaluate(tree)


def target_of(block: Block) -> str:
    target = evaluate(block.attributes["target"])
    assert isinstance(target, Ref), target
    return target.path


def overrides(blocks: list[Block]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for block in blocks:
        if block.kind in {"override_resource", "override_data"}:
            found.setdefault(target_of(block), {}).update(constant(block.attributes["values"]))
    return found


def run_variables(file: TfTestFile, run: Block) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for block in file.of_kind("variables"):
        values.update({k: constant(v) for k, v in block.attributes.items()})
    for block in run.children("variables"):
        values.update({k: constant(v) for k, v in block.attributes.items()})
    return values


def command_of(run: Block) -> str:
    tree = run.attributes.get("command")
    if tree is None:
        return "apply"
    reference = evaluate(tree)
    assert isinstance(reference, Ref), reference
    return reference.path


# --- Evaluating a run against the root ------------------------------------------------------


@dataclass
class Reads:
    paths: set[str] = field(default_factory=set)


class View(Mapping[str, Any]):
    """One resource or nested block as a run would see it: configured
    attributes evaluated, overridden ones from the override, everything else
    unknown (the mock's to invent)."""

    def __init__(
        self,
        schema_path: str,
        block: Block,
        override: Mapping[str, Any],
        evaluator: Callable[[], Evaluator],
        reads: Reads,
    ) -> None:
        self._path = schema_path
        self._block = block
        self._override = dict(override)
        self._evaluator = evaluator
        self._reads = reads

    def __getitem__(self, name: str) -> Any:
        path = f"{self._path}.{name}"
        self._reads.paths.add(path)
        if name in self._override:
            value = self._override[name]
        elif name in self._block.attributes:
            value = self._evaluator().evaluate(self._block.attributes[name])
        elif self._block.children(name):
            return [
                View(path, child, {}, self._evaluator, self._reads)
                for child in self._block.children(name)
            ]
        else:
            return Ref(f"(unconfigured) {path}")
        if path in SET_TYPED and isinstance(value, list):
            return frozenset(value)
        return value

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str)

    def __iter__(self) -> Iterator[str]:
        return iter([*self._block.attributes, *self._override])

    def __len__(self) -> int:
        return len(self._block.attributes)


def run_evaluator(root: Any, file: TfTestFile, run: Block, reads: Reads) -> Evaluator:
    mocked = overrides(file.blocks) | overrides(run.blocks)
    holder: dict[str, Evaluator] = {}

    def current() -> Evaluator:
        return holder["evaluator"]

    resources: dict[str, dict[str, View]] = {}
    for address, block in root.resources.items():
        kind, name = address.split(".")
        resources.setdefault(kind, {})[name] = View(
            kind, block, mocked.get(address, {}), current, reads
        )
    data: dict[str, dict[str, View]] = {}
    for address, block in root.data.items():
        kind, name = address.split(".")
        data.setdefault(kind, {})[name] = View(
            f"data.{kind}", block, mocked.get(f"data.{address}", {}), current, reads
        )
    output_trees = {name: block.attributes["value"] for name, block in root.outputs.items()}
    evaluator = root_evaluator(
        root,
        run_variables(file, run),
        data=data,
        output=Lazy(output_trees, current),
        **resources,
    )
    holder["evaluator"] = evaluator
    return evaluator


def failing_validations(root: Any, variables: Mapping[str, Any]) -> set[str]:
    failing = set()
    for name, block in root.variables.items():
        if not block.children("validation"):
            continue
        value = variables.get(name, root_evaluator(root, {}).scope["var"].get(name))
        if name not in variables and "default" not in block.attributes:
            raise AssertionError(f"required variable {name} is not given")
        others = {k: v for k, v in variables.items() if k != name}
        if not validation_passes(root, name, value, **others):
            failing.add(name)
    return failing


def expected_failures(run: Block) -> set[str]:
    tree = run.attributes.get("expect_failures")
    if tree is None:
        return set()
    references = evaluate(tree)
    names = set()
    for reference in references:
        assert isinstance(reference, Ref) and reference.path.startswith("var."), reference
        names.add(reference.path.removeprefix("var."))
    return names


@pytest.fixture(scope="module")
def root() -> Any:
    return read_root(DEMO)


@pytest.fixture(scope="module")
def files() -> list[TfTestFile]:
    return read_test_files()


def all_runs(files: list[TfTestFile]) -> list[tuple[TfTestFile, Block]]:
    return [(file, run) for file in files for run in file.runs]


RUN_IDS = [f"{f.path.name}::{r.labels[0]}" for f, r in all_runs(read_test_files())]


# --- The tests -------------------------------------------------------------------------------


class TestShapeOfTheTestFiles:
    def test_r80_there_are_test_files_with_runs(self, files: list[TfTestFile]) -> None:
        assert [f.path.name for f in files] == ["demo.tftest.hcl", "validation.tftest.hcl"]
        assert all(f.runs for f in files)
        assert len(all_runs(files)) >= 15

    def test_r80_each_file_mocks_the_provider_and_configures_no_real_one(
        self, files: list[TfTestFile]
    ) -> None:
        for file in files:
            mocks = file.of_kind("mock_provider")
            assert [m.labels for m in mocks] == [("aws",)], file.path.name
            assert file.of_kind("provider") == [], file.path.name
            kinds = {block.kind for block in file.blocks}
            assert kinds <= {
                "mock_provider",
                "variables",
                "override_data",
                "override_resource",
                "run",
            }, kinds
            for run in file.runs:
                assert run.children("module") == [], "a run that tests another module"
                assert run.children("providers") == []
                assert "providers" not in run.attributes

    def test_r80_run_names_are_unique_and_commands_are_plan_or_apply(
        self, files: list[TfTestFile]
    ) -> None:
        names = [run.labels[0] for _, run in all_runs(files)]
        assert len(names) == len(set(names))
        for _, run in all_runs(files):
            assert command_of(run) in {"plan", "apply"}

    def test_r80_the_jobs_awk_count_equals_the_parsed_runs(self, files: list[TfTestFile]) -> None:
        completed = subprocess.run(
            ["awk", '/^run[[:space:]]+"/ { n++ } END { print n + 0 }', *[f.path for f in files]],
            capture_output=True,
            text=True,
            check=True,
        )
        assert int(completed.stdout) == len(all_runs(files))

    @pytest.mark.parametrize(
        ("text", "parsed", "counted"),
        [
            ('run "a" {\n  command = plan\n}\n', 1, 1),
            ('  run "a" {\n    command = plan\n  }\n', 1, 0),
            ('run "a" {\n}\n\n# run "b" {}\n', 1, 1),
        ],
        ids=["column-0", "indented", "commented"],
    )
    def test_r80_the_count_comparison_sees_a_run_awk_would_miss(
        self, tmp_path: Path, text: str, parsed: int, counted: int
    ) -> None:
        path = tmp_path / "x.tftest.hcl"
        path.write_text(text, encoding="utf-8")
        completed = subprocess.run(
            ["awk", '/^run[[:space:]]+"/ { n++ } END { print n + 0 }', path],
            capture_output=True,
            text=True,
            check=True,
        )
        assert len(TfTestFile(path, read_file(path)).runs) == parsed
        assert int(completed.stdout) == counted

    def test_r80_the_package_fixture_exists_and_is_committed(self, files: list[TfTestFile]) -> None:
        paths = {run_variables(file, run).get("package_path") for file, run in all_runs(files)}
        assert paths == {"tests/fixtures/package.zip"}
        fixture = DEMO / "tests" / "fixtures" / "package.zip"
        assert fixture.is_file() and fixture.stat().st_size > 0
        listed = subprocess.run(
            ["git", "ls-files", "--error-unmatch", str(fixture.relative_to(REPO_ROOT))],
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
        )
        assert listed.returncode == 0, "the fixture must be committed for CI to hash it"


def fmt_problems(text: str) -> list[str]:
    """An approximation of ``terraform fmt``'s layout rules, for files this
    sandbox cannot format: two-space indentation (brackets opened on one line
    count once), one space each side of ``=``, the ``=`` of consecutive
    one-line attributes aligned one column past the longest name, no tabs or
    trailing space, one final newline. CI's ``fmt -check`` is the authority;
    this catches the usual slips before CI does."""
    out: list[str] = []
    lines = text.split("\n")
    if not text.endswith("\n") or text.endswith("\n\n"):
        out.append("file must end with exactly one newline")
    stack: list[int] = []
    group: list[tuple[int, int, int, int]] = []  # (line, indent, name length, = column)

    def close() -> None:
        if len(group) >= 1:
            width = max(g[2] for g in group)
            for n, ind, _length, eq in group:
                if eq != ind + width + 1:
                    out.append(f"{n}: '=' at column {eq}, expected {ind + width + 1}")
        group.clear()

    for i, line in enumerate(lines[:-1], 1):
        if "\t" in line:
            out.append(f"{i}: tab")
        if line != line.rstrip():
            out.append(f"{i}: trailing whitespace")
        stripped = line.strip()
        code = re.sub(r'"(?:[^"\\]|\\.)*"', '""', stripped)
        code = code.split("#", 1)[0].rstrip() if not code.startswith("#") else ""
        closing = len(re.match(r"^[\]\}\)]*", code).group(0)) if code else 0
        remaining = stack[: len(stack) - closing] if closing else stack
        expect = 2 * len(set(remaining))
        if stripped and len(line) - len(line.lstrip()) != expect and not stripped.startswith("#"):
            out.append(f"{i}: indent {len(line) - len(line.lstrip())}, expected {expect}")
        m = re.match(r"^(\s*)([A-Za-z0-9_\"-]+)(\s*)=(?!=)(\s*)(.*)$", line)
        opens = code.count("{") + code.count("[") + code.count("(")
        closes = code.count("}") + code.count("]") + code.count(")")
        multiline = m and opens > closes
        if m and not multiline and stripped and not stripped.startswith("#"):
            if m.group(4) != " ":
                out.append(f"{i}: one space after '='")
            if group and group[-1][1] != len(m.group(1)):
                close()
            group.append(
                (
                    i,
                    len(m.group(1)),
                    len(m.group(2)),
                    len(m.group(1)) + len(m.group(2)) + len(m.group(3)),
                )
            )
        else:
            close()
            if m and m.group(3) != " ":
                out.append(f"{i}: one space before '=' on a multi-line attribute")
        for ch in code:
            if ch in "{[(":
                stack.append(i)
            elif ch in "}])":
                stack.pop()
    close()
    if stack:
        out.append("unbalanced brackets")
    return out


FMT_SAMPLES = {
    "aligned": (
        'run "a" {\n  command = plan\n\n  variables {\n    ab  = 1\n    abc = 2\n  }\n}\n',
        True,
    ),
    "misaligned": ("variables {\n  ab = 1\n  abc = 2\n}\n", False),
    "over-aligned": ("variables {\n  ab   = 1\n  abc  = 2\n}\n", False),
    "four-space-indent": ("variables {\n    ab = 1\n}\n", False),
    "tab": ("variables {\n\tab = 1\n}\n", False),
    "trailing-space": ("variables {\n  ab = 1 \n}\n", False),
    "no-final-newline": ("variables {\n  ab = 1\n}", False),
    "two-spaces-after-equals": ("variables {\n  ab =  1\n}\n", False),
    "multi-line-value-unaligned": (
        'run "a" {\n  target = x\n  values = {\n    id = 1\n  }\n  command = plan\n}\n',
        True,
    ),
}


class TestLayout:
    def test_r80_the_test_files_are_laid_out_as_terraform_fmt_would(
        self, files: list[TfTestFile]
    ) -> None:
        for file in files:
            assert fmt_problems(file.path.read_text(encoding="utf-8")) == [], file.path.name

    @pytest.mark.parametrize("case", list(FMT_SAMPLES))
    def test_r80_the_layout_check_sees_a_slip(self, case: str) -> None:
        text, clean = FMT_SAMPLES[case]
        assert (fmt_problems(text) == []) is clean, fmt_problems(text)


class TestOverridesAreNotVacuous:
    def test_r80_overrides_set_only_what_the_root_leaves_to_the_provider(
        self, root: Any, files: list[TfTestFile]
    ) -> None:
        for file in files:
            blocks = [*file.blocks, *(b for run in file.runs for b in run.blocks)]
            for target, values in overrides(blocks).items():
                address = target.removeprefix("data.")
                block = root.data[address] if target.startswith("data.") else root.resource(address)
                configured = set(block.attributes) | {child.kind for child in block.blocks}
                assert not set(values) & configured, (target, set(values) & configured)

    def test_r80_the_override_check_sees_a_masking_override(
        self, root: Any, tmp_path: Path
    ) -> None:
        path = tmp_path / "x.tftest.hcl"
        path.write_text(
            "override_resource {\n  target = aws_lambda_function.demo\n"
            "  values = {\n    memory_size = 512\n  }\n}\n",
            encoding="utf-8",
        )
        values = overrides(read_file(path))["aws_lambda_function.demo"]
        assert set(values) & set(root.resource("aws_lambda_function.demo").attributes)


class TestEveryRunWouldPass:
    @pytest.mark.parametrize("run_id", RUN_IDS)
    def test_r80_each_run_holds_against_the_root(
        self, root: Any, files: list[TfTestFile], run_id: str
    ) -> None:
        file, run = next(
            (f, r) for f, r in all_runs(files) if f"{f.path.name}::{r.labels[0]}" == run_id
        )
        variables = run_variables(file, run)
        assert failing_validations(root, variables) == expected_failures(run)
        if expected_failures(run):
            assert run.children("assert") == [], "a negative run asserts nothing"
            assert command_of(run) == "plan"
            return
        evaluator = run_evaluator(root, file, run, Reads())
        for check in run.children("assert"):
            try:
                result = evaluator.evaluate(check.attributes["condition"])
            except Unresolved as error:  # pragma: no cover - reported, not expected
                raise AssertionError(f"reads a value only the mock knows: {error}") from None
            message = evaluate(check.attributes["error_message"])
            assert result is True, message

    @pytest.mark.parametrize(
        ("label", "variable", "given"), R80_A_NEGATIVES, ids=[n[0] for n in R80_A_NEGATIVES]
    )
    def test_r80_the_negative_runs_cover_r80_a(
        self,
        files: list[TfTestFile],
        label: str,
        variable: str,
        given: Callable[[Mapping[str, Any]], bool],
    ) -> None:
        assert any(
            expected_failures(run) == {variable} and given(run_variables(file, run))
            for file, run in all_runs(files)
        ), label

    def test_r80_there_is_a_positive_control_among_the_plan_runs(
        self, files: list[TfTestFile]
    ) -> None:
        controls = [
            run
            for _, run in all_runs(files)
            if command_of(run) == "plan" and not expected_failures(run)
        ]
        assert controls

    def test_r80_the_runs_read_what_r80_a_lists_and_relied_on_is_exact(
        self, root: Any, files: list[TfTestFile]
    ) -> None:
        reads = Reads()
        for file, run in all_runs(files):
            if expected_failures(run):
                continue
            evaluator = run_evaluator(root, file, run, reads)
            for check in run.children("assert"):
                evaluator.evaluate(check.attributes["condition"])
        assert reads.paths >= R80_A_READS, sorted(R80_A_READS - reads.paths)
        assert reads.paths == set(RELIED_ON), (
            sorted(reads.paths - set(RELIED_ON)),
            sorted(set(RELIED_ON) - reads.paths),
        )


MUTATIONS = [
    ("  memory_size = 512\n", "  memory_size = 256\n"),
    ('  authorization_type = "AWS_IAM"\n', '  authorization_type = "NONE"\n'),
    (
        "    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_disabled.id\n",
        "    cache_policy_id            = data.aws_cloudfront_cache_policy.caching_optimized.id\n",
    ),
    ("var.demo_enabled ? var.reserved_concurrency : 0", "var.reserved_concurrency"),
    (
        '    allowed_methods            = ["GET", "HEAD"]\n',
        '    allowed_methods            = ["GET", "HEAD", "POST"]\n',
    ),
]


class TestTheRunsHaveTeeth:
    @pytest.mark.parametrize(("old", "new"), MUTATIONS, ids=[m[1].strip()[:40] for m in MUTATIONS])
    def test_r80_a_changed_root_fails_some_run(
        self, files: list[TfTestFile], tmp_path: Path, old: str, new: str
    ) -> None:
        copy = tmp_path / "demo"
        copy.mkdir()
        for path in DEMO.glob("*.tf"):
            (copy / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        main = copy / "main.tf"
        text = main.read_text(encoding="utf-8")
        assert old in text
        main.write_text(text.replace(old, new, 1), encoding="utf-8")
        mutated = read_root(copy)
        failed = []
        for file, run in all_runs(files):
            if expected_failures(run):
                continue
            evaluator = run_evaluator(mutated, file, run, Reads())
            for check in run.children("assert"):
                if evaluator.evaluate(check.attributes["condition"]) is not True:
                    failed.append(run.labels[0])
        assert failed
