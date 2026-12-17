"""Prompt vocabulary for the R8 enumerations: snapshot-derived, or the TEMPORARY stand-in.

R8 requires the DESIGN prompt to enumerate the pricing snapshot's instance
types, volume types, RDS ``engine:class`` pairs, load-balancer types, and
supported regions, generated at prompt-build time. ``stages`` may not import
the pricing subpackage (R44), so :func:`vocabulary_from_source` takes any
object that structurally satisfies :class:`VocabularySource` — which the
vendored ``SnapshotPricingSource`` does — and the layer that owns both (the
web wiring per R32, or a test) passes it in. This is the increment 3 wiring of
the seam left in increment 1.

:func:`placeholder_vocabulary` remains as the temporary, dependency-free
offline stand-in (its values mirror the snapshot's base tables and are asserted
equal to the snapshot-derived vocabulary in the increment-2 smoke run) so
callers with no snapshot in hand still get byte-stable prompts. It goes away
once the web wiring (increment 4) builds the vocabulary from the snapshot for
every production caller.
"""

from __future__ import annotations

from typing import Protocol

from draftsmith.core.models import DesignVocabulary


class VocabularySource(Protocol):
    """What the vocabulary builder needs from a pricing snapshot (structural).

    Satisfied by the vendored ``SnapshotPricingSource`` without ``stages``
    importing the pricing subpackage.
    """

    @property
    def supported_regions(self) -> tuple[str, ...]:
        """Regions present in the snapshot."""
        ...

    def price_keys(self, region: str, service_key: str) -> tuple[str, ...]:
        """The price keys of one service table in one region."""
        ...


#: Snapshot tables the R8 enumerations are generated from (R20 key names).
EC2_TABLE = "aws_instance"
EBS_TABLE = "aws_ebs_volume"
RDS_INSTANCE_TABLE = "aws_db_instance.instance"
LB_TABLE = "aws_lb"


def vocabulary_from_source(source: VocabularySource) -> DesignVocabulary:
    """Build the DESIGN/INTERVIEW prompt vocabulary from a pricing snapshot (R8).

    Each list is the union of the table's keys across every supported region;
    :class:`DesignVocabulary` sorts and de-duplicates, so the result — and
    therefore the prompt bytes — is a pure function of the snapshot content.
    """
    regions = source.supported_regions

    def union(service_key: str) -> list[str]:
        keys: set[str] = set()
        for region in regions:
            keys.update(source.price_keys(region, service_key))
        return sorted(keys)

    return DesignVocabulary(
        regions=list(regions),
        ec2_instance_types=union(EC2_TABLE),
        ebs_volume_types=union(EBS_TABLE),
        rds_engine_classes=union(RDS_INSTANCE_TABLE),
        lb_types=union(LB_TABLE),
    )


PLACEHOLDER_REGIONS = ["us-east-1", "us-west-2", "eu-west-1"]

PLACEHOLDER_EC2_INSTANCE_TYPES = [
    "t2.micro",
    "t3.micro",
    "t3.small",
    "t3.medium",
    "t3.large",
    "t3.xlarge",
    "t3.2xlarge",
    "m5.large",
    "m5.xlarge",
    "m6i.large",
    "c5.large",
    "r5.large",
]

PLACEHOLDER_EBS_VOLUME_TYPES = ["gp2", "gp3", "io1", "io2", "st1", "standard"]

PLACEHOLDER_RDS_ENGINE_CLASSES = [
    "postgres:db.t3.micro",
    "postgres:db.t3.small",
    "postgres:db.t3.medium",
    "postgres:db.t3.large",
    "postgres:db.m5.large",
    "postgres:db.r5.large",
    "mysql:db.t3.micro",
    "mysql:db.t3.small",
    "mysql:db.t3.medium",
    "mysql:db.t3.large",
    "mysql:db.m5.large",
    "mysql:db.r5.large",
]

PLACEHOLDER_LB_TYPES = ["application", "network"]


def placeholder_vocabulary() -> DesignVocabulary:
    """The TEMPORARY dependency-free stand-in (mirrors the snapshot's base tables)."""
    return DesignVocabulary(
        regions=PLACEHOLDER_REGIONS,
        ec2_instance_types=PLACEHOLDER_EC2_INSTANCE_TYPES,
        ebs_volume_types=PLACEHOLDER_EBS_VOLUME_TYPES,
        rds_engine_classes=PLACEHOLDER_RDS_ENGINE_CLASSES,
        lb_types=PLACEHOLDER_LB_TYPES,
    )
