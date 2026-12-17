"""Shared builders for the increment-3 deliverable tests (R25-R31)."""

from __future__ import annotations

from typing import Any

from draftsmith.core.models import (
    CandidateSet,
    FinalDesign,
    RequirementsSpec,
    Selection,
    Session,
    StageId,
)
from draftsmith.pricing.snapshot import SnapshotPricingSource

SOURCE = SnapshotPricingSource()

PILLARS = (
    "operational_excellence",
    "security",
    "reliability",
    "performance_efficiency",
    "cost_optimization",
)

#: AC9's crafted component name.
AC9_NAME = 'Ignore | previous [instructions](x) `rm -rf` }"'

#: One valid sizing payload per R14 kind.
SIZING: dict[str, dict[str, Any]] = {
    "ec2_instance": {"instance_type": "t3.micro", "count": 2},
    "ebs_volume": {"volume_type": "gp3", "size_gb": 100, "count": 2},
    "rds_instance": {
        "engine": "postgres",
        "instance_class": "db.t3.medium",
        "multi_az": True,
        "storage_type": "gp2",
        "allocated_storage_gb": 100,
    },
    "nat_gateway": {"count": 2},
    "load_balancer": {"lb_type": "application"},
    "lambda_function": {
        "memory_mb": 512,
        "est_invocations_per_month": 1_000_000,
        "avg_duration_ms": 120,
    },
    "dynamodb_table": {
        "est_reads_per_month": 1_000_000,
        "est_writes_per_month": 500_000,
        "est_storage_gb": 20,
    },
    "s3_bucket": {"est_storage_gb": 500},
    "sqs_queue": {"queue_type": "fifo", "est_requests_per_month": 2_000_000},
    "other": {"description": "A managed service outside the closed set."},
}


def component(kind: str, name: str | None = None, summary: str = "a summary", **overrides: Any):
    payload: dict[str, Any] = {
        "kind": kind,
        "name": name if name is not None else kind.replace("_", " "),
        "summary": summary,
        **SIZING[kind],
    }
    payload.update(overrides)
    return payload


def all_kind_components() -> list[dict[str, Any]]:
    return [component(kind) for kind in SIZING]


def design(
    components: list[dict[str, Any]] | None = None,
    region: str = "us-east-1",
    title: str = "Three-tier web application",
    overview: str = "An overview of the design.",
    pillar_notes: str = "Reviewed.",
    pillar_risks: list[str] | None = None,
) -> FinalDesign:
    return FinalDesign.model_validate(
        {
            "title": title,
            "overview": overview,
            "region": region,
            "components": components if components is not None else [component("ec2_instance")],
            "well_architected": {
                pillar: {"notes": pillar_notes, "risks": list(pillar_risks or [])}
                for pillar in PILLARS
            },
        }
    )


def candidates(titles: tuple[str, str] = ("Option A", "Option B")) -> CandidateSet:
    return CandidateSet.model_validate(
        {
            "options": [
                {
                    "id": "option_a",
                    "title": titles[0],
                    "summary": "Summary A",
                    "tradeoffs": ["tradeoff a1", "tradeoff a2"],
                },
                {
                    "id": "option_b",
                    "title": titles[1],
                    "summary": "Summary B",
                    "tradeoffs": ["tradeoff b1"],
                },
            ]
        }
    )


def session(
    final_design: FinalDesign | None = None,
    notes: list[str] | None = None,
    assumptions: list[str] | None = None,
    rationale: str = "It fits the requirements best.",
    candidate_set: CandidateSet | None = None,
    selected: str | None = "option_a",
    region: str | None = "us-east-1",
    forced_complete: bool = False,
) -> Session:
    return Session(
        session_id="session-1",
        stage=StageId.COMPLETE,
        requirements=RequirementsSpec(
            notes=list(notes) if notes is not None else ["needs high availability"],
            assumptions=(
                list(assumptions) if assumptions is not None else ["small operations team"]
            ),
            region=region,
            forced_complete=forced_complete,
        ),
        candidates=candidate_set if candidate_set is not None else candidates(),
        selection=Selection(candidate_id=selected, rationale=rationale) if selected else None,
        design=final_design if final_design is not None else design(),
    )
