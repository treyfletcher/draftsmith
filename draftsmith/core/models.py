"""Domain models: stages, interview state, candidates, and the final design.

Every stage's LLM output is one of the models here, validated through
:class:`~draftsmith.llm.structured.StructuredCaller` (R3) so an invalid payload
becomes a repairable validation failure rather than corrupt state. The models
carry constraints only — no sanitization: engine-derived strings are escaped at
render time, never at model time (R14, R26).

``core`` imports only ``llm`` (R44); :class:`~draftsmith.llm.client.Message` is
reused for the transcript so replaying it to the provider needs no conversion.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from draftsmith.llm.client import Message
from draftsmith.llm.structured import RequestParts


class StageId(StrEnum):
    """The closed stage set (R7). A string enum, so it doubles as a stage label."""

    INTERVIEW = "INTERVIEW"
    CANDIDATES = "CANDIDATES"
    SELECTION = "SELECTION"
    DESIGN = "DESIGN"
    COMPLETE = "COMPLETE"


# --- Interview (R9, R10) ----------------------------------------------------


class InterviewTurn(BaseModel):
    """One interview turn's structured output (R9, pinned).

    Valid iff (``complete`` is False and ``question`` is a non-empty string) or
    (``complete`` is True and ``question`` is None); a violation is an ordinary
    validation failure and takes the R4 repair path.

    ``region`` (amendment 2026-08-28) takes part in **no** XOR rule: it may be
    set or omitted on any turn, the completing one included, and is free-string
    here — validation against the snapshot's supported regions happens at cost
    time (R24), as it does for :attr:`FinalDesign.region`.
    """

    notes: list[str] = []
    assumptions: list[str] = []
    question: str | None
    complete: bool
    region: str | None = None

    @model_validator(mode="after")
    def _question_xor_complete(self) -> InterviewTurn:
        # Messages name fields only — never model-supplied values, which would
        # otherwise flow into the R4 repair prompt as attacker-chosen text.
        if self.complete:
            if self.question is not None:
                raise ValueError("question must be null when complete is true")
        elif self.question is None or not self.question.strip():
            raise ValueError("question must be a non-empty string when complete is false")
        return self


class RequirementsSpec(BaseModel):
    """Interview state accumulated across turns (R10).

    ``notes`` and ``assumptions`` grow in turn order with duplicates preserved;
    ``region`` holds the last non-null region any interview turn reported (a
    later turn may correct an earlier one, and a turn omitting it changes
    nothing); ``forced_complete`` records the R11 turn-cap path.
    """

    notes: list[str] = []
    assumptions: list[str] = []
    region: str | None = None
    forced_complete: bool = False


# --- Candidates and selection (R12, R13) ------------------------------------


class CandidateOption(BaseModel):
    """One candidate architecture (R12)."""

    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    title: str
    summary: str
    tradeoffs: list[str] = Field(min_length=1)


class CandidateSet(BaseModel):
    """Two or three candidate options with unique ids (R12)."""

    options: list[CandidateOption] = Field(min_length=2, max_length=3)

    @model_validator(mode="after")
    def _ids_unique(self) -> CandidateSet:
        ids = [option.id for option in self.options]
        if len(set(ids)) != len(ids):
            raise ValueError("candidate option ids must be unique")
        return self

    def get(self, candidate_id: str) -> CandidateOption | None:
        """The option with this id, or ``None`` — the engine's R13 pre-check."""
        return next((option for option in self.options if option.id == candidate_id), None)


class Selection(BaseModel):
    """The user's choice plus the model's rationale for it (R13).

    The engine validates the id against the stored candidate set *before* any
    LLM call; the echo check that the model returned the same id is bound per
    call by ``stages.selection.selection_model_for``.
    """

    candidate_id: str
    rationale: str


# --- Architecture components (R14, pinned) ----------------------------------


class ComponentKind(StrEnum):
    """The closed component-kind set (R14). Unknown kinds fail validation."""

    EC2_INSTANCE = "ec2_instance"
    EBS_VOLUME = "ebs_volume"
    RDS_INSTANCE = "rds_instance"
    NAT_GATEWAY = "nat_gateway"
    LOAD_BALANCER = "load_balancer"
    LAMBDA_FUNCTION = "lambda_function"
    DYNAMODB_TABLE = "dynamodb_table"
    S3_BUCKET = "s3_bucket"
    SQS_QUEUE = "sqs_queue"
    OTHER = "other"


class _ComponentBase(BaseModel):
    """Fields every component carries (R14).

    ``name`` is free text kept verbatim — escaping happens in the renderers and
    slugging in the Terraform templates, never here (R26, R28).
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    summary: str


class Ec2InstanceComponent(_ComponentBase):
    """An EC2 instance (or identically-sized fleet)."""

    kind: Literal[ComponentKind.EC2_INSTANCE]
    instance_type: str
    count: int = Field(default=1, ge=1)


class EbsVolumeComponent(_ComponentBase):
    """An EBS volume (or identically-sized set)."""

    kind: Literal[ComponentKind.EBS_VOLUME]
    volume_type: Literal["gp2", "gp3", "io1", "io2", "st1", "standard"]
    size_gb: int = Field(ge=1)
    count: int = Field(default=1, ge=1)


class RdsInstanceComponent(_ComponentBase):
    """An RDS database instance."""

    kind: Literal[ComponentKind.RDS_INSTANCE]
    engine: Literal["postgres", "mysql"]
    instance_class: str
    multi_az: bool
    storage_type: Literal["gp2", "gp3", "io1"]
    allocated_storage_gb: int = Field(ge=1)


class NatGatewayComponent(_ComponentBase):
    """A NAT gateway (or one per AZ)."""

    kind: Literal[ComponentKind.NAT_GATEWAY]
    count: int = Field(default=1, ge=1)


class LoadBalancerComponent(_ComponentBase):
    """An application or network load balancer."""

    kind: Literal[ComponentKind.LOAD_BALANCER]
    lb_type: Literal["application", "network"]


class LambdaFunctionComponent(_ComponentBase):
    """A Lambda function. Usage fields are null when the interview never
    established volumes — honest nulls price as ``usage_dependent`` (A5, R23)."""

    kind: Literal[ComponentKind.LAMBDA_FUNCTION]
    memory_mb: int = Field(ge=128, le=10240)
    est_invocations_per_month: int | None
    avg_duration_ms: int | None


class DynamodbTableComponent(_ComponentBase):
    """An on-demand DynamoDB table."""

    kind: Literal[ComponentKind.DYNAMODB_TABLE]
    est_reads_per_month: int | None
    est_writes_per_month: int | None
    est_storage_gb: int | None


class S3BucketComponent(_ComponentBase):
    """An S3 bucket (Standard storage class)."""

    kind: Literal[ComponentKind.S3_BUCKET]
    est_storage_gb: int | None


class SqsQueueComponent(_ComponentBase):
    """An SQS queue."""

    kind: Literal[ComponentKind.SQS_QUEUE]
    queue_type: Literal["standard", "fifo"]
    est_requests_per_month: int | None


class OtherComponent(_ComponentBase):
    """Anything outside the closed kind set: always unpriced (R23) and
    stub-templated (R30)."""

    kind: Literal[ComponentKind.OTHER]
    description: str = Field(min_length=1)


#: The discriminated union every design component validates against (R14).
ArchitectureComponent = Annotated[
    Ec2InstanceComponent
    | EbsVolumeComponent
    | RdsInstanceComponent
    | NatGatewayComponent
    | LoadBalancerComponent
    | LambdaFunctionComponent
    | DynamodbTableComponent
    | S3BucketComponent
    | SqsQueueComponent
    | OtherComponent,
    Field(discriminator="kind"),
]


# --- Final design (R15) -----------------------------------------------------


class PillarReview(BaseModel):
    """One Well-Architected pillar's review (R15)."""

    notes: str
    risks: list[str] = []


class WellArchitectedReview(BaseModel):
    """All five pillars, every one required (R15). Rendered in this order (R25)."""

    operational_excellence: PillarReview
    security: PillarReview
    reliability: PillarReview
    performance_efficiency: PillarReview
    cost_optimization: PillarReview


class FinalDesign(BaseModel):
    """The DESIGN stage's output (R15).

    ``region`` is a free string here; it is validated against the pricing
    snapshot at cost time, which downgrades rather than raises (R24).
    """

    title: str
    overview: str
    region: str
    components: list[ArchitectureComponent] = Field(min_length=1)
    well_architected: WellArchitectedReview


# --- Prompt vocabulary (R8) -------------------------------------------------


class DesignVocabulary(BaseModel):
    """The snapshot-derived value lists the DESIGN prompt enumerates (R8).

    Sorted and de-duplicated on construction so a prompt built from a given
    vocabulary is byte-stable regardless of how the lists were assembled.

    Until the pricing snapshot lands (increment 3) the values come from
    :mod:`draftsmith.stages.vocabulary`; the type is the seam that snapshot
    wiring plugs into without touching any stage.
    """

    model_config = ConfigDict(frozen=True)

    regions: list[str] = Field(min_length=1)
    ec2_instance_types: list[str] = []
    ebs_volume_types: list[str] = []
    rds_engine_classes: list[str] = []
    lb_types: list[str] = []

    @model_validator(mode="after")
    def _sorted_and_unique(self) -> DesignVocabulary:
        for field in (
            "regions",
            "ec2_instance_types",
            "ebs_volume_types",
            "rds_engine_classes",
            "lb_types",
        ):
            value: list[str] = getattr(self, field)
            object.__setattr__(self, field, sorted(set(value)))
        return self


# --- Session (R10, R16) -----------------------------------------------------


class Stage(Protocol):
    """One structured stage: builds its request, names its output model (R8).

    Defined here — rather than in ``stages/base.py``, which re-exports it —
    because the engine must reference the type while ``core`` may not import
    ``stages`` (R44). Protocols are structural, so the concrete stages satisfy
    it without importing anything from ``core.engine``.
    """

    @property
    def stage_id(self) -> StageId:
        """Which stage this is; also the label on any raised ``StageError``."""
        ...

    @property
    def output_model(self) -> type[BaseModel]:
        """The model the tool call must validate against (R3)."""
        ...

    def request_parts(self, session: Session) -> RequestParts:
        """Build this stage's prompt and messages from session state."""
        ...


class Session(BaseModel):
    """One design conversation's whole state.

    The engine never mutates a stored session: it works on a deep copy and the
    caller swaps it in only when the request's entire stage chain succeeded
    (R16, R37).
    """

    session_id: str
    stage: StageId = StageId.INTERVIEW
    transcript: list[Message] = []
    requirements: RequirementsSpec = RequirementsSpec()
    interview_turns: int = 0
    candidates: CandidateSet | None = None
    selection: Selection | None = None
    design: FinalDesign | None = None
