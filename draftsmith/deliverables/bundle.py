"""The three deliverables with deterministic bytes (R31, R46).

:func:`build_bundle` renders ``architecture.md``, ``cost-estimate.md`` and
``terraform.zip`` from a completed session. Every byte is a function of the
session state and the pricing snapshot: no wall clock, no randomness, no
dict-ordering dependence, and the zip is written with fixed entry order, the
DOS epoch timestamp (1980-01-01 00:00:00), fixed compression and no extra
fields — so the same session yields identical bytes on every call, in every
process, under any hash seed (AC6).
"""

from __future__ import annotations

import zipfile
from io import BytesIO

from pydantic import BaseModel, ConfigDict

from draftsmith.core.models import Session
from draftsmith.deliverables.archdoc import MissingDesignError, render_architecture_md
from draftsmith.deliverables.cost import SnapshotSource, estimate, render_cost_md
from draftsmith.deliverables.terraform import (
    MAIN_TF,
    VARIABLES_TF,
    VERSIONS_TF,
    render_skeleton,
)

ARCHITECTURE_MD = "architecture.md"
COST_ESTIMATE_MD = "cost-estimate.md"
TERRAFORM_ZIP = "terraform.zip"

#: The exact deliverable names the download route serves (R34).
DELIVERABLE_NAMES = (ARCHITECTURE_MD, COST_ESTIMATE_MD, TERRAFORM_ZIP)

#: Zip entries, in their fixed order (R30, R31).
ZIP_ENTRY_ORDER = (VERSIONS_TF, VARIABLES_TF, MAIN_TF)

#: The DOS epoch: zip's earliest representable timestamp, and a constant (R31).
FIXED_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
#: ``-rw-r--r--`` as a zip external attribute, fixed so the bytes never vary.
FIXED_EXTERNAL_ATTR = 0o644 << 16


class Bundle(BaseModel):
    """The three rendered artifacts."""

    model_config = ConfigDict(frozen=True)

    architecture_md: str
    cost_estimate_md: str
    terraform_zip: bytes

    def as_mapping(self) -> dict[str, str | bytes]:
        """The artifacts keyed by their download names (R34)."""
        return {
            ARCHITECTURE_MD: self.architecture_md,
            COST_ESTIMATE_MD: self.cost_estimate_md,
            TERRAFORM_ZIP: self.terraform_zip,
        }


def build_bundle(session: Session, source: SnapshotSource) -> Bundle:
    """Render all three deliverables for a completed session (R31).

    Raises:
        MissingDesignError: the session has no final design.
        DeliverableError: an identifier failed the R28 assertion.
    """
    design = session.design
    if design is None:
        raise MissingDesignError("session has no final design to render")

    cost = estimate(design, source)
    return Bundle(
        architecture_md=render_architecture_md(
            session, cost.snapshot_version, cost.snapshot_date
        ),
        cost_estimate_md=render_cost_md(cost),
        terraform_zip=build_terraform_zip(render_skeleton(design)),
    )


def build_terraform_zip(files: dict[str, str]) -> bytes:
    """Zip the skeleton with fixed metadata so the bytes are deterministic (R31)."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name in ZIP_ENTRY_ORDER:
            info = zipfile.ZipInfo(filename=name, date_time=FIXED_ZIP_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = FIXED_EXTERNAL_ATTR
            info.create_system = 3  # Unix, fixed rather than platform-dependent
            zf.writestr(info, files[name])
    return buffer.getvalue()
