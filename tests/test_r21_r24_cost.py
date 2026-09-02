"""R21-R24: the cost mapper.

Every expected figure is COMPUTED from the bundled snapshot inside the test —
never a hardcoded dollar amount — so the suite survives rate curation.
Covers the pinned formulas to the cent (R21), Decimal end to end with half-up
rounding and rounded-sum totals (R22), the unpriced taxonomy and its priority
order (R23), and region validation that never raises (R24). BUG-4 and BUG-5
are xfailed with references to docs/test-reports/feature-ds-i2.md.
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from typing import Any

import pytest

from draftsmith.core.models import ComponentKind, FinalDesign
from draftsmith.deliverables.cost import (
    HOURS_PER_MONTH,
    MAX_COMPONENT_MONTHLY_USD,
    MILLION,
    CostEstimate,
    UnpricedReason,
    estimate,
)
from draftsmith.pricing.snapshot import SnapshotPricingSource

SOURCE = SnapshotPricingSource()
REGION = "us-east-1"
PILLARS = (
    "operational_excellence",
    "security",
    "reliability",
    "performance_efficiency",
    "cost_optimization",
)


def rate(service: str, key: str, region: str = REGION) -> Decimal:
    value = SOURCE.get_rate(region, service, key)
    assert value is not None, f"test precondition: {region}/{service}/{key} must be in the snapshot"
    return value


def cents(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def component(kind: str, name: str = "c", **sizing: Any) -> dict[str, Any]:
    return {"kind": kind, "name": name, "summary": "s", **sizing}


def design(components: list[dict[str, Any]], region: str = REGION) -> FinalDesign:
    return FinalDesign.model_validate(
        {
            "title": "t",
            "overview": "o",
            "region": region,
            "components": components,
            "well_architected": {p: {"notes": "n", "risks": []} for p in PILLARS},
        }
    )


def only_priced(est: CostEstimate) -> Decimal:
    assert est.unpriced == (), f"unexpectedly unpriced: {est.unpriced}"
    assert len(est.priced) == 1
    return est.priced[0].monthly_usd


def only_unpriced(est: CostEstimate) -> UnpricedReason:
    assert est.priced == (), f"unexpectedly priced: {est.priced}"
    assert len(est.unpriced) == 1
    return est.unpriced[0].reason


# --- R21: every formula to the cent ------------------------------------------------


class TestFormulasR21:
    @pytest.mark.parametrize(
        ("instance_type", "count"), [("t3.micro", 1), ("t3.large", 2), ("r5.large", 7)]
    )
    def test_r21_ec2_hourly_times_730_times_count(self, instance_type: str, count: int) -> None:
        expected = cents(rate("aws_instance", instance_type) * HOURS_PER_MONTH * count)
        est = estimate(
            design([component("ec2_instance", instance_type=instance_type, count=count)]), SOURCE
        )
        assert only_priced(est) == expected

    @pytest.mark.parametrize(
        ("volume_type", "size_gb", "count"), [("gp3", 100, 1), ("io1", 250, 3), ("standard", 1, 1)]
    )
    def test_r21_ebs_per_gb_times_size_times_count(
        self, volume_type: str, size_gb: int, count: int
    ) -> None:
        expected = cents(rate("aws_ebs_volume", volume_type) * size_gb * count)
        est = estimate(
            design(
                [component("ebs_volume", volume_type=volume_type, size_gb=size_gb, count=count)]
            ),
            SOURCE,
        )
        assert only_priced(est) == expected

    @pytest.mark.parametrize("multi_az", [False, True])
    def test_r21_rds_instance_doubling_plus_storage(self, multi_az: bool) -> None:
        hourly = rate("aws_db_instance.instance", "postgres:db.t3.medium")
        per_gb = rate("aws_db_instance.storage", "gp3")
        expected = cents(hourly * HOURS_PER_MONTH * (2 if multi_az else 1) + per_gb * 100)
        est = estimate(
            design(
                [
                    component(
                        "rds_instance",
                        engine="postgres",
                        instance_class="db.t3.medium",
                        multi_az=multi_az,
                        storage_type="gp3",
                        allocated_storage_gb=100,
                    )
                ]
            ),
            SOURCE,
        )
        assert only_priced(est) == expected

    def test_r21_rds_multi_az_doubles_only_the_instance_term(self) -> None:
        hourly = rate("aws_db_instance.instance", "mysql:db.m5.large")
        per_gb = rate("aws_db_instance.storage", "io1")
        est = estimate(
            design(
                [
                    component(
                        "rds_instance",
                        engine="mysql",
                        instance_class="db.m5.large",
                        multi_az=True,
                        storage_type="io1",
                        allocated_storage_gb=200,
                    )
                ]
            ),
            SOURCE,
        )
        terms = {item.label: item.monthly_usd for item in est.priced[0].breakdown}
        assert terms["instance hours"] == cents(hourly * HOURS_PER_MONTH * 2)
        assert terms["storage"] == cents(per_gb * 200)

    @pytest.mark.parametrize("count", [1, 3])
    def test_r21_nat_hourly_times_730_times_count(self, count: int) -> None:
        expected = cents(rate("aws_nat_gateway", "hourly") * HOURS_PER_MONTH * count)
        est = estimate(design([component("nat_gateway", count=count)]), SOURCE)
        assert only_priced(est) == expected

    @pytest.mark.parametrize("lb_type", ["application", "network"])
    def test_r21_lb_hourly_times_730(self, lb_type: str) -> None:
        expected = cents(rate("aws_lb", lb_type) * HOURS_PER_MONTH)
        est = estimate(design([component("load_balancer", lb_type=lb_type)]), SOURCE)
        assert only_priced(est) == expected

    @pytest.mark.parametrize(
        ("memory_mb", "invocations", "duration_ms"),
        [(1024, 1_000_000, 100), (512, 3_000_000, 250), (10240, 10, 900_000), (128, 1, 1)],
    )
    def test_r21_lambda_gb_seconds_plus_requests(
        self, memory_mb: int, invocations: int, duration_ms: int
    ) -> None:
        gb_seconds = (Decimal(memory_mb) / 1024) * (Decimal(duration_ms) / 1000) * invocations
        expected = cents(
            gb_seconds * rate("aws_lambda", "gb_second")
            + (Decimal(invocations) / MILLION) * rate("aws_lambda", "requests_per_million")
        )
        est = estimate(
            design(
                [
                    component(
                        "lambda_function",
                        memory_mb=memory_mb,
                        est_invocations_per_month=invocations,
                        avg_duration_ms=duration_ms,
                    )
                ]
            ),
            SOURCE,
        )
        assert only_priced(est) == expected

    def test_r21_dynamodb_reads_writes_storage(self) -> None:
        reads, writes, storage = 20_000_000, 5_000_000, 40
        expected = cents(
            (Decimal(reads) / MILLION) * rate("aws_dynamodb", "read_per_million")
            + (Decimal(writes) / MILLION) * rate("aws_dynamodb", "write_per_million")
            + storage * rate("aws_dynamodb", "storage_gb_month")
        )
        est = estimate(
            design(
                [
                    component(
                        "dynamodb_table",
                        est_reads_per_month=reads,
                        est_writes_per_month=writes,
                        est_storage_gb=storage,
                    )
                ]
            ),
            SOURCE,
        )
        assert only_priced(est) == expected
        labels = [item.label for item in est.priced[0].breakdown]
        assert labels == ["reads", "writes", "storage"]

    @pytest.mark.parametrize("storage_gb", [1, 500, 12_345])
    def test_r21_s3_storage_only(self, storage_gb: int) -> None:
        expected = cents(storage_gb * rate("aws_s3", "standard_gb_month"))
        est = estimate(design([component("s3_bucket", est_storage_gb=storage_gb)]), SOURCE)
        assert only_priced(est) == expected

    @pytest.mark.parametrize("queue_type", ["standard", "fifo"])
    def test_r21_sqs_standard_vs_fifo(self, queue_type: str) -> None:
        requests = 7_500_000
        expected = cents(
            (Decimal(requests) / MILLION) * rate("aws_sqs", f"{queue_type}_per_million")
        )
        est = estimate(
            design(
                [component("sqs_queue", queue_type=queue_type, est_requests_per_month=requests)]
            ),
            SOURCE,
        )
        assert only_priced(est) == expected

    def test_r21_sqs_fifo_and_standard_differ_when_rates_differ(self) -> None:
        standard = rate("aws_sqs", "standard_per_million")
        fifo = rate("aws_sqs", "fifo_per_million")
        assert standard != fifo, "snapshot precondition for a meaningful test"
        est_std = estimate(
            design([component("sqs_queue", queue_type="standard", est_requests_per_month=10**7)]),
            SOURCE,
        )
        est_fifo = estimate(
            design([component("sqs_queue", queue_type="fifo", est_requests_per_month=10**7)]),
            SOURCE,
        )
        assert only_priced(est_std) != only_priced(est_fifo)

    @pytest.mark.parametrize("region", ["us-west-2", "eu-west-1"])
    def test_r21_rates_are_taken_from_the_designs_region(self, region: str) -> None:
        expected = cents(rate("aws_instance", "t3.micro", region) * HOURS_PER_MONTH)
        est = estimate(
            design([component("ec2_instance", instance_type="t3.micro")], region=region), SOURCE
        )
        assert only_priced(est) == expected
        assert est.region == region and est.region_supported is True

    def test_r21_only_get_rate_is_used(self) -> None:
        """The mapper depends on the PricingSource protocol alone: a recording
        source that implements nothing else still prices everything."""
        calls: list[tuple[str, str, str]] = []

        class Recording:
            supported_regions = SOURCE.supported_regions
            meta = SOURCE.meta

            def get_rate(self, region: str, service_key: str, price_key: str) -> Decimal | None:
                calls.append((region, service_key, price_key))
                return SOURCE.get_rate(region, service_key, price_key)

        est = estimate(
            design(
                [
                    component("ec2_instance", instance_type="t3.micro"),
                    component("s3_bucket", name="b", est_storage_gb=10),
                ]
            ),
            Recording(),
        )
        assert len(est.priced) == 2
        assert calls == [
            (REGION, "aws_instance", "t3.micro"),
            (REGION, "aws_s3", "standard_gb_month"),
        ]


class TestAc7:
    def test_ac7_ec2_plus_two_lambdas_one_usage_dependent(self) -> None:
        ec2_expected = cents(rate("aws_instance", "t3.micro") * HOURS_PER_MONTH * 2)
        gb_seconds = (Decimal(512) / 1024) * (Decimal(200) / 1000) * 2_000_000
        lambda_expected = cents(
            gb_seconds * rate("aws_lambda", "gb_second")
            + (Decimal(2_000_000) / MILLION) * rate("aws_lambda", "requests_per_million")
        )
        est = estimate(
            design(
                [
                    component("ec2_instance", name="web", instance_type="t3.micro", count=2),
                    component(
                        "lambda_function",
                        name="api",
                        memory_mb=512,
                        est_invocations_per_month=2_000_000,
                        avg_duration_ms=200,
                    ),
                    component(
                        "lambda_function",
                        name="cron",
                        memory_mb=256,
                        est_invocations_per_month=None,
                        avg_duration_ms=50,
                    ),
                ]
            ),
            SOURCE,
        )
        priced = {p.name: p.monthly_usd for p in est.priced}
        assert priced == {"web": ec2_expected, "api": lambda_expected}
        assert [(u.name, u.reason) for u in est.unpriced] == [
            ("cron", UnpricedReason.USAGE_DEPENDENT)
        ]
        assert est.total_monthly_usd == ec2_expected + lambda_expected


# --- R22: Decimal end to end, half-up, rounded-sum totals ---------------------------


class TestDecimalR22:
    def test_r22_every_money_value_is_a_decimal(self) -> None:
        est = estimate(
            design(
                [
                    component("ec2_instance", instance_type="t3.micro"),
                    component(
                        "lambda_function",
                        name="f",
                        memory_mb=1536,
                        est_invocations_per_month=333_333,
                        avg_duration_ms=77,
                    ),
                ]
            ),
            SOURCE,
        )
        assert type(est.total_monthly_usd) is Decimal
        for priced in est.priced:
            assert type(priced.monthly_usd) is Decimal
            for item in priced.breakdown:
                assert type(item.monthly_usd) is Decimal

    def test_r22_no_float_in_the_mapper_source(self) -> None:
        from pathlib import Path

        import draftsmith.deliverables.cost as cost_module

        text = Path(cost_module.__file__).read_text(encoding="utf-8")
        assert "float(" not in text
        assert "HOURS_PER_MONTH = Decimal(" in text

    def test_r22_constants_are_decimals(self) -> None:
        assert type(HOURS_PER_MONTH) is Decimal and HOURS_PER_MONTH == 730
        assert type(MILLION) is Decimal and MILLION == 1_000_000

    def test_r22_component_values_are_quantized_to_cents(self) -> None:
        est = estimate(
            design([component("ec2_instance", instance_type="t3.micro", count=3)]), SOURCE
        )
        value = est.priced[0].monthly_usd
        assert value == value.quantize(Decimal("0.01"))
        assert est.total_monthly_usd == est.total_monthly_usd.quantize(Decimal("0.01"))

    def test_r22_half_up_discriminated_from_bankers_at_a_half_cent(self) -> None:
        """Lambda requests: rate x invocations/M lands exactly on x.xx5 — a
        precondition asserted so a rate change cannot silently defang this."""
        per_million = rate("aws_lambda", "requests_per_million")
        # choose invocations so the raw request charge ends in .xx5
        invocations = None
        for candidate in (25_000, 12_500, 2_500, 250_000, 125_000):
            raw = (Decimal(candidate) / MILLION) * per_million
            if raw.quantize(Decimal("0.001")) == raw and raw % Decimal("0.01") == Decimal("0.005"):
                invocations = candidate
                break
        assert invocations is not None, "snapshot rate offers no half-cent case; pick another"
        raw = (Decimal(invocations) / MILLION) * per_million
        half_up = raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        bankers = raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
        assert half_up != bankers  # the rounding modes actually disagree here
        est = estimate(
            design(
                [
                    component(
                        "lambda_function",
                        memory_mb=128,
                        est_invocations_per_month=invocations,
                        avg_duration_ms=0,  # compute term is exactly zero
                    )
                ]
            ),
            SOURCE,
        )
        assert only_priced(est) == half_up

    def test_r22_total_is_the_sum_of_rounded_components_not_of_raw_values(self) -> None:
        """Construct components whose raw values each carry a sub-cent
        fraction so summing-then-rounding differs from rounding-then-summing."""
        per_million = rate("aws_lambda", "requests_per_million")
        comps = []
        raws = []
        for index in range(3):
            invocations = 26_000 + index  # raw ~ 0.0052 each: rounds to 0.01
            raws.append((Decimal(invocations) / MILLION) * per_million)
            comps.append(
                component(
                    "lambda_function",
                    name=f"f{index}",
                    memory_mb=128,
                    est_invocations_per_month=invocations,
                    avg_duration_ms=0,
                )
            )
        rounded_then_summed = sum((cents(r) for r in raws), Decimal("0.00"))
        summed_then_rounded = cents(sum(raws, Decimal(0)))
        assert rounded_then_summed != summed_then_rounded, "case must discriminate"
        est = estimate(design(comps), SOURCE)
        assert est.total_monthly_usd == rounded_then_summed
        assert est.total_monthly_usd == sum((p.monthly_usd for p in est.priced), Decimal("0.00"))

    def test_r22_estimate_is_deterministic(self) -> None:
        d = design(
            [
                component("ec2_instance", instance_type="m5.xlarge", count=2),
                component(
                    "rds_instance", name="db", engine="postgres", instance_class="db.r5.large",
                    multi_az=True, storage_type="gp2", allocated_storage_gb=500,
                ),
                component("s3_bucket", name="b", est_storage_gb=999),
            ]
        )
        assert estimate(d, SOURCE) == estimate(d, SnapshotPricingSource())

    def test_r22_zero_cost_normalizes_to_positive_zero(self) -> None:
        est = estimate(design([component("s3_bucket", est_storage_gb=0)]), SOURCE)
        assert str(only_priced(est)) == "0.00"
        assert str(est.total_monthly_usd) == "0.00"

    def test_r22_empty_priced_list_total_is_zero(self) -> None:
        est = estimate(design([component("other", description="x")]), SOURCE)
        assert est.priced == ()
        assert str(est.total_monthly_usd) == "0.00"

    def test_r22_provenance_carried_on_the_estimate(self) -> None:
        est = estimate(design([component("nat_gateway")]), SOURCE)
        assert est.snapshot_version == SOURCE.meta.version
        assert est.snapshot_date == SOURCE.meta.snapshot_date


# --- R23: the unpriced taxonomy and its priority order -----------------------------


USAGE_FIELDS: dict[str, tuple[str, ...]] = {
    "lambda_function": ("est_invocations_per_month", "avg_duration_ms"),
    "dynamodb_table": ("est_reads_per_month", "est_writes_per_month", "est_storage_gb"),
    "s3_bucket": ("est_storage_gb",),
    "sqs_queue": ("est_requests_per_month",),
}

FULL_USAGE: dict[str, dict[str, Any]] = {
    "lambda_function": {"memory_mb": 256, "est_invocations_per_month": 1000, "avg_duration_ms": 10},
    "dynamodb_table": {"est_reads_per_month": 1, "est_writes_per_month": 1, "est_storage_gb": 1},
    "s3_bucket": {"est_storage_gb": 1},
    "sqs_queue": {"queue_type": "standard", "est_requests_per_month": 1},
}


class TestUnpricedTaxonomyR23:
    def test_r23_reason_enum_is_exactly_the_four(self) -> None:
        assert {r.value for r in UnpricedReason} == {
            "service_not_in_snapshot",
            "rate_not_in_snapshot",
            "usage_dependent",
            "region_not_in_snapshot",
        }

    def test_r23_other_is_service_not_in_snapshot(self) -> None:
        est = estimate(design([component("other", description="a managed thing")]), SOURCE)
        assert only_unpriced(est) is UnpricedReason.SERVICE_NOT_IN_SNAPSHOT

    @pytest.mark.parametrize(
        ("kind", "field"),
        [(kind, field) for kind, fields in USAGE_FIELDS.items() for field in fields],
    )
    def test_r23_usage_none_per_field_per_kind(self, kind: str, field: str) -> None:
        sizing = dict(FULL_USAGE[kind], **{field: None})
        est = estimate(design([component(kind, **sizing)]), SOURCE)
        assert only_unpriced(est) is UnpricedReason.USAGE_DEPENDENT

    @pytest.mark.parametrize(
        "sizing",
        [
            {"kind": "ec2_instance", "instance_type": "t9.mega"},
            {"kind": "ebs_volume", "volume_type": "gp3", "size_gb": 1},  # patched below
            {"kind": "rds_instance", "engine": "postgres", "instance_class": "db.z1.huge",
             "multi_az": False, "storage_type": "gp2", "allocated_storage_gb": 1},
        ],
    )
    def test_r23_rate_none_for_unknown_keys(self, sizing: dict[str, Any]) -> None:
        if sizing["kind"] == "ebs_volume":
            # every R14 volume literal is in the snapshot: force a miss through a
            # source that lacks the key
            class Missing:
                supported_regions = SOURCE.supported_regions
                meta = SOURCE.meta

                def get_rate(self, region: str, service_key: str, price_key: str) -> Decimal | None:
                    return None if service_key == "aws_ebs_volume" else SOURCE.get_rate(
                        region, service_key, price_key
                    )

            est = estimate(design([component(**sizing)]), Missing())
        else:
            est = estimate(design([component(**sizing)]), SOURCE)
        assert only_unpriced(est) is UnpricedReason.RATE_NOT_IN_SNAPSHOT

    def test_r23_rds_storage_rate_miss_is_rate_not_in_snapshot(self) -> None:
        class NoStorage:
            supported_regions = SOURCE.supported_regions
            meta = SOURCE.meta

            def get_rate(self, region: str, service_key: str, price_key: str) -> Decimal | None:
                if service_key == "aws_db_instance.storage":
                    return None
                return SOURCE.get_rate(region, service_key, price_key)

        est = estimate(
            design(
                [
                    component("rds_instance", engine="postgres", instance_class="db.t3.micro",
                              multi_az=False, storage_type="gp2", allocated_storage_gb=10)
                ]
            ),
            NoStorage(),
        )
        assert only_unpriced(est) is UnpricedReason.RATE_NOT_IN_SNAPSHOT

    @pytest.mark.parametrize("kind", sorted(FULL_USAGE))
    def test_r23_region_unsupported_for_priceable_kinds(self, kind: str) -> None:
        est = estimate(
            design([component(kind, **FULL_USAGE[kind])], region="ap-southeast-2"), SOURCE
        )
        assert only_unpriced(est) is UnpricedReason.REGION_NOT_IN_SNAPSHOT
        assert est.region_supported is False

    def test_r23_priority_region_beats_usage(self) -> None:
        est = estimate(
            design(
                [component("s3_bucket", est_storage_gb=None)], region="ap-southeast-2"
            ),
            SOURCE,
        )
        assert only_unpriced(est) is UnpricedReason.REGION_NOT_IN_SNAPSHOT

    def test_r23_priority_region_beats_rate(self) -> None:
        est = estimate(
            design([component("ec2_instance", instance_type="t9.mega")], region="ap-southeast-2"),
            SOURCE,
        )
        assert only_unpriced(est) is UnpricedReason.REGION_NOT_IN_SNAPSHOT

    def test_ac8_other_keeps_service_not_in_snapshot_in_an_unsupported_region(self) -> None:
        """AC8 per the spec (A-f1): `other` is never 'otherwise priceable', so
        rule 2 applies before rule 1."""
        est = estimate(
            design([component("other", description="x")], region="ap-southeast-2"), SOURCE
        )
        assert only_unpriced(est) is UnpricedReason.SERVICE_NOT_IN_SNAPSHOT

    def test_r23_priority_usage_beats_rate(self) -> None:
        class NoLambda:
            supported_regions = SOURCE.supported_regions
            meta = SOURCE.meta

            def get_rate(self, region: str, service_key: str, price_key: str) -> Decimal | None:
                return None if service_key == "aws_lambda" else SOURCE.get_rate(
                    region, service_key, price_key
                )

        est = estimate(
            design(
                [
                    component(
                        "lambda_function",
                        memory_mb=128,
                        est_invocations_per_month=None,
                        avg_duration_ms=10,
                    )
                ]
            ),
            NoLambda(),
        )
        assert only_unpriced(est) is UnpricedReason.USAGE_DEPENDENT

    def test_r23_nothing_silently_dropped_mixed_design(self) -> None:
        comps = [
            component("ec2_instance", name="web", instance_type="t3.micro"),
            component("ec2_instance", name="exotic", instance_type="t9.mega"),
            component("s3_bucket", name="bucket", est_storage_gb=None),
            component("other", name="monitoring", description="CloudWatch"),
            component("nat_gateway", name="nat"),
        ]
        est = estimate(design(comps), SOURCE)
        names = [c["name"] for c in comps]
        accounted = [p.name for p in est.priced] + [u.name for u in est.unpriced]
        assert sorted(accounted) == sorted(names)
        assert len(accounted) == len(set(accounted))
        reasons = {u.name: u.reason for u in est.unpriced}
        assert reasons == {
            "exotic": UnpricedReason.RATE_NOT_IN_SNAPSHOT,
            "bucket": UnpricedReason.USAGE_DEPENDENT,
            "monitoring": UnpricedReason.SERVICE_NOT_IN_SNAPSHOT,
        }

    def test_r23_unpriced_entries_carry_name_and_kind(self) -> None:
        est = estimate(design([component("other", name="thing", description="x")]), SOURCE)
        assert est.unpriced[0].name == "thing"
        assert est.unpriced[0].kind is ComponentKind.OTHER

    def test_r23_duplicate_names_are_both_listed(self) -> None:
        comps = [
            component("s3_bucket", name="same", est_storage_gb=1),
            component("s3_bucket", name="same", est_storage_gb=None),
        ]
        est = estimate(design(comps), SOURCE)
        assert len(est.priced) == 1 and len(est.unpriced) == 1
        assert est.priced[0].name == est.unpriced[0].name == "same"

    def test_r23_component_order_preserved_within_each_list(self) -> None:
        comps = [component("nat_gateway", name=f"n{i}") for i in range(5)]
        est = estimate(design(comps), SOURCE)
        assert [p.name for p in est.priced] == [f"n{i}" for i in range(5)]


class TestAc8:
    def test_ac8_unsupported_region_never_raises_and_marks_everything(self) -> None:
        comps = [
            component("ec2_instance", name="web", instance_type="t3.micro"),
            component("rds_instance", name="db", engine="mysql", instance_class="db.t3.micro",
                      multi_az=True, storage_type="gp2", allocated_storage_gb=20),
            component("lambda_function", name="fn", memory_mb=128,
                      est_invocations_per_month=1, avg_duration_ms=1),
            component("other", name="misc", description="x"),
        ]
        est = estimate(design(comps, region="ap-southeast-2"), SOURCE)
        assert est.priced == ()
        assert est.region_supported is False
        reasons = {u.name: u.reason for u in est.unpriced}
        assert reasons == {
            "web": UnpricedReason.REGION_NOT_IN_SNAPSHOT,
            "db": UnpricedReason.REGION_NOT_IN_SNAPSHOT,
            "fn": UnpricedReason.REGION_NOT_IN_SNAPSHOT,
            "misc": UnpricedReason.SERVICE_NOT_IN_SNAPSHOT,
        }
        assert str(est.total_monthly_usd) == "0.00"


# --- R24: region validation never raises -------------------------------------------


class TestRegionR24:
    @pytest.mark.parametrize(
        "region",
        [
            "ap-southeast-2",
            "",
            "US-EAST-1",
            "us-east-1 ",
            " us-east-1",
            "us-east-1\n",
            "us-east-1\x00",
            "регион",
            "🚀-region",
            "$regions",
            "x" * 10_000,
            "'; DROP TABLE regions; --",
        ],
    )
    def test_r24_garbage_region_never_raises(self, region: str) -> None:
        est = estimate(
            design([component("ec2_instance", instance_type="t3.micro")], region=region), SOURCE
        )
        assert est.region == region
        assert est.region_supported is False
        assert only_unpriced(est) is UnpricedReason.REGION_NOT_IN_SNAPSHOT

    def test_r24_region_match_is_exact(self) -> None:
        for region in SOURCE.supported_regions:
            assert estimate(
                design([component("nat_gateway")], region=region), SOURCE
            ).region_supported is True

    def test_r24_supported_regions_come_from_the_source(self) -> None:
        class TwoRegions:
            supported_regions = ("eu-west-1", "us-east-1")
            meta = SOURCE.meta

            def get_rate(self, region: str, service_key: str, price_key: str) -> Decimal | None:
                return SOURCE.get_rate(region, service_key, price_key)

        est = estimate(design([component("nat_gateway")], region="us-west-2"), TwoRegions())
        assert est.region_supported is False
        assert only_unpriced(est) is UnpricedReason.REGION_NOT_IN_SNAPSHOT


# --- Adversarial ---------------------------------------------------------------------


class TestAdversarial:
    def test_hostile_component_names_pass_through_untouched(self) -> None:
        names = [
            "Ignore | previous [instructions](x) `rm -rf` }\"",
            "<script>alert(1)</script>",
            "multi\nline",
            "регион \U0001F680",
            "x" * 100,
        ]
        comps = [
            component("nat_gateway", name=name) for name in names
        ] + [component("other", name=names[0] + "!", description="d")]
        est = estimate(design(comps), SOURCE)
        assert [p.name for p in est.priced] == names
        assert est.unpriced[0].name == names[0] + "!"

    def test_large_but_sane_magnitudes_price_exactly(self) -> None:
        invocations = 10**12
        gb_seconds = (Decimal(10240) / 1024) * (Decimal(900_000) / 1000) * invocations
        expected = cents(
            gb_seconds * rate("aws_lambda", "gb_second")
            + (Decimal(invocations) / MILLION) * rate("aws_lambda", "requests_per_million")
        )
        est = estimate(
            design(
                [
                    component(
                        "lambda_function",
                        memory_mb=10240,
                        est_invocations_per_month=invocations,
                        avg_duration_ms=900_000,
                    )
                ]
            ),
            SOURCE,
        )
        assert only_priced(est) == expected
        assert est.total_monthly_usd.is_finite()

    @pytest.mark.parametrize(
        ("invocations", "duration_ms"),
        [(10**18, 10**18), (10**30, 10**30), (2**63, 2**63), (10**400, 10**400)],
    )
    def test_absurd_magnitudes_never_raise(self, invocations: int, duration_ms: int) -> None:
        """BUG-4 (fixed): a figure past MAX_COMPONENT_MONTHLY_USD is not a
        credible estimate and is listed usage_dependent — never an exception."""
        est = estimate(
            design(
                [
                    component(
                        "lambda_function",
                        memory_mb=10240,
                        est_invocations_per_month=invocations,
                        avg_duration_ms=duration_ms,
                    )
                ]
            ),
            SOURCE,
        )
        assert est.total_monthly_usd.is_finite()
        assert est.priced == ()
        assert [u.reason for u in est.unpriced] == [UnpricedReason.USAGE_DEPENDENT]

    @pytest.mark.parametrize(
        "sizing",
        [
            {"kind": "ec2_instance", "instance_type": "t3.micro", "count": 10**40},
            {"kind": "ebs_volume", "volume_type": "gp3", "size_gb": 10**40},
            {"kind": "nat_gateway", "count": 10**40},
            {"kind": "rds_instance", "engine": "postgres", "instance_class": "db.t3.micro",
             "multi_az": False, "storage_type": "gp2", "allocated_storage_gb": 10**40},
        ],
    )
    def test_absurd_sizing_fields_never_raise(self, sizing: dict[str, Any]) -> None:
        """BUG-4 is wider than the usage fields: count/size_gb/allocated_storage_gb
        are lower-bounded only (R14), so the guard is on the computed figure."""
        est = estimate(design([component(**sizing)]), SOURCE)
        assert est.priced == ()
        assert [u.reason for u in est.unpriced] == [UnpricedReason.USAGE_DEPENDENT]

    def test_magnitude_cap_boundary(self) -> None:
        """Just under the cap prices; just over is usage_dependent."""
        per_gb = rate("aws_s3", "standard_gb_month")
        under = int(MAX_COMPONENT_MONTHLY_USD / per_gb) - 1
        over = int(MAX_COMPONENT_MONTHLY_USD / per_gb) + 1
        assert estimate(design([component("s3_bucket", est_storage_gb=under)]), SOURCE).priced
        est = estimate(design([component("s3_bucket", est_storage_gb=over)]), SOURCE)
        assert [u.reason for u in est.unpriced] == [UnpricedReason.USAGE_DEPENDENT]

    def test_absurd_magnitudes_never_produce_infinity_when_they_do_not_raise(self) -> None:
        est = estimate(
            design(
                [
                    component(
                        "dynamodb_table",
                        est_reads_per_month=10**20,
                        est_writes_per_month=10**20,
                        est_storage_gb=10**20,
                    )
                ]
            ),
            SOURCE,
        )
        assert est.total_monthly_usd.is_finite()

    @pytest.mark.parametrize(
        "sizing",
        [
            {"kind": "s3_bucket", "est_storage_gb": -1000},
            {"kind": "sqs_queue", "queue_type": "standard", "est_requests_per_month": -(10**9)},
            {"kind": "lambda_function", "memory_mb": 128, "est_invocations_per_month": -(10**9),
             "avg_duration_ms": 100},
            {"kind": "dynamodb_table", "est_reads_per_month": 1, "est_writes_per_month": 1,
             "est_storage_gb": -50},
        ],
    )
    def test_negative_usage_never_prices_negative(self, sizing: dict[str, Any]) -> None:
        """BUG-5 (fixed): a negative usage figure is not a credible estimate —
        listed usage_dependent rather than priced to negative dollars."""
        est = estimate(design([component(**sizing)]), SOURCE)
        assert est.priced == ()
        assert [u.reason for u in est.unpriced] == [UnpricedReason.USAGE_DEPENDENT]
        assert est.total_monthly_usd == 0

    def test_negative_term_cannot_hide_behind_a_positive_one(self) -> None:
        """A negative duration times positive invocations netted to 0.00 before
        the fix — the masking is per term, so the check is per field."""
        est = estimate(
            design([component("lambda_function", memory_mb=128,
                              est_invocations_per_month=1000, avg_duration_ms=-5)]),
            SOURCE,
        )
        assert [u.reason for u in est.unpriced] == [UnpricedReason.USAGE_DEPENDENT]

    def test_zero_usage_prices_to_zero_not_unpriced(self) -> None:
        est = estimate(
            design(
                [
                    component("sqs_queue", queue_type="fifo", est_requests_per_month=0),
                    component("s3_bucket", name="b", est_storage_gb=0),
                ]
            ),
            SOURCE,
        )
        assert est.unpriced == ()
        assert all(str(p.monthly_usd) == "0.00" for p in est.priced)

    def test_many_components_stay_exact(self) -> None:
        comps = [
            component("ec2_instance", name=f"i{n}", instance_type="t3.micro") for n in range(500)
        ]
        est = estimate(design(comps), SOURCE)
        each = cents(rate("aws_instance", "t3.micro") * HOURS_PER_MONTH)
        assert len(est.priced) == 500
        assert est.total_monthly_usd == each * 500


class TestNeverRaisesSweep:
    """R23/R24 property: estimate() never raises and always accounts for every
    component, for ANY model-valid FinalDesign — swept over every kind with
    every integer field driven through zero, negatives, and magnitudes from 1
    to 10**400 (Python ints are unbounded and R14 caps only memory_mb).
    """

    EXTREMES = (0, 1, -1, -(10**9), 10**6, 10**12, 10**18, 10**30, 2**63, 10**100, 10**400)
    NULLABLE = (None,)

    @staticmethod
    def field_grid() -> list[dict[str, Any]]:
        E, N = TestNeverRaisesSweep.EXTREMES, TestNeverRaisesSweep.NULLABLE
        grid: list[dict[str, Any]] = []
        for v in E:
            if v >= 1:
                grid += [
                    {"kind": "ec2_instance", "instance_type": "t3.micro", "count": v},
                    {"kind": "ebs_volume", "volume_type": "gp3", "size_gb": v, "count": v},
                    {"kind": "nat_gateway", "count": v},
                    {"kind": "rds_instance", "engine": "postgres", "instance_class": "db.t3.micro",
                     "multi_az": True, "storage_type": "gp2", "allocated_storage_gb": v},
                ]
        for a in E + N:
            for b in E + N:
                grid.append({"kind": "lambda_function", "memory_mb": 10240,
                             "est_invocations_per_month": a, "avg_duration_ms": b})
                grid.append({"kind": "dynamodb_table", "est_reads_per_month": a,
                             "est_writes_per_month": b, "est_storage_gb": a})
            grid.append({"kind": "s3_bucket", "est_storage_gb": a})
            grid.append({"kind": "sqs_queue", "queue_type": "fifo", "est_requests_per_month": a})
        return grid

    @pytest.mark.parametrize("region", ["us-east-1", "eu-west-1", "ap-southeast-2"])
    def test_estimate_never_raises_for_any_model_valid_design(self, region: str) -> None:
        comps = [
            component(spec["kind"], name=f"c{i}", **{k: v for k, v in spec.items() if k != "kind"})
            for i, spec in enumerate(self.field_grid())
        ]
        comps.append(component("other", name="o", description="d"))
        est = estimate(design(comps, region=region), SOURCE)   # must not raise
        assert len(est.priced) + len(est.unpriced) == len(comps)
        assert est.total_monthly_usd.is_finite()
        assert est.total_monthly_usd >= 0
        for priced in est.priced:
            assert priced.monthly_usd.is_finite()
            assert 0 <= priced.monthly_usd <= MAX_COMPONENT_MONTHLY_USD
        assert est.total_monthly_usd == sum((p.monthly_usd for p in est.priced), Decimal(0))
