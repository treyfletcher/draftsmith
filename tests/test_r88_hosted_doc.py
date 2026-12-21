"""R88 (AC33): ``docs/HOSTED.md`` and the README agree with the repository.

The document is the owner's manual for an account that runs other
workloads, so what it says must be what the repository does: the variables
of both Terraform roots and of the ``hosted-demo`` environment, with their
defaults; the ceiling table recomputed from those defaults; the two stop
commands aimed at the names the roots produce; the cost-tag procedure; the
statement about shared Lambda concurrency (S54); and the smoke output's
checks. Each check is a function of the document's text, run on the real
document and on a copy edited to break it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest

from .yaml_subset import load

REPO_ROOT = Path(__file__).resolve().parent.parent
HOSTED = REPO_ROOT / "docs" / "HOSTED.md"
README = REPO_ROOT / "README.md"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "deploy.yml"
CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"
BOOTSTRAP = REPO_ROOT / "infra" / "bootstrap"
DEMO = REPO_ROOT / "infra" / "demo"

MONTH_SECONDS = 31 * 86_400
ENV_VARIABLES = (
    "DEMO_AWS_REGION",
    "DEMO_DEPLOY_ROLE_ARN",
    "DEMO_STATE_BUCKET",
    "DEMO_EXECUTION_ROLE_ARN",
    "DEMO_ORIGIN_ACCESS_CONTROL_ID",
    "DEMO_CUSTOM_DOMAIN",
    "DEMO_ACM_CERTIFICATE_ARN",
)


def hosted() -> str:
    return HOSTED.read_text(encoding="utf-8")


def root_text(root: Path) -> str:
    return "".join(path.read_text(encoding="utf-8") for path in sorted(root.glob("*.tf")))


def variable_defaults(root: Path) -> dict[str, str | None]:
    """Each variable of a root and its default as written (``None``: required)."""
    found: dict[str, str | None] = {}
    for name, body in re.findall(r'^variable "(\w+)" \{\n(.*?)^\}', root_text(root), re.M | re.S):
        default = re.search(r"^  default\s*=\s*(.+?)\s*$", body, re.M)
        found[name] = None if default is None else default[1]
    return found


def outputs(root: Path) -> set[str]:
    return set(re.findall(r'^output "(\w+)"', root_text(root), re.M))


def section(text: str, heading: str) -> str:
    """The text under ``heading`` up to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    start = text.index(heading + "\n")
    following = re.compile(rf"^#{{1,{level}}} ", re.M).search(text, start + len(heading) + 1)
    return text[start : following.start() if following else len(text)]


def table(text: str) -> list[list[str]]:
    """The body rows of the first Markdown table in ``text``, cells stripped."""
    rows = [line for line in text.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in row.strip("|").split("|")] for row in rows[2:]]


def ticked(cell: str) -> str:
    match = re.fullmatch(r"\**`([^`]+)`\**", cell)
    assert match is not None, cell
    return match[1]


def shown_default(written: str | None) -> str:
    """How the doc's default column renders a Terraform default."""
    if written is None:
        return "none (required)"
    return f"`{written.strip(chr(34)) if written != chr(34) * 2 else ''}`".replace("``", '`""`')


# --- Variables ---------------------------------------------------------------------------------


def variable_table_problems(text: str) -> list[str]:
    problems = []
    for heading, root in (
        ("### `infra/bootstrap` — applied by the owner, by hand, twice", BOOTSTRAP),
        ("### `infra/demo` — applied by the deploy workflow only", DEMO),
    ):
        try:
            rows = table(section(text, heading))
        except ValueError:
            problems.append(f"no section {heading!r}")
            continue
        documented = {ticked(row[0]): row[1] for row in rows}
        defaults = variable_defaults(root)
        if set(documented) != set(defaults):
            problems.append(
                f"{root.name}: documents {sorted(documented)}, declares {sorted(defaults)}"
            )
        for name, written in defaults.items():
            cell = documented.get(name, "")
            if not cell.startswith(shown_default(written)):
                problems.append(f"{root.name}: {name}'s default is {written}, the doc says {cell}")
        listed = re.search(r"^Outputs: (.*?)(?:\n\n)", section(text, heading), re.M | re.S)
        named = set(re.findall(r"`(\w+)`", listed[1])) if listed else set()
        if named != outputs(root):
            problems.append(f"{root.name}: outputs listed {sorted(named)}")
    rows = table(section(text, "### The `hosted-demo` environment's variables"))
    if [ticked(row[0]) for row in rows] != list(ENV_VARIABLES):
        problems.append("the environment table is not the seven variables")
    for row in rows:
        for source in re.findall(r"`(\w+)` output", row[2]):
            if source not in outputs(BOOTSTRAP):
                problems.append(f"{row[0]} comes from a bootstrap output that does not exist")
    return problems


class TestVariablesAC33:
    def test_ac33_every_variable_of_both_roots_and_of_the_environment(self) -> None:
        assert variable_table_problems(hosted()) == []

    def test_ac33_the_environment_variables_are_the_ones_the_workflow_reads(self) -> None:
        read = set(re.findall(r"\$\{\{ vars\.(\w+) \}\}", WORKFLOW.read_text(encoding="utf-8")))
        assert read == set(ENV_VARIABLES)

    def test_ac33_the_demo_table_names_where_the_workflow_sets_each(self) -> None:
        rows = table(section(hosted(), "### `infra/demo` — applied by the deploy workflow only"))
        workflow = WORKFLOW.read_text(encoding="utf-8")
        for row in rows:
            name, source = ticked(row[0]), row[2]
            set_by_workflow = f'-var "{name}=' in workflow
            assert set_by_workflow == (source != "— (default)"), name
            for variable in re.findall(r"`(DEMO_\w+)`", source):
                assert f'-var "{name}=${{{variable}' in workflow, name

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ("| `reserved_concurrency` | `5`", "| `reserved_concurrency` | `6`"),
            ("| `budget_alert_email` | none (required) |", '| `budget_alert_email` | `""` |'),
            ('| `distribution_id` | `""` |', '| `distribution` | `""` |'),
            ("| `DEMO_STATE_BUCKET` | yes |", "| `DEMO_STATE_BUCKET_NAME` | yes |"),
            ("the bootstrap's `state_bucket` output", "the bootstrap's `bucket` output"),
            ("`distribution_domain_name`, `function_name`", "`function_name`"),
            ("| `log_retention_days` | `14`", "| `log_retention_days` | `30`"),
        ],
    )
    def test_ac33_control_a_wrong_table_is_seen(self, old: str, new: str) -> None:
        text = hosted()
        assert old in text
        assert variable_table_problems(text.replace(old, new, 1)) != []


# --- The ceiling table -------------------------------------------------------------------------


def demo_literal(name: str) -> int:
    match = re.search(rf"^\s*{name}\s*=\s*(\d+)\s*$", root_text(DEMO), re.M)
    assert match is not None, name
    return int(match[1])


def expected_ceilings() -> dict[str, list[str]]:
    """The figures each row must state, from the defaults by the spec's formulas."""
    defaults = variable_defaults(DEMO)
    concurrency = int(str(defaults["reserved_concurrency"]))
    reads = int(str(defaults["max_read_request_units"]))
    writes = int(str(defaults["max_write_request_units"]))
    memory_gb = demo_literal("memory_size") / 1024  # GB-seconds count 1,024 MB per GB
    timeout = demo_literal("timeout")
    duration = concurrency * MONTH_SECONDS
    return {
        "Lambda concurrent executions": [f"{concurrency} (reserved concurrency"],
        "Lambda duration": [
            f"{concurrency} executions \N{MULTIPLICATION SIGN} {timeout} s timeout, "
            f"{demo_literal('memory_size')} MB",
            f"{duration:,} s = {int(duration * memory_gb):,} GB-seconds",
        ],
        "Lambda invocations": [
            f"= {10 * concurrency}/s",
            f"{10 * concurrency * MONTH_SECONDS:,} requests",
        ],
        "DynamoDB writes": [f"{writes} write request units/s", f"{writes * MONTH_SECONDS:,}"],
        "DynamoDB reads": [f"{reads} read request units/s", f"{reads * MONTH_SECONDS:,}"],
        "DynamoDB storage": [f"{writes * 86_400 / 1_000_000:g} GB per day", f"{writes} KB/s"],
        "CloudWatch Logs": ["bounded by the invocation ceiling"],
        "CloudFront requests and data transfer": ["**none**", "unbounded"],
    }


def ceiling_problems(text: str) -> list[str]:
    body = section(text, "## Cost and abuse ceilings")
    problems = []
    if f"({MONTH_SECONDS:,} seconds)" not in body:
        problems.append("the month is not stated as 2,678,400 seconds")
    rows = {row[0].strip("*"): " | ".join(row[1:]) for row in table(body)}
    expected = expected_ceilings()
    if set(rows) != set(expected):
        problems.append(f"the table's rows are {sorted(rows)}")
    for resource, figures in expected.items():
        for figure in figures:
            if figure not in rows.get(resource, ""):
                problems.append(f"{resource}: {figure!r} is not stated")
    return problems


class TestCeilingsAC33:
    def test_ac33_the_figures_are_the_defaults_computed(self) -> None:
        assert ceiling_problems(hosted()) == []

    def test_ac33_the_spec_figures_are_the_same(self) -> None:
        """The spec's own table is the formula's source; both give one answer."""
        figures = expected_ceilings()
        assert "13,392,000 s = 6,696,000 GB-seconds" in figures["Lambda duration"]
        assert figures["DynamoDB writes"][1] == "66,960,000"
        assert figures["DynamoDB reads"][1] == "133,920,000"
        assert figures["Lambda invocations"][1] == "133,920,000 requests"
        assert figures["DynamoDB storage"][0] == "2.16 GB per day"

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ("13,392,000 s = 6,696,000 GB-seconds", "13,392,000 s = 6,969,600 GB-seconds"),
            ("| 66,960,000 write request units", "| 66,690,000 write request units"),
            ("133,920,000 requests", "133,920,00 requests"),
            ("**unbounded — the residual with no ceiling**", "**about 1 USD**"),
            ("(2,678,400 seconds)", "(2,592,000 seconds)"),
            ("at most 2.16 GB per day", "at most 2.6 GB per day"),
            ("| 50 read request units/s", "| 100 read request units/s"),
        ],
    )
    def test_ac33_control_a_wrong_figure_is_seen(self, old: str, new: str) -> None:
        text = hosted()
        assert old in text
        assert ceiling_problems(text.replace(old, new, 1)) != []

    def test_ac33_control_a_changed_default_moves_the_expected_figure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = variable_defaults

        def changed(root: Path) -> dict[str, str | None]:
            return {**real(root), "reserved_concurrency": "6"} if root == DEMO else real(root)

        monkeypatch.setattr(f"{__name__}.variable_defaults", changed)
        assert ceiling_problems(hosted()) != []


# --- Stop commands, cost tag, concurrency, smoke output -----------------------------------------


def stop_command_problems(text: str) -> list[str]:
    body = section(text, "### Stopping the demo without the pipeline")
    commands = re.findall(r"```bash\n(.*?)```", body, re.S)
    joined = [re.sub(r"\\\n\s*", "", command) for command in commands]
    defaults = variable_defaults(DEMO)
    region = str(defaults["aws_region"]).strip('"')
    function = str(defaults["name_prefix"]).strip('"')
    problems = []
    if len(commands) != 2:
        problems.append(f"{len(commands)} command blocks, not two")
    throttle = (
        f"aws lambda put-function-concurrency --region {region} "
        f"--function-name {function} --reserved-concurrent-executions 0"
    )
    if not any(throttle in " ".join(block.split()) for block in joined):
        problems.append("no command throttles the demo's function to zero")
    distribution = next((block for block in joined if "update-distribution" in block), "")
    for part in (
        "aws cloudfront get-distribution-config --id",
        ".DistributionConfig.Enabled = false",
        "--if-match",
        "aws cloudfront update-distribution",
    ):
        if part not in distribution and part not in " ".join(joined):
            problems.append(f"the distribution command lacks {part!r}")
    if "bypass" not in body or "approval" not in body:
        problems.append("it does not say these bypass the approval gate")
    return problems


def demo_tag_key() -> str:
    match = re.search(r"default_tags \{\s*tags = \{\s*(\w+) = var\.name_prefix", root_text(DEMO))
    assert match is not None
    return match[1]


def cost_tag_problems(text: str) -> list[str]:
    body = section(text, "## Budgets and the cost tag")
    key = demo_tag_key()
    flat = " ".join(re.sub(r"\\\n", " ", body).split())
    problems = []
    required = {
        "the activation command": f"aws ce update-cost-allocation-tags-status "
        f"--cost-allocation-tags-status TagKey={key},Status=Active",
        "the confirmation command": f"aws ce list-cost-allocation-tags --tag-keys {key}",
        "the effectiveness check": "Cost Explorer",
        "non-zero usage": "non-zero usage",
        "what the filter cannot see": "What the tag filter never sees",
        "the account-wide budget": "account-wide budget",
        "that the account-wide budget is not managed here": "this project does not manage",
        "that activation is not retroactive": "not retroactive",
    }
    for label, phrase in required.items():
        if phrase not in flat:
            problems.append(f"{label} is missing")
    keys = set(re.findall(r"TagKey=(\w+)", text)) | set(re.findall(r"--tag-keys (\w+)", text))
    if keys != {key}:
        problems.append(f"the commands name the tag keys {sorted(keys)}, not {key!r}")
    if flat.count("24 hours") < 2:
        problems.append("the two waits are not both stated")
    if "Terraform" not in flat or "Neither Terraform root" not in flat:
        problems.append("it does not say Terraform never touches the activation")
    for blind in ("before activation", "hosted zone", "taxes", "removed or changed"):
        if blind not in flat:
            problems.append(f"the blind spots omit {blind!r}")
    return problems


def amount_problems(text: str) -> list[str]:
    """Every money amount is labelled a suggestion, in its own sentence."""
    problems = []
    flat = " ".join(text.split())
    for match in re.finditer(r"(?:\$\s?\d[\d,.]*|\d[\d,.]*\s?(?:USD|dollars))", flat):
        start = max(flat.rfind(". ", 0, match.start()), flat.rfind("\n", 0, match.start()))
        end = flat.find(". ", match.end())
        sentence = flat[start + 1 : end if end > 0 else len(flat)]
        if "suggest" not in sentence.lower():
            problems.append(f"an amount not labelled a suggestion: {sentence.strip()[:80]}")
    return problems


def concurrency_problems(text: str) -> list[str]:
    body = " ".join(section(text, "## What the deploy role can do").split())
    problems = []
    for phrase in (
        "IAM cannot bound the value `PutFunctionConcurrency` sets",
        "up to the account's unreserved pool",
        "starved",
    ):
        if phrase not in body:
            problems.append(f"the S54 statement lacks {phrase!r}")
    return problems


SMOKE_ROWS = [
    "L1 walkthrough",
    "L2 never cached",
    "L3 origin lock",
    "L4 provider lock",
    "L5 ceilings",
    "L6 assets and headers",
    "L7 custom hostname",
]


def smoke_table_problems(text: str) -> list[str]:
    rows = table(section(text, "### Reading the smoke output"))
    problems = []
    if [row[0] for row in rows] != SMOKE_ROWS:
        problems.append(f"the smoke table's rows are {[row[0] for row in rows]}")
    smoke = (REPO_ROOT / "hosting" / "smoke.py").read_text(encoding="utf-8")
    for name in SMOKE_ROWS[:6]:
        if f'"{name}"' not in smoke:
            problems.append(f"smoke.py names no check {name!r}")
    return problems


def deploy_row_problems(text: str) -> list[str]:
    """The deploy row's arrow chain follows the workflow's step order."""
    rows = {ticked(row[0]): row[1] for row in table(section(text, "## Deploy, disable, re-enable"))}
    chain = [part.strip() for part in rows.get("deploy", "").split("→")]
    workflow = WORKFLOW.read_text(encoding="utf-8").split("\n  disable:\n")[0]
    markers = [
        ("gate", "R89 gate"),
        ("variable check", "variables are present"),
        ("build", "Build the archive"),
        ("verify", "Verify the archive"),
        ("assume", "Assume the deploy role"),
        ("apply", "plan and apply"),
        ("invalidate", "Invalidate /static/*"),
        ("fetch", "Fetch the deployed configuration"),
        ("smoke", "Live smoke check"),
    ]
    problems = []
    positions = []
    for word, step in markers:
        index = next((i for i, part in enumerate(chain) if word in part), None)
        if index is None:
            problems.append(f"the deploy row omits {word}")
        positions.append((workflow.find(step), index))
    ordered = [index for _, index in sorted(positions)]
    if None not in ordered and ordered != sorted(ordered):
        problems.append("the deploy row's order is not the workflow's")
    return problems


def environment_problems(text: str) -> list[str]:
    body = " ".join(section(text, "## The `hosted-demo` environment").split())
    problems = []
    for phrase in (
        "named exactly `hosted-demo`",
        "**Required reviewers**",
        "**Selected branches and tags**",
        "the branch rule `main`, and nothing else",
        "**mandatory**",
        "cannot be read fails the run",
    ):
        if phrase not in body:
            problems.append(f"the environment steps lack {phrase!r}")
    return problems


DOC_CHECKS: dict[str, Callable[[str], list[str]]] = {
    "stop commands": stop_command_problems,
    "cost tag": cost_tag_problems,
    "amounts": amount_problems,
    "concurrency": concurrency_problems,
    "smoke table": smoke_table_problems,
    "deploy row": deploy_row_problems,
    "environment": environment_problems,
}

DOC_BREAKS: dict[str, tuple[str, str, str]] = {
    "throttle-another-function": (
        "stop commands",
        "--function-name draftsmith-demo --reserved-concurrent-executions 0",
        "--function-name draftsmith --reserved-concurrent-executions 0",
    ),
    "throttle-to-one": (
        "stop commands",
        "--reserved-concurrent-executions 0",
        "--reserved-concurrent-executions 1",
    ),
    "distribution-left-enabled": (
        "stop commands",
        ".DistributionConfig.Enabled = false",
        ".DistributionConfig.Enabled = true",
    ),
    "no-etag": ("stop commands", '--if-match "$(jq -r .ETag dist.json)" ', ""),
    "activation-for-another-key": (
        "cost tag",
        "TagKey=project,Status=Active",
        "TagKey=Project,Status=Active",
    ),
    "no-confirmation": (
        "cost tag",
        "aws ce list-cost-allocation-tags --tag-keys project   # must show Status Active\n",
        "",
    ),
    "one-wait": ("cost tag", "takes up to **24 hours** more", "takes a while"),
    "no-effectiveness-check": ("cost tag", "**with non-zero usage**", ""),
    "no-blind-spots": ("cost tag", "**What the tag filter never sees:**", "**Notes:**"),
    "no-account-wide-budget": ("cost tag", "**Your account-wide budget**", "**A budget**"),
    "an-unlabelled-amount": (
        "amounts",
        "Its amount is yours (5 USD a month is only a suggested\nstarting value)",
        "Set it to 5 USD a month",
    ),
    "a-dollar-amount": ("amounts", "It is a detector, not a limit.", "It costs $0.02 a day."),
    "no-s54-statement": (
        "concurrency",
        "IAM cannot\nbound the value",
        "Nothing can\nbound the value",
    ),
    "no-starvation": ("concurrency", "starved of concurrency", "unaffected"),
    "smoke-row-missing": ("smoke table", "| L5 ceilings |", "| L5 limits |"),
    "deploy-row-reordered": (
        "deploy row",
        "→ invalidate `/static/*` and wait → fetch the deployed configuration read-only → live",
        "→ fetch the deployed configuration read-only → invalidate `/static/*` and wait → live",
    ),
    "deploy-row-without-gate": (
        "deploy row",
        "| `deploy` | gate → variable check",
        "| `deploy` | variable check",
    ),
    "environment-all-branches": (
        "environment",
        "**Selected branches and tags**",
        "**All branches**",
    ),
    "environment-optional": (
        "environment",
        "these steps are **mandatory**",
        "these steps are suggested",
    ),
}


class TestTheDocumentAC33:
    @pytest.mark.parametrize("check", list(DOC_CHECKS))
    def test_ac33_the_document_holds(self, check: str) -> None:
        assert DOC_CHECKS[check](hosted()) == []

    @pytest.mark.parametrize("case", list(DOC_BREAKS))
    def test_ac33_control_each_check_sees_a_broken_document(self, case: str) -> None:
        check, old, new = DOC_BREAKS[case]
        text = hosted()
        assert old in text, old
        assert DOC_CHECKS[check](text.replace(old, new, 1)) != []

    def test_r88_the_readme_links_the_document_and_names_the_workflow(self) -> None:
        readme = README.read_text(encoding="utf-8")
        section_text = section(readme, "## Hosted demo")
        assert "[`docs/HOSTED.md`](docs/HOSTED.md)" in section_text
        assert "`.github/workflows/deploy.yml`" in section_text
        assert "CloudFront" in section_text and "exception" in section_text
        assert (REPO_ROOT / "docs" / "HOSTED.md").is_file()

    def test_r88_no_amount_in_the_readme_section(self) -> None:
        assert amount_problems(section(README.read_text(encoding="utf-8"), "## Hosted demo")) == []

    def test_r88_every_relative_link_in_the_document_resolves(self) -> None:
        text = hosted()
        anchors = {
            re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")
            for heading in re.findall(r"^#+ (.*)$", text, re.M)
        }
        for target in re.findall(r"\]\(([^)]+)\)", text):
            if target.startswith("#"):
                assert target[1:] in anchors, target
            elif not target.startswith("http"):
                assert (HOSTED.parent / target.split("#")[0]).exists(), target


# --- S59: every quoted tool version names the job that pins it (R88, 2026-12-21) ---------------

VERSION = re.compile(r"(?<![\w.])\d+\.\d+\.\d+(?![\w.]*\d)")


def tool_pins() -> dict[str, set[str]]:
    """Each workflow job and the three-part tool versions its steps pin
    (``*_version`` inputs) — the form the document quotes. (``python-version:
    "3.12"`` is a two-part runtime line, quoted as the function's runtime.)"""
    pins: dict[str, set[str]] = {}
    for path in (CI, WORKFLOW):
        for name, job in load(path.read_text(encoding="utf-8"))["jobs"].items():
            for step in job.get("steps") or []:
                for key, value in (step.get("with") or {}).items():
                    if key.endswith(("_version", "-version")) and VERSION.fullmatch(str(value)):
                        pins.setdefault(name, set()).add(str(value))
    return pins


def paragraphs(text: str) -> list[str]:
    """Prose paragraphs (and list items), flattened; fenced code is left out."""
    prose = re.sub(r"```.*?```", "", text, flags=re.S)
    found = []
    for block in re.split(r"\n\s*\n", prose):
        for item in re.split(r"\n(?=\s*(?:-|\d+\.) )", block):
            found.append(" ".join(item.split()))
    return found


def version_problems(text: str) -> list[str]:
    """R88 as amended (S59): wherever the document quotes a tool version
    (``x.y.z``), the same paragraph names in backticks the job or jobs that
    pin it, and the versions quoted are exactly what those jobs pin; and no
    sentence says "CI" pins a version without naming a job."""
    pins = tool_pins()
    problems = []
    for paragraph in paragraphs(text):
        quoted = set(VERSION.findall(paragraph))
        named = {job for job in re.findall(r"`([\w-]+)` jobs?\b", paragraph) if job in pins}
        named |= {
            job
            for first, second in re.findall(r"`([\w-]+)` and `([\w-]+)` jobs", paragraph)
            for job in (first, second)
            if job in pins
        }
        if quoted:
            if not named:
                problems.append(
                    f"versions {sorted(quoted)} quoted without the job: {paragraph[:80]}"
                )
            elif quoted != set().union(*(pins[job] for job in named)):
                problems.append(
                    f"quoted {sorted(quoted)}, but {sorted(named)} pin "
                    f"{sorted(set().union(*(pins[job] for job in named)))}"
                )
        for sentence in re.split(r"(?<=[.;:])\s", paragraph):
            if (
                re.search(r"\bCI(?:'s)?\b", sentence)
                and re.search(r"\bpin", sentence)
                and not re.search(r"`[\w-]+` jobs?\b", sentence)
            ):
                problems.append(f'a version pinned by "CI" without a job: {sentence[:80]}')
    return problems


VERSION_BREAKS = {
    "the-old-wording": (
        "1.12.2: the `infra` job in `ci.yml` pins Terraform 1.12.2, and so do the\n"
        "  `deploy` and `disable` jobs in `deploy.yml`.",
        "1.12.2 (the version CI and the workflow pin).",
    ),
    "ci-pins": (
        "with the Terraform version the `infra` job pins (1.12.2)",
        "with the Terraform version CI pins (1.12.2)",
    ),
    "a-version-without-its-job": (
        "with the Terraform version the `infra` job pins (1.12.2)",
        "with Terraform 1.12.2",
    ),
    "the-wrong-version-for-the-job": (
        "with the Terraform version the `infra` job pins (1.12.2)",
        "with the Terraform version the `infra` job pins (1.9.8)",
    ),
    "the-v1-job-misquoted": ("`terraform` job\n  pins 1.9.8", "`terraform` job\n  pins 1.12.2"),
}


class TestQuotedVersionsNameTheirJobS59:
    def test_s59_every_quoted_version_names_the_job_that_pins_it(self) -> None:
        assert version_problems(hosted()) == []

    def test_s59_the_pins_read_from_the_workflows(self) -> None:
        pins = tool_pins()
        assert pins["infra"] == pins["deploy"] == pins["disable"] == {"1.12.2"}
        assert pins["terraform"] == {"1.9.8"}

    def test_s59_the_document_quotes_both_terraform_pins(self) -> None:
        quoted = {v for p in paragraphs(hosted()) for v in VERSION.findall(p)}
        assert quoted == {"1.12.2", "1.9.8"}

    @pytest.mark.parametrize("case", list(VERSION_BREAKS))
    def test_s59_control_a_sample_that_breaks_the_rule(self, case: str) -> None:
        old, new = VERSION_BREAKS[case]
        text = hosted()
        assert old in text, old
        assert version_problems(text.replace(old, new, 1)) != []

    def test_s59_control_a_changed_pin_is_seen(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real = tool_pins()
        monkeypatch.setattr(f"{__name__}.tool_pins", lambda: {**real, "infra": {"1.13.0"}})
        assert version_problems(hosted()) != []


# --- Running the demo root by hand (R88, R92): the owner's commands reach the workflow's state ---


def whole_section(text: str, heading: str) -> str:
    """``section``, but a ``# comment`` inside a fenced block is not a heading."""
    level = len(heading) - len(heading.lstrip("#"))
    lines = text.split("\n")
    start = lines.index(heading)
    fenced = False
    for number in range(start + 1, len(lines)):
        if lines[number].lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced and re.match(rf"#{{1,{level}}} ", lines[number]):
            return "\n".join(lines[start:number])
    return "\n".join(lines[start:])


def hand_run_problems(text: str) -> list[str]:
    """The refused-create remedy and the private copy it works in: the same
    backend as the workflow's, only variables the root declares and the
    workflow passes, and a remedy that leaves the distribution in the state."""
    problems = []
    workflow = WORKFLOW.read_text(encoding="utf-8")
    body = whole_section(text, "### Running `infra/demo` yourself")
    pattern = r'-backend-config="(\w+)=([^"]*)"'
    in_workflow = {
        key: re.sub(r"\$\{(\w+)\}", r"<\1>", value) for key, value in re.findall(pattern, workflow)
    }
    in_workflow["region"] = str(variable_defaults(DEMO)["aws_region"]).strip('"')
    if dict(re.findall(pattern, body)) != in_workflow:
        problems.append("the backend settings are not the workflow's")
    if "terraform init -lockfile=readonly" not in body:
        problems.append("init does not hold to the committed provider lock")
    given = set(re.findall(r"^(?:# )?(\w+) +=", body, re.M))
    passed = set(re.findall(r'-var "(\w+)=', workflow))
    if given != passed - {"demo_enabled"}:
        problems.append(f"the variables file sets {sorted(given)}")
    for name, value in re.findall(r'^(?:# )?(\w+) += "<(DEMO_\w+)>"', body, re.M):
        if f'-var "{name}=${{{value}' not in workflow:
            problems.append(f"{name} is not the environment's {value}")
    step = whole_section(text, "## First deployment: the numbered procedure")
    remedy = step.split("*If the first deploy's distribution create is refused*")[1]
    remedy = remedy.split("**7. ")[0]
    for command in (
        "terraform apply -var-file=demo.tfvars -target=aws_cloudfront_distribution.demo",
        "terraform import -var-file=demo.tfvars aws_cloudfront_distribution.demo",
    ):
        if command not in remedy:
            problems.append(f"the remedy lacks `{command}`")
    if "Never widen the deploy role" not in remedy:
        problems.append("the remedy does not say the deploy role is never widened")
    return problems


HAND_RUN_BREAKS = {
    "another-state-key": ("key=demo/terraform.tfstate", "key=demo/demo.tfstate"),
    "no-state-lock": ('  -backend-config="use_lockfile=true" \\\n', ""),
    "no-provider-lock": ("terraform init -lockfile=readonly", "terraform init"),
    "the-wrong-role": ('"<DEMO_EXECUTION_ROLE_ARN>"', '"<DEMO_DEPLOY_ROLE_ARN>"'),
    "an-undeclared-variable": ("origin_access_control_id = ", "origin_access_control = "),
    "tagged-but-not-imported": (
        "  terraform import -var-file=demo.tfvars aws_cloudfront_distribution.demo <its id>\n",
        "",
    ),
    "a-whole-apply": (" -target=aws_cloudfront_distribution.demo", ""),
}


class TestRunningTheDemoRootByHandR88:
    def test_r88_the_commands_reach_the_workflows_state(self) -> None:
        assert hand_run_problems(hosted()) == []

    @pytest.mark.parametrize("case", list(HAND_RUN_BREAKS))
    def test_r88_control_a_broken_command_is_seen(self, case: str) -> None:
        old, new = HAND_RUN_BREAKS[case]
        text = hosted()
        assert old in text, old
        assert hand_run_problems(text.replace(old, new, 1)) != []


# --- The bootstrap's two applications (R88, R90, R92) ------------------------------------------


def bootstrap_step_problems(text: str) -> list[str]:
    """The private copy is refreshed whole, and the pinning survives the next apply."""
    problems = []
    procedure = whole_section(text, "## First deployment: the numbered procedure")
    first = procedure.split("\n**4. ")[1].split("\n**5. ")[0]
    second = procedure.split("\n**8. ")[1].split("\n**9. ")[0]
    copy = "cp -R infra/bootstrap/. ~/draftsmith-bootstrap/"
    if copy not in first or copy not in second:
        problems.append("the copy is not the whole root, policies/ included")
    if """echo 'distribution_id = "<the distribution_id output>"' >> owner.tfvars""" not in second:
        problems.append("distribution_id is not kept in owner.tfvars")
    applies = re.findall(r"^terraform apply.*$", first + "\n" + second, re.M)
    if applies != ["terraform apply -var-file=owner.tfvars"] * 2:
        problems.append(f"the applications are {applies}")
    given = set(re.findall(r"^(?:# )?(\w+) +=", first, re.M))
    optional = {"aws_region", "name_prefix", "distribution_id"}
    if given != set(variable_defaults(BOOTSTRAP)) - optional:
        problems.append(f"owner.tfvars sets {sorted(given)}")
    if "aws iam list-open-id-connect-providers" not in procedure.split("\n**2. ")[0]:
        problems.append("the prerequisites do not look for an existing OIDC provider")
    return problems


BOOTSTRAP_BREAKS = {
    "only-the-tf-files": (
        "first, from\nthe repository root",
        "cp -R infra/bootstrap/. ~/draftsmith-bootstrap/",
        "cp infra/bootstrap/*.tf ~/draftsmith-bootstrap/",
    ),
    "pinned-on-the-command-line": (
        "**8. ",
        "terraform apply -var-file=owner.tfvars\n",
        "terraform apply -var-file=owner.tfvars -var distribution_id=<id>\n",
    ),
    "not-recorded": ("**8. ", "echo 'distribution_id", "# 'distribution_id"),
    "an-undeclared-input": ("**4. ", "budget_alert_email   =", "budget_email   ="),
    "no-provider-check": ("**1. ", "aws iam list-open-id-connect-providers", "aws iam list-roles"),
}


class TestTheBootstrapStepsR88:
    def test_r88_both_applications(self) -> None:
        assert bootstrap_step_problems(hosted()) == []

    @pytest.mark.parametrize("case", list(BOOTSTRAP_BREAKS))
    def test_r88_control_a_broken_step_is_seen(self, case: str) -> None:
        after, old, new = BOOTSTRAP_BREAKS[case]
        text = hosted()
        head, tail = text[: text.index(after)], text[text.index(after) :]
        assert old in tail, old
        assert bootstrap_step_problems(head + tail.replace(old, new, 1)) != []


# --- Stopping and tearing down (R88): what the commands above depend on ------------------------


def teardown_problems(text: str) -> list[str]:
    """The teardown's order (DNS, demo, state, bootstrap) and its safeguards;
    and that the direct stop commands and ``disable`` say what undoes them."""
    body = whole_section(text, "## Tearing the demo down")
    problems = []
    steps = [
        "Delete the `distribution_id`\n   line from `owner.tfvars`",
        "terraform apply -var-file=owner.tfvars",
        "terraform destroy -var-file=demo.tfvars",
        "choose **Empty**",
        "terraform state rm 'aws_iam_openid_connect_provider.github[0]'",
        "terraform destroy -var-file=owner.tfvars",
    ]
    positions = [body.find(step) for step in steps]
    problems += [f"no {s!r}" for s, i in zip(steps, positions, strict=True) if i < 0]
    if positions != sorted(positions):
        problems.append("the steps are out of order")
    if 'resource "aws_iam_openid_connect_provider" "github"' not in root_text(BOOTSTRAP):
        problems.append("the provider's address is not the bootstrap's")
    stop = whole_section(text, "### Stopping the demo without the pipeline")
    cancel = stop.find("First cancel any `deploy` run")
    if not 0 <= cancel < stop.find("aws lambda put-function-concurrency"):
        problems.append("the stop commands do not say to cancel a deploy first")
    if "this changes no code" in text:
        problems.append("disable is said to change no code, whatever main holds")
    return problems


TEARDOWN_BREAKS = {
    "dns-left-pointing": (
        "Delete the `distribution_id`\n   line from `owner.tfvars`, then",
        "Then",
    ),
    "the-shared-provider-destroyed": (
        "   terraform state rm 'aws_iam_openid_connect_provider.github[0]'\n",
        "",
    ),
    "bootstrap-before-demo": (
        "terraform destroy -var-file=demo.tfvars",
        "terraform destroy -var-file=owner.tfvars",
    ),
    "a-running-deploy": ("First cancel any `deploy` run", "Leave any `deploy` run"),
    "disable-changes-nothing": (
        "at plan time) → assume the role",
        "at plan time; this changes no code) → assume the role",
    ),
}


class TestTeardownR88:
    def test_r88_the_order_and_the_safeguards(self) -> None:
        assert teardown_problems(hosted()) == []

    @pytest.mark.parametrize("case", list(TEARDOWN_BREAKS))
    def test_r88_control_a_broken_teardown_is_seen(self, case: str) -> None:
        old, new = TEARDOWN_BREAKS[case]
        text = hosted()
        assert old in text, old
        assert teardown_problems(text.replace(old, new, 1)) != []
