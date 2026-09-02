"""``architecture.md`` renderer (R25). Formatting only — no LLM call, no pricing.

Renders from the session's models alone, in the fixed R25 section order:
title, Overview, Requirements, Assumptions, Considered options, Components,
Well-Architected review, footer. Every engine-derived string goes through the
single shared :func:`~draftsmith.deliverables.escape.escape` (R26), and nothing
here reads a clock — the footer's version comes from the package, so the same
session state always renders the same bytes (R46).
"""

from __future__ import annotations

from draftsmith import __version__
from draftsmith.core.models import (
    ArchitectureComponent,
    DynamodbTableComponent,
    EbsVolumeComponent,
    Ec2InstanceComponent,
    LambdaFunctionComponent,
    LoadBalancerComponent,
    NatGatewayComponent,
    OtherComponent,
    PillarReview,
    RdsInstanceComponent,
    S3BucketComponent,
    Session,
    SqsQueueComponent,
    WellArchitectedReview,
)
from draftsmith.deliverables.escape import escape

#: Rendered when the interview recorded no assumptions (R25).
NO_ASSUMPTIONS = "None recorded"

#: Pillar attribute -> heading, in the fixed R15/R25 order.
PILLAR_HEADINGS: tuple[tuple[str, str], ...] = (
    ("operational_excellence", "Operational excellence"),
    ("security", "Security"),
    ("reliability", "Reliability"),
    ("performance_efficiency", "Performance efficiency"),
    ("cost_optimization", "Cost optimization"),
)


class MissingDesignError(Exception):
    """The session has no final design, so there is nothing to render."""


def render_architecture_md(
    session: Session, snapshot_version: str, snapshot_date: str
) -> str:
    """Render ``architecture.md`` for a completed session (R25).

    ``snapshot_version``/``snapshot_date`` come from the pricing snapshot's
    ``meta`` and appear only in the footer; this module never prices anything.
    """
    design = session.design
    if design is None:
        raise MissingDesignError("session has no final design to render")

    lines: list[str] = []
    lines.append(f"# {escape(design.title)}")
    lines.append("")

    lines.append("## Overview")
    lines.append("")
    lines.append(escape(design.overview))
    lines.append("")

    lines.append("## Requirements")
    lines.append("")
    lines.extend(_bullets(session.requirements.notes, "None recorded"))
    lines.append("")

    lines.append("## Assumptions")
    lines.append("")
    lines.extend(_bullets(session.requirements.assumptions, NO_ASSUMPTIONS))
    lines.append("")

    lines.append("## Considered options")
    lines.append("")
    lines.extend(_options_section(session))

    lines.append("## Components")
    lines.append("")
    lines.append("| Component | Kind | Sizing |")
    lines.append("| --- | --- | --- |")
    for component in design.components:
        lines.append(
            f"| {escape(component.name)} | {component.kind.value} "
            f"| {escape(sizing_summary(component))} |"
        )
    lines.append("")

    lines.append("## Well-Architected review")
    lines.append("")
    lines.extend(_pillars_section(design.well_architected))

    lines.append(
        f"draftsmith {escape(__version__)} — pricing snapshot "
        f"{escape(snapshot_version)} ({escape(snapshot_date)}) — region "
        f"{escape(design.region)}"
    )
    return "\n".join(lines) + "\n"


def _bullets(items: list[str], empty: str) -> list[str]:
    """A bullet list in the models' order, or the pinned empty phrase."""
    if not items:
        return [empty]
    return [f"- {escape(item)}" for item in items]


def _options_section(session: Session) -> list[str]:
    """Each candidate with its tradeoffs; the selected one marked and quoted."""
    candidates = session.candidates
    selection = session.selection
    if candidates is None:
        return ["None recorded", ""]

    chosen_id = selection.candidate_id if selection is not None else None
    lines: list[str] = []
    for option in candidates.options:
        marker = " (selected)" if option.id == chosen_id else ""
        lines.append(f"### {escape(option.title)}{marker}")
        lines.append("")
        lines.append(escape(option.summary))
        lines.append("")
        lines.append("Tradeoffs:")
        lines.append("")
        lines.extend(f"- {escape(tradeoff)}" for tradeoff in option.tradeoffs)
        lines.append("")
        if option.id == chosen_id and selection is not None:
            # Blockquote the rationale, one quoted line per rendered line so a
            # newline in the model's text cannot escape the quote (R26).
            lines.append("Rationale for choosing this option:")
            lines.append("")
            lines.extend(f"> {line}" for line in escape(selection.rationale).split("\n"))
            lines.append("")
    return lines


def _pillars_section(review: WellArchitectedReview) -> list[str]:
    lines: list[str] = []
    for attribute, heading in PILLAR_HEADINGS:
        pillar: PillarReview = getattr(review, attribute)
        lines.append(f"### {heading}")
        lines.append("")
        lines.append(escape(pillar.notes))
        lines.append("")
        lines.append("Risks:")
        lines.append("")
        lines.extend(_bullets(pillar.risks, "- None identified"))
        lines.append("")
    return lines


def sizing_summary(component: ArchitectureComponent) -> str:
    """A one-line sizing description for the components table (R25).

    Every value except ``other``'s description comes from a closed enum or a
    typed numeric field; the caller escapes the result regardless.
    """
    if isinstance(component, Ec2InstanceComponent):
        return f"{component.instance_type} x{component.count}"
    if isinstance(component, EbsVolumeComponent):
        return f"{component.volume_type}, {component.size_gb} GB x{component.count}"
    if isinstance(component, RdsInstanceComponent):
        availability = "Multi-AZ" if component.multi_az else "Single-AZ"
        return (
            f"{component.engine} {component.instance_class}, {availability}, "
            f"{component.storage_type} {component.allocated_storage_gb} GB"
        )
    if isinstance(component, NatGatewayComponent):
        return f"x{component.count}"
    if isinstance(component, LoadBalancerComponent):
        return component.lb_type
    if isinstance(component, LambdaFunctionComponent):
        return (
            f"{component.memory_mb} MB, "
            f"{_usage(component.est_invocations_per_month, 'invocations/month')}, "
            f"{_usage(component.avg_duration_ms, 'ms avg duration')}"
        )
    if isinstance(component, DynamodbTableComponent):
        return (
            f"{_usage(component.est_reads_per_month, 'reads/month')}, "
            f"{_usage(component.est_writes_per_month, 'writes/month')}, "
            f"{_usage(component.est_storage_gb, 'GB stored')}"
        )
    if isinstance(component, S3BucketComponent):
        return _usage(component.est_storage_gb, "GB stored")
    if isinstance(component, SqsQueueComponent):
        return (
            f"{component.queue_type}, "
            f"{_usage(component.est_requests_per_month, 'requests/month')}"
        )
    if isinstance(component, OtherComponent):
        return component.description
    raise AssertionError(f"unhandled component kind {component.kind!r}")  # pragma: no cover


def _usage(value: int | None, unit: str) -> str:
    """A usage figure, or the honest ``not established`` when the model sent null."""
    if value is None:
        return f"{unit} not established"
    return f"{value:,} {unit}"
