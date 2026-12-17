"""TEMPORARY prompt vocabulary — replaced by snapshot-derived values in increment 3.

R8 requires the DESIGN prompt to enumerate the pricing snapshot's instance
types, volume types, RDS ``engine:class`` pairs, load-balancer types, and
supported regions, generated at prompt-build time. The snapshot
(``pricing/data/pricing_snapshot.json``) lands with the deliverables increment,
so this module stands in as the source today.

**Increment-3 wiring**: build a
:class:`~draftsmith.core.models.DesignVocabulary` from
``SnapshotPricingSource`` (its rate tables already hold exactly these keys) and
pass it to the stages instead of :func:`placeholder_vocabulary`. Nothing else
changes: stages depend on the *type*, never on this module, and ``stages`` may
not import ``pricing`` under R44 — the vocabulary is injected by the caller
that owns both (the web wiring, R32).

The values below mirror spend-sentinel's snapshot tables so the seam is
exercised against realistic content; :class:`DesignVocabulary` sorts and
de-duplicates them, so prompt bytes stay stable whatever order a future source
produces.
"""

from __future__ import annotations

from draftsmith.core.models import DesignVocabulary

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
    """The stand-in vocabulary used until the snapshot lands (increment 3)."""
    return DesignVocabulary(
        regions=PLACEHOLDER_REGIONS,
        ec2_instance_types=PLACEHOLDER_EC2_INSTANCE_TYPES,
        ebs_volume_types=PLACEHOLDER_EBS_VOLUME_TYPES,
        rds_engine_classes=PLACEHOLDER_RDS_ENGINE_CLASSES,
        lb_types=PLACEHOLDER_LB_TYPES,
    )
