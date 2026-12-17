"""Render each scenario's Terraform skeleton to disk for the CI check (R30).

Test-support, not product code: the non-blocking CI job runs this and then
``terraform fmt -check`` and ``terraform validate`` over the output.

    python -m tests.evals.render_skeletons <output-dir>

Each scenario becomes ``<output-dir>/<scenario>/terraform/{versions,variables,
main}.tf``, rendered from the same fixture-driven session the offline evals use.

The four narrative scenarios are not sufficient coverage on their own: R30
scopes ``terraform validate`` to "the fixture-rendered skeletons", which makes
this set load-bearing, and BUG-6 (``count.index`` without ``count``) hid in the
gap because every scenario happens to use ``count: 2``. A synthetic
``coverage`` skeleton is therefore rendered alongside them, exercising every
component kind and both the ``count == 1`` and ``count > 1`` branches (S19).
"""

from __future__ import annotations

import sys
from pathlib import Path

from draftsmith.core.models import ComponentKind, FinalDesign
from draftsmith.deliverables.terraform import render_skeleton
from tests.evals.harness import SCENARIO_NAMES, default_source, run_scenario

#: The synthetic skeleton's name under the output directory.
COVERAGE_NAME = "coverage"

_PILLAR = {"notes": "Reviewed.", "risks": []}

#: One component per kind. The counted kinds appear twice — once at the model
#: default count of 1 and once above it — so the CI validate job exercises both
#: branches of every ``count``-bearing template (S19, BUG-6).
_COVERAGE_COMPONENTS: tuple[dict[str, object], ...] = (
    {"kind": "ec2_instance", "name": "single instance", "instance_type": "t3.micro"},
    {"kind": "ec2_instance", "name": "fleet", "instance_type": "t3.micro", "count": 3},
    {"kind": "ebs_volume", "name": "single volume", "volume_type": "gp3", "size_gb": 20},
    {"kind": "ebs_volume", "name": "volume set", "volume_type": "gp2", "size_gb": 100,
     "count": 2},
    {"kind": "nat_gateway", "name": "single nat"},
    {"kind": "nat_gateway", "name": "nat pair", "count": 2},
    {"kind": "rds_instance", "name": "database", "engine": "postgres",
     "instance_class": "db.t3.medium", "multi_az": True, "storage_type": "gp2",
     "allocated_storage_gb": 100},
    {"kind": "load_balancer", "name": "edge", "lb_type": "application"},
    {"kind": "lambda_function", "name": "worker", "memory_mb": 512,
     "est_invocations_per_month": 1_000_000, "avg_duration_ms": 120},
    {"kind": "dynamodb_table", "name": "sessions", "est_reads_per_month": 1_000_000,
     "est_writes_per_month": 500_000, "est_storage_gb": 5},
    {"kind": "s3_bucket", "name": "assets", "est_storage_gb": 100},
    {"kind": "sqs_queue", "name": "jobs", "queue_type": "fifo",
     "est_requests_per_month": 1_000_000},
    {"kind": "other", "name": "monitoring stack", "description": "CloudWatch dashboards."},
)


def coverage_design() -> FinalDesign:
    """A synthetic design covering every kind and both ``count`` branches."""
    design = FinalDesign.model_validate(
        {
            "title": "Coverage skeleton",
            "overview": "Synthetic design that exercises every template branch.",
            "region": "us-east-1",
            "components": [
                {"summary": "Rendered for the CI terraform check.", **component}
                for component in _COVERAGE_COMPONENTS
            ],
            "well_architected": {
                "operational_excellence": _PILLAR,
                "security": _PILLAR,
                "reliability": _PILLAR,
                "performance_efficiency": _PILLAR,
                "cost_optimization": _PILLAR,
            },
        }
    )
    assert {c.kind for c in design.components} == set(ComponentKind)
    return design


def render_all(output_dir: Path) -> list[Path]:
    """Render every scenario's skeleton; return the directories written."""
    source = default_source()
    written: list[Path] = []
    designs = [(name, run_scenario(name, source).design) for name in SCENARIO_NAMES]
    designs.append((COVERAGE_NAME, coverage_design()))
    for name, design in designs:
        target = output_dir / name
        for entry, text in render_skeleton(design).items():
            path = target / entry
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        written.append(target / "terraform")
    return written


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -m tests.evals.render_skeletons <output-dir>", file=sys.stderr)
        return 2
    for directory in render_all(Path(argv[1])):
        print(directory)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
