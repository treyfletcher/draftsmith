"""Monthly cost mapping for a :class:`~draftsmith.core.models.FinalDesign` (R21-R24).

Pure logic, the only consumer of :class:`~draftsmith.pricing.source.
PricingSource` (Modularity notes). Each component maps to a monthly USD
``Decimal`` through exactly the R21 formulas (730 hours/month, ``M`` =
1,000,000); floats never enter the computation, each component is rounded
half-up to cents, and the total is the sum of the rounded components (R22, A4).

No component is ever silently dropped (R23): one that cannot be priced lands in
``unpriced`` with exactly one reason, assigned in this priority order —
``region_not_in_snapshot`` (the design's region is absent from the snapshot;
applies to every otherwise-priceable component), ``service_not_in_snapshot``
(kind ``other``, always), ``usage_dependent`` (a usage field the formula needs
is ``None``), ``rate_not_in_snapshot`` (``get_rate`` returned ``None`` for a
key the formula needs). The region check never raises (R24): an unsupported
region yields an honest estimate with everything unpriced.

:func:`render_cost_md` renders the finished estimate as ``cost-estimate.md``
(R26): the components table, the total, the unpriced list when non-empty, the
fixed "Not included" section, and the snapshot footer. Rendering is formatting
only, and every engine-derived string goes through the single shared escaper.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from draftsmith.core.models import (
    ArchitectureComponent,
    ComponentKind,
    DynamodbTableComponent,
    EbsVolumeComponent,
    Ec2InstanceComponent,
    FinalDesign,
    LambdaFunctionComponent,
    LoadBalancerComponent,
    NatGatewayComponent,
    RdsInstanceComponent,
    S3BucketComponent,
    SqsQueueComponent,
)
from draftsmith.deliverables.escape import escape
from draftsmith.pricing.source import PricingSource

#: AWS monthly-estimate convention (A6); not configurable.
HOURS_PER_MONTH = Decimal("730")
#: ``M`` in the R21 formulas.
MILLION = Decimal("1000000")

_CENTS = Decimal("0.01")
_ZERO = Decimal("0.00")

#: Largest monthly figure the mapper will present as a price (BUG-4). R14
#: bounds the usage fields and the ``count``/``size_gb``/``allocated_storage_gb``
#: sizing fields only from below, so a model-valid design can carry 10**40
#: instances; above this cap the figure is not a credible estimate — and the
#: Decimal math would leave the default 28-digit context, where ``quantize``
#: raises instead of rounding. Such a component is listed ``usage_dependent``:
#: its usage/sizing figures were not credibly established. (S12/S13: the
#: durable fix is upper bounds in R14; this keeps R24's never-raise contract
#: meanwhile.)
MAX_COMPONENT_MONTHLY_USD = Decimal("1e15")


class SnapshotMetaLike(Protocol):
    """The provenance fields the estimate records (structural)."""

    @property
    def version(self) -> str: ...

    @property
    def snapshot_date(self) -> str: ...


class SnapshotSource(PricingSource, Protocol):
    """A pricing source that also knows its regions and provenance.

    Structurally satisfied by ``pricing.snapshot.SnapshotPricingSource``; the
    mapper depends only on this protocol so ``deliverables`` never imports the
    concrete class (R44), while R24's region validation stays possible.
    """

    @property
    def supported_regions(self) -> tuple[str, ...]: ...

    @property
    def meta(self) -> SnapshotMetaLike: ...


class UnpricedReason(StrEnum):
    """Why a component could not be priced (R23, closed)."""

    SERVICE_NOT_IN_SNAPSHOT = "service_not_in_snapshot"
    RATE_NOT_IN_SNAPSHOT = "rate_not_in_snapshot"
    USAGE_DEPENDENT = "usage_dependent"
    REGION_NOT_IN_SNAPSHOT = "region_not_in_snapshot"


class CostLineItem(BaseModel):
    """One term of a component's formula (e.g. RDS instance vs. storage)."""

    model_config = ConfigDict(frozen=True)

    label: str
    monthly_usd: Decimal


class PricedComponent(BaseModel):
    """A component's monthly cost, rounded half-up to cents (R22)."""

    model_config = ConfigDict(frozen=True)

    name: str
    kind: ComponentKind
    monthly_usd: Decimal
    #: The formula's terms, each rounded to cents for display; the component's
    #: ``monthly_usd`` is the rounded *unrounded* sum, so terms may differ from
    #: it by a cent.
    breakdown: tuple[CostLineItem, ...]


class UnpricedComponent(BaseModel):
    """A component listed rather than priced, with exactly one reason (R23)."""

    model_config = ConfigDict(frozen=True)

    name: str
    kind: ComponentKind
    reason: UnpricedReason


class CostEstimate(BaseModel):
    """The estimate for one design: priced lines, unpriced list, total, provenance."""

    model_config = ConfigDict(frozen=True)

    region: str
    region_supported: bool
    priced: tuple[PricedComponent, ...]
    unpriced: tuple[UnpricedComponent, ...]
    total_monthly_usd: Decimal
    snapshot_version: str
    snapshot_date: str


class _Unpriced(Exception):
    """Internal control flow: this component cannot be priced."""

    def __init__(self, reason: UnpricedReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


def estimate(design: FinalDesign, source: SnapshotSource) -> CostEstimate:
    """Price every component of ``design`` in ``design.region`` (R21-R24).

    Never raises for unsupported regions or missing rates — those become
    unpriced entries — so the cost deliverable always renders, honestly marked.
    """
    region_supported = design.region in source.supported_regions
    priced: list[PricedComponent] = []
    unpriced: list[UnpricedComponent] = []
    total = _ZERO

    for component in design.components:
        try:
            terms = _price_component(component, design.region, source, region_supported)
            raw = sum((amount for _label, amount in terms), Decimal(0))
            _guard_magnitude(raw)
        except _Unpriced as exc:
            unpriced.append(
                UnpricedComponent(name=component.name, kind=component.kind, reason=exc.reason)
            )
            continue
        monthly = _cents(raw)
        priced.append(
            PricedComponent(
                name=component.name,
                kind=component.kind,
                monthly_usd=monthly,
                breakdown=tuple(
                    CostLineItem(label=label, monthly_usd=_cents(amount))
                    for label, amount in terms
                ),
            )
        )
        total += monthly

    return CostEstimate(
        region=design.region,
        region_supported=region_supported,
        priced=tuple(priced),
        unpriced=tuple(unpriced),
        total_monthly_usd=_cents(total),
        snapshot_version=source.meta.version,
        snapshot_date=source.meta.snapshot_date,
    )


def _cents(value: Decimal) -> Decimal:
    rounded = value.quantize(_CENTS, rounding=ROUND_HALF_UP)
    return _ZERO if rounded == 0 else rounded  # normalize -0.00


def _price_component(
    component: ArchitectureComponent,
    region: str,
    source: PricingSource,
    region_supported: bool,
) -> list[tuple[str, Decimal]]:
    """The component's formula terms (label, unrounded USD), or raise ``_Unpriced``.

    Reason priority (R23): region -> other -> usage_dependent -> rate.
    """
    if component.kind is ComponentKind.OTHER:
        # Rule 2: never priceable, whatever the region (AC8).
        raise _Unpriced(UnpricedReason.SERVICE_NOT_IN_SNAPSHOT)
    if not region_supported:
        # Rule 1: an otherwise-priceable component in an unknown region.
        raise _Unpriced(UnpricedReason.REGION_NOT_IN_SNAPSHOT)

    rate = _Rates(source, region)
    if isinstance(component, Ec2InstanceComponent):
        hourly = rate.get("aws_instance", component.instance_type)
        return [("instance hours", hourly * HOURS_PER_MONTH * component.count)]
    if isinstance(component, EbsVolumeComponent):
        per_gb = rate.get("aws_ebs_volume", component.volume_type)
        return [("storage", per_gb * component.size_gb * component.count)]
    if isinstance(component, RdsInstanceComponent):
        hourly = rate.get(
            "aws_db_instance.instance", f"{component.engine}:{component.instance_class}"
        )
        per_gb = rate.get("aws_db_instance.storage", component.storage_type)
        multiplier = 2 if component.multi_az else 1
        return [
            ("instance hours", hourly * HOURS_PER_MONTH * multiplier),
            ("storage", per_gb * component.allocated_storage_gb),
        ]
    if isinstance(component, NatGatewayComponent):
        hourly = rate.get("aws_nat_gateway", "hourly")
        return [("gateway hours", hourly * HOURS_PER_MONTH * component.count)]
    if isinstance(component, LoadBalancerComponent):
        hourly = rate.get("aws_lb", component.lb_type)
        return [("load balancer hours", hourly * HOURS_PER_MONTH)]
    if isinstance(component, LambdaFunctionComponent):
        invocations = _usage(component.est_invocations_per_month)
        duration_ms = _usage(component.avg_duration_ms)
        gb_second = rate.get("aws_lambda", "gb_second")
        per_million = rate.get("aws_lambda", "requests_per_million")
        memory_gb = Decimal(component.memory_mb) / Decimal(1024)
        duration_s = duration_ms / Decimal(1000)
        gb_seconds = memory_gb * duration_s * invocations
        return [
            ("compute (GB-seconds)", gb_seconds * gb_second),
            ("requests", (invocations / MILLION) * per_million),
        ]
    if isinstance(component, DynamodbTableComponent):
        reads = _usage(component.est_reads_per_month)
        writes = _usage(component.est_writes_per_month)
        storage = _usage(component.est_storage_gb)
        read_rate = rate.get("aws_dynamodb", "read_per_million")
        write_rate = rate.get("aws_dynamodb", "write_per_million")
        storage_rate = rate.get("aws_dynamodb", "storage_gb_month")
        return [
            ("reads", (reads / MILLION) * read_rate),
            ("writes", (writes / MILLION) * write_rate),
            ("storage", storage * storage_rate),
        ]
    if isinstance(component, S3BucketComponent):
        storage = _usage(component.est_storage_gb)
        return [("storage", storage * rate.get("aws_s3", "standard_gb_month"))]
    if isinstance(component, SqsQueueComponent):
        requests = _usage(component.est_requests_per_month)
        per_million = rate.get("aws_sqs", f"{component.queue_type}_per_million")
        return [("requests", (requests / MILLION) * per_million)]
    raise _Unpriced(UnpricedReason.SERVICE_NOT_IN_SNAPSHOT)  # pragma: no cover - closed union


def _usage(value: int | None) -> Decimal:
    """A usage field the formula needs; ``None`` is ``usage_dependent`` (rule 3).

    A negative value is ``usage_dependent`` too (BUG-5): R14 gives the usage
    fields no lower bound, and a negative estimate would price to negative
    dollars that offset the total — a cost-masking vector, the class
    spend-sentinel's negative-size bug occupied. "Usage not credibly
    established" is the honest reading; zero stays priceable (0.00).

    Checked before any rate lookup so the priority order holds even when the
    rate would also be missing.
    """
    if value is None or value < 0:
        raise _Unpriced(UnpricedReason.USAGE_DEPENDENT)
    return Decimal(value)


def _guard_magnitude(raw: Decimal) -> None:
    """Refuse to present a non-finite or absurd monthly figure as a price (BUG-4)."""
    if not raw.is_finite() or raw > MAX_COMPONENT_MONTHLY_USD:
        raise _Unpriced(UnpricedReason.USAGE_DEPENDENT)


class _Rates:
    """Rate lookups for one region that raise ``rate_not_in_snapshot`` on a miss."""

    def __init__(self, source: PricingSource, region: str) -> None:
        self._source = source
        self._region = region

    def get(self, service_key: str, price_key: str) -> Decimal:
        rate = self._source.get_rate(self._region, service_key, price_key)
        if rate is None:
            raise _Unpriced(UnpricedReason.RATE_NOT_IN_SNAPSHOT)
        return rate


# --- Rendering (R26) ---------------------------------------------------------

#: The fixed "Not included" list, exactly the six items R26 names. Constant
#: text, so it is identical in every estimate and needs no escaping.
NOT_INCLUDED = (
    "S3 requests and data transfer",
    "NAT gateway data processing",
    "Load balancer capacity units (LCUs)",
    "CloudWatch usage",
    "All free tiers",
    "Provisioned-capacity DynamoDB",
)

#: Human wording for each R23 reason; keyed by the enum, never by model text.
REASON_TEXT = {
    UnpricedReason.SERVICE_NOT_IN_SNAPSHOT: "service not in the pricing snapshot",
    UnpricedReason.RATE_NOT_IN_SNAPSHOT: "rate not in the pricing snapshot",
    UnpricedReason.USAGE_DEPENDENT: "usage estimate not established",
    UnpricedReason.REGION_NOT_IN_SNAPSHOT: "region not in the pricing snapshot",
}


def render_cost_md(estimate_result: CostEstimate) -> str:
    """Render ``cost-estimate.md`` from a finished estimate (R26).

    Formatting only: the numbers were computed in :func:`estimate`. Component
    names are engine-derived and pass through the single shared escaper; kinds,
    reasons and amounts are closed-enum or Decimal values.
    """
    lines: list[str] = []
    lines.append("# Monthly cost estimate")
    lines.append("")

    lines.append("## Components")
    lines.append("")
    if estimate_result.priced:
        lines.append("| Component | Kind | Monthly USD |")
        lines.append("| --- | --- | ---: |")
        for component in estimate_result.priced:
            lines.append(
                f"| {escape(component.name)} | {component.kind.value} "
                f"| {component.monthly_usd:.2f} |"
            )
    else:
        lines.append("No components could be priced.")
    lines.append("")
    lines.append(f"**Total: {estimate_result.total_monthly_usd:.2f} USD per month**")
    lines.append("")

    if estimate_result.unpriced:
        lines.append("## Unpriced components")
        lines.append("")
        lines.append("| Component | Kind | Reason |")
        lines.append("| --- | --- | --- |")
        for entry in estimate_result.unpriced:
            lines.append(
                f"| {escape(entry.name)} | {entry.kind.value} "
                f"| {REASON_TEXT[entry.reason]} |"
            )
        lines.append("")

    lines.append("## Not included")
    lines.append("")
    lines.extend(f"- {item}" for item in NOT_INCLUDED)
    lines.append("")

    lines.append(
        f"Pricing snapshot {escape(estimate_result.snapshot_version)} "
        f"({escape(estimate_result.snapshot_date)}) — region "
        f"{escape(estimate_result.region)}"
    )
    return "\n".join(lines) + "\n"
