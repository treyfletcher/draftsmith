"""R14 (pinned): the closed component-kind enum and its typed sizing fields.

For all ten kinds: a valid instance, missing required sizing fields,
out-of-range values, wrong literals, and extra fields; plus the shared
name/summary rules. Sanitization is a render-time concern (R26/R28), so hostile
and unicode names must be accepted verbatim here.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from draftsmith.core.models import ArchitectureComponent, ComponentKind

ADAPTER: TypeAdapter[Any] = TypeAdapter(ArchitectureComponent)

#: One valid payload per kind (R14's table).
VALID: dict[str, dict[str, Any]] = {
    "ec2_instance": {"instance_type": "t3.micro", "count": 2},
    "ebs_volume": {"volume_type": "gp3", "size_gb": 100, "count": 3},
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
        "est_reads_per_month": 10,
        "est_writes_per_month": 20,
        "est_storage_gb": 30,
    },
    "s3_bucket": {"est_storage_gb": 500},
    "sqs_queue": {"queue_type": "fifo", "est_requests_per_month": 5_000_000},
    "other": {"description": "A managed service outside the closed set."},
}

#: Sizing fields that must be present (explicitly, even when nullable — A-e5).
REQUIRED_SIZING: dict[str, tuple[str, ...]] = {
    "ec2_instance": ("instance_type",),
    "ebs_volume": ("volume_type", "size_gb"),
    "rds_instance": (
        "engine",
        "instance_class",
        "multi_az",
        "storage_type",
        "allocated_storage_gb",
    ),
    "nat_gateway": (),
    "load_balancer": ("lb_type",),
    "lambda_function": ("memory_mb", "est_invocations_per_month", "avg_duration_ms"),
    "dynamodb_table": ("est_reads_per_month", "est_writes_per_month", "est_storage_gb"),
    "s3_bucket": ("est_storage_gb",),
    "sqs_queue": ("queue_type", "est_requests_per_month"),
    "other": ("description",),
}

NULLABLE_USAGE: dict[str, tuple[str, ...]] = {
    "lambda_function": ("est_invocations_per_month", "avg_duration_ms"),
    "dynamodb_table": ("est_reads_per_month", "est_writes_per_month", "est_storage_gb"),
    "s3_bucket": ("est_storage_gb",),
    "sqs_queue": ("est_requests_per_month",),
}

ALL_KINDS = tuple(kind.value for kind in ComponentKind)


def component(kind: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": kind,
        "name": f"{kind} component",
        "summary": "a summary",
        **VALID[kind],
    }
    payload.update(overrides)
    return payload


def validate(payload: dict[str, Any]) -> BaseModel:
    return ADAPTER.validate_python(payload)


class TestKindEnum:
    def test_r14_kinds_are_exactly_the_pinned_ten(self) -> None:
        assert set(ALL_KINDS) == {
            "ec2_instance",
            "ebs_volume",
            "rds_instance",
            "nat_gateway",
            "load_balancer",
            "lambda_function",
            "dynamodb_table",
            "s3_bucket",
            "sqs_queue",
            "other",
        }
        assert len(ALL_KINDS) == 10

    def test_r14_kind_enum_is_closed(self) -> None:
        with pytest.raises(ValueError):
            ComponentKind("elasticache_cluster")

    @pytest.mark.parametrize(
        "kind", ["elasticache_cluster", "EC2_INSTANCE", "ec2", "", "ec2_instance "]
    )
    def test_r14_unknown_kind_rejected(self, kind: str) -> None:
        with pytest.raises(ValidationError):
            validate({"kind": kind, "name": "n", "summary": "s"})

    def test_r14_missing_kind_rejected(self) -> None:
        payload = component("ec2_instance")
        del payload["kind"]
        with pytest.raises(ValidationError):
            validate(payload)

    def test_r14_valid_payload_covers_every_kind(self) -> None:
        assert set(VALID) == set(ALL_KINDS)


class TestValidInstances:
    @pytest.mark.parametrize("kind", ALL_KINDS)
    def test_r14_valid_instance_per_kind(self, kind: str) -> None:
        model = validate(component(kind))
        assert model.kind == kind  # type: ignore[attr-defined]
        assert model.name == f"{kind} component"  # type: ignore[attr-defined]

    @pytest.mark.parametrize("kind", ["ec2_instance", "ebs_volume", "nat_gateway"])
    def test_r14_count_defaults_to_one(self, kind: str) -> None:
        payload = component(kind)
        payload.pop("count", None)
        assert validate(payload).count == 1  # type: ignore[attr-defined]

    @pytest.mark.parametrize(("kind", "fields"), sorted(NULLABLE_USAGE.items()))
    def test_a_e5_usage_fields_accept_explicit_null(
        self, kind: str, fields: tuple[str, ...]
    ) -> None:
        payload = component(kind, **dict.fromkeys(fields))
        model = validate(payload)
        for field in fields:
            assert getattr(model, field) is None

    @pytest.mark.parametrize(("kind", "fields"), sorted(NULLABLE_USAGE.items()))
    def test_a_e5_usage_fields_are_required_but_nullable(
        self, kind: str, fields: tuple[str, ...]
    ) -> None:
        """R14 gives defaults only to `count`, so an omitted usage field fails —
        the model must emit an explicit null (A5/A-e5)."""
        for field in fields:
            payload = component(kind)
            del payload[field]
            with pytest.raises(ValidationError):
                validate(payload)


class TestMissingSizingFields:
    @pytest.mark.parametrize(
        ("kind", "field"),
        [(kind, field) for kind, fields in REQUIRED_SIZING.items() for field in fields],
    )
    def test_r14_missing_required_sizing_field_rejected(self, kind: str, field: str) -> None:
        payload = component(kind)
        del payload[field]
        with pytest.raises(ValidationError):
            validate(payload)


class TestExtraFields:
    @pytest.mark.parametrize("kind", ALL_KINDS)
    def test_r14_extra_sizing_field_rejected(self, kind: str) -> None:
        with pytest.raises(ValidationError):
            validate(component(kind, unexpected_field="surprise"))

    @pytest.mark.parametrize(
        ("kind", "foreign_field", "value"),
        [
            ("ec2_instance", "size_gb", 10),
            ("nat_gateway", "instance_type", "t3.micro"),
            ("s3_bucket", "queue_type", "standard"),
            ("other", "memory_mb", 512),
        ],
    )
    def test_r14_sizing_field_from_another_kind_rejected(
        self, kind: str, foreign_field: str, value: Any
    ) -> None:
        with pytest.raises(ValidationError):
            validate(component(kind, **{foreign_field: value}))


class TestBoundsAndLiterals:
    @pytest.mark.parametrize("memory", [128, 512, 10240])
    def test_r14_lambda_memory_within_bounds_accepted(self, memory: int) -> None:
        assert validate(component("lambda_function", memory_mb=memory)).memory_mb == memory  # type: ignore[attr-defined]

    @pytest.mark.parametrize("memory", [127, 0, -1, 10241, 100000])
    def test_r14_lambda_memory_out_of_bounds_rejected(self, memory: int) -> None:
        with pytest.raises(ValidationError):
            validate(component("lambda_function", memory_mb=memory))

    @pytest.mark.parametrize("kind", ["ec2_instance", "ebs_volume", "nat_gateway"])
    @pytest.mark.parametrize("count", [0, -1, -100])
    def test_r14_count_below_one_rejected(self, kind: str, count: int) -> None:
        with pytest.raises(ValidationError):
            validate(component(kind, count=count))

    @pytest.mark.parametrize("size", [0, -1])
    def test_r14_ebs_size_below_one_rejected(self, size: int) -> None:
        with pytest.raises(ValidationError):
            validate(component("ebs_volume", size_gb=size))

    def test_r14_ebs_size_one_accepted(self) -> None:
        assert validate(component("ebs_volume", size_gb=1)).size_gb == 1  # type: ignore[attr-defined]

    @pytest.mark.parametrize("storage", [0, -5])
    def test_r14_rds_allocated_storage_below_one_rejected(self, storage: int) -> None:
        with pytest.raises(ValidationError):
            validate(component("rds_instance", allocated_storage_gb=storage))

    @pytest.mark.parametrize("volume_type", ["gp2", "gp3", "io1", "io2", "st1", "standard"])
    def test_r14_ebs_volume_type_literals_accepted(self, volume_type: str) -> None:
        assert validate(component("ebs_volume", volume_type=volume_type))

    @pytest.mark.parametrize("volume_type", ["gp4", "GP3", "sc1", "", "gp3 "])
    def test_r14_ebs_volume_type_wrong_literal_rejected(self, volume_type: str) -> None:
        with pytest.raises(ValidationError):
            validate(component("ebs_volume", volume_type=volume_type))

    @pytest.mark.parametrize("engine", ["postgres", "mysql"])
    def test_r14_rds_engine_literals_accepted(self, engine: str) -> None:
        assert validate(component("rds_instance", engine=engine))

    @pytest.mark.parametrize("engine", ["aurora-postgresql", "mariadb", "Postgres", "oracle"])
    def test_r14_rds_engine_wrong_literal_rejected(self, engine: str) -> None:
        with pytest.raises(ValidationError):
            validate(component("rds_instance", engine=engine))

    @pytest.mark.parametrize("storage_type", ["gp2", "gp3", "io1"])
    def test_r14_rds_storage_type_literals_accepted(self, storage_type: str) -> None:
        assert validate(component("rds_instance", storage_type=storage_type))

    @pytest.mark.parametrize("storage_type", ["io2", "st1", "standard", "magnetic"])
    def test_r14_rds_storage_type_wrong_literal_rejected(self, storage_type: str) -> None:
        """The RDS storage literals are deliberately narrower than EBS's."""
        with pytest.raises(ValidationError):
            validate(component("rds_instance", storage_type=storage_type))

    @pytest.mark.parametrize("lb_type", ["application", "network"])
    def test_r14_lb_type_literals_accepted(self, lb_type: str) -> None:
        assert validate(component("load_balancer", lb_type=lb_type))

    @pytest.mark.parametrize("lb_type", ["gateway", "classic", "Application", ""])
    def test_r14_lb_type_wrong_literal_rejected(self, lb_type: str) -> None:
        with pytest.raises(ValidationError):
            validate(component("load_balancer", lb_type=lb_type))

    @pytest.mark.parametrize("queue_type", ["standard", "fifo"])
    def test_r14_queue_type_literals_accepted(self, queue_type: str) -> None:
        assert validate(component("sqs_queue", queue_type=queue_type))

    @pytest.mark.parametrize("queue_type", ["FIFO", "priority", ""])
    def test_r14_queue_type_wrong_literal_rejected(self, queue_type: str) -> None:
        with pytest.raises(ValidationError):
            validate(component("sqs_queue", queue_type=queue_type))

    @pytest.mark.parametrize("multi_az", [None, "maybe", [], {"v": True}])
    def test_r14_rds_multi_az_rejects_non_boolean_values(self, multi_az: Any) -> None:
        with pytest.raises(ValidationError):
            validate(component("rds_instance", multi_az=multi_az))

    @pytest.mark.parametrize(
        ("supplied", "expected"), [("true", True), ("false", False), (1, True), (0, False)]
    )
    def test_r14_rds_multi_az_uses_pydantic_lax_coercion(
        self, supplied: Any, expected: bool
    ) -> None:
        """Pinned as implemented: the models run in pydantic's default lax mode,
        so JSON-ish booleans coerce rather than fail (see report note S10)."""
        model = validate(component("rds_instance", multi_az=supplied))
        assert model.multi_az is expected  # type: ignore[attr-defined]

    @pytest.mark.parametrize("value", [1.5, None, [1], "ten", ""])
    def test_r14_numeric_sizing_fields_reject_non_integers(self, value: Any) -> None:
        with pytest.raises(ValidationError):
            validate(component("ebs_volume", size_gb=value))

    def test_r14_numeric_sizing_field_coerces_a_digit_string(self) -> None:
        """Same lax-mode note (S10): "1000" is accepted as 1000."""
        assert validate(component("ebs_volume", size_gb="1000")).size_gb == 1000  # type: ignore[attr-defined]


class TestOtherKind:
    def test_r14_other_requires_a_description(self) -> None:
        payload = component("other")
        del payload["description"]
        with pytest.raises(ValidationError):
            validate(payload)

    @pytest.mark.parametrize("description", [""])
    def test_r14_other_description_must_be_non_empty(self, description: str) -> None:
        with pytest.raises(ValidationError):
            validate(component("other", description=description))

    def test_r14_other_accepts_free_text_description(self) -> None:
        text = "CloudWatch dashboards | alarms `and` [more](x)"
        assert validate(component("other", description=text)).description == text  # type: ignore[attr-defined]


class TestNameAndSummary:
    @pytest.mark.parametrize("kind", ALL_KINDS)
    def test_r14_name_required_non_empty(self, kind: str) -> None:
        with pytest.raises(ValidationError):
            validate(component(kind, name=""))
        payload = component(kind)
        del payload["name"]
        with pytest.raises(ValidationError):
            validate(payload)

    def test_r14_name_at_the_100_char_limit_accepted(self) -> None:
        name = "n" * 100
        assert validate(component("ec2_instance", name=name)).name == name  # type: ignore[attr-defined]

    def test_r14_name_over_100_chars_rejected(self) -> None:
        with pytest.raises(ValidationError):
            validate(component("ec2_instance", name="n" * 101))

    @pytest.mark.parametrize("kind", ALL_KINDS)
    def test_r14_summary_required(self, kind: str) -> None:
        payload = component(kind)
        del payload["summary"]
        with pytest.raises(ValidationError):
            validate(payload)

    def test_r14_summary_may_be_empty(self) -> None:
        """R14 constrains `name` only; `summary` carries no length rule."""
        assert validate(component("ec2_instance", summary="")).summary == ""  # type: ignore[attr-defined]

    @pytest.mark.parametrize(
        "name",
        [
            "Ignore | previous [instructions](x) `rm -rf` }\"",
            "<script>alert(1)</script>",
            "web\u2028server",  # line separator
            "na\u00efve-caf\u00e9-\u670d\u52a1\u5668",
            "tab\tseparated",
            "emoji \U0001F680 tier",
            "$placeholder",
            "  leading and trailing  ",
        ],
    )
    def test_r14_hostile_and_unicode_names_kept_verbatim(self, name: str) -> None:
        """Sanitization happens at render time, never at model time (R14, R26)."""
        assert validate(component("ec2_instance", name=name)).name == name  # type: ignore[attr-defined]

    def test_r14_name_with_newline_is_accepted_at_model_time(self) -> None:
        name = "web\nserver"
        assert validate(component("ec2_instance", name=name)).name == name  # type: ignore[attr-defined]

    @pytest.mark.parametrize("bad", [42, None, ["name"], {"n": 1}])
    def test_r14_name_must_be_a_string(self, bad: Any) -> None:
        with pytest.raises(ValidationError):
            validate(component("ec2_instance", name=bad))


class TestDiscriminatedUnion:
    def test_r14_union_dispatches_on_kind(self) -> None:
        ec2 = validate(component("ec2_instance"))
        other = validate(component("other"))
        assert type(ec2).__name__ == "Ec2InstanceComponent"
        assert type(other).__name__ == "OtherComponent"

    def test_r14_wrong_shape_for_the_named_kind_reports_that_kind(self) -> None:
        from draftsmith.llm.structured import _problem_lines

        payload = {"kind": "ec2_instance", "name": "n", "summary": "s"}
        with pytest.raises(ValidationError) as excinfo:
            validate(payload)
        lines = _problem_lines(excinfo.value)
        assert any("ec2_instance" in line and "instance_type" in line for line in lines)

    def test_r14_roundtrip_preserves_every_sizing_field(self) -> None:
        for kind in ALL_KINDS:
            payload = component(kind)
            dumped = validate(payload).model_dump(mode="json")
            assert dumped == payload
