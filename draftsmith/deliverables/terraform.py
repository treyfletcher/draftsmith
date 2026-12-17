"""Terraform skeleton renderer: kind -> template registry (R27-R30).

HCL is never produced by an LLM (R27): each component kind maps to a
deterministic pure-Python template, and the rendered skeleton is a fixed
function of the design model alone.

Engine-derived text reaches HCL through exactly two doors:

* the identifier produced by the R28 slug pipeline, asserted against
  ``^[a-z][a-z0-9_]{0,62}$`` before rendering — a mismatch raises
  :class:`~draftsmith.core.errors.DeliverableError` rather than emitting it;
* a sanitized single-line ``# `` comment (R29).

Everything else in an attribute value is either a closed-enum/typed field that
already validated against the R14 model, a Terraform variable reference, or a
constant. Kind ``other`` gets a marked stub comment block and no ``resource``
block at all (R27).

Output is pre-formatted the way ``terraform fmt`` writes it — two-space
indents, ``=`` aligned within each run of consecutive assignments — so
``terraform fmt -check`` passes (R30).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from draftsmith.core.errors import DeliverableError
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
    OtherComponent,
    RdsInstanceComponent,
    S3BucketComponent,
    SqsQueueComponent,
)

#: The R28 contract every emitted identifier must satisfy.
IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
MAX_IDENTIFIER_LENGTH = 63

#: R29: engine-derived comment text is truncated to this many characters.
MAX_COMMENT_CHARS = 200

#: Characters that would break a comment out onto a new line (R29).
_NEWLINES = frozenset("\n\r\v\f\x85\u2028\u2029")

#: An AWS region token; a design region that fails this never reaches HCL.
REGION_TOKEN = re.compile(r"^[a-z0-9-]{1,32}$")

TERRAFORM_REQUIRED_VERSION = ">= 1.5.0"
AWS_PROVIDER_VERSION = "~> 5.0"

#: Zip entry names, in the R30 order.
VERSIONS_TF = "terraform/versions.tf"
VARIABLES_TF = "terraform/variables.tf"
MAIN_TF = "terraform/main.tf"


# --- R28: identifier slugging ------------------------------------------------


def slug(name: str, index: int) -> str:
    """One component name -> a candidate Terraform identifier (R28).

    Lowercase; every character outside ``[a-z0-9]`` becomes ``_``; runs of
    ``_`` collapse; leading/trailing ``_`` are stripped; an empty result or one
    not starting with ``[a-z]`` is prefixed ``c_`` (``c_<index>`` when empty);
    the result is truncated to 63 characters. Deduplication happens across the
    design in :func:`identifiers`.
    """
    lowered = name.lower()
    replaced = "".join(char if char.isascii() and char.isalnum() else "_" for char in lowered)
    collapsed = re.sub(r"_+", "_", replaced).strip("_")
    if not collapsed:
        candidate = f"c_{index}"
    elif not collapsed[0].isascii() or not collapsed[0].isalpha():
        candidate = f"c_{collapsed}"
    else:
        candidate = collapsed
    return candidate[:MAX_IDENTIFIER_LENGTH]


def identifiers(components: Sequence[ArchitectureComponent]) -> list[str]:
    """Slug every component and de-duplicate in component order (R28).

    Collisions take ``_2``, ``_3``, … . The suffix is appended to a base
    trimmed to keep the identifier within 63 characters, so dedup cannot
    manufacture an over-long identifier — the R28 invariant stays true by
    construction, and :func:`assert_identifier` proves it anyway.
    """
    used: set[str] = set()
    out: list[str] = []
    for index, component in enumerate(components):
        base = slug(component.name, index)
        candidate = base
        suffix_number = 1
        while candidate in used:
            suffix_number += 1
            suffix = f"_{suffix_number}"
            trimmed = base[: MAX_IDENTIFIER_LENGTH - len(suffix)].rstrip("_")
            if not trimmed:
                trimmed = f"c_{index}"[: MAX_IDENTIFIER_LENGTH - len(suffix)]
            candidate = f"{trimmed}{suffix}"
        assert_identifier(candidate)
        used.add(candidate)
        out.append(candidate)
    return out


def assert_identifier(identifier: str) -> None:
    """Fail closed if an identifier would not match R28's pattern.

    Unreachable by construction; enforced anyway so no future template change
    can smuggle engine-derived text into HCL. The message never echoes the
    offending text.
    """
    # fullmatch, not match: Python's `$` also matches just before a trailing
    # newline, so `match` would accept "a\n" — precisely the smuggling shape
    # this guard exists to stop (BUG-7).
    if not IDENTIFIER_PATTERN.fullmatch(identifier):
        raise DeliverableError(
            "refusing to render a Terraform identifier that does not match "
            "^[a-z][a-z0-9_]{0,62}$"
        )


# --- R29: comment sanitization -------------------------------------------------


def comment(text: str) -> str:
    """One engine-derived string as a single sanitized ``# `` comment line (R29).

    Newlines become spaces, other non-printable characters are stripped, and
    the text is truncated to 200 characters — so free text can never start a
    new HCL line or leave the comment.
    """
    cleaned: list[str] = []
    for char in text:
        if char in _NEWLINES:
            cleaned.append(" ")
        elif char.isprintable():
            cleaned.append(char)
    flattened = "".join(cleaned)[:MAX_COMMENT_CHARS]
    return f"# {flattened}".rstrip()


# --- HCL emission helpers (terraform fmt shape) ---------------------------------


def assignments(pairs: Sequence[tuple[str, str]]) -> list[str]:
    """A run of assignments with ``=`` aligned, as ``terraform fmt`` writes it."""
    if not pairs:
        return []
    width = max(len(key) for key, _ in pairs)
    return [f"{key.ljust(width)} = {value}" for key, value in pairs]


def block(header: str, body: Sequence[str]) -> list[str]:
    """A ``header { … }`` block with its body indented two spaces."""
    return [f"{header} {{", *[f"  {line}" if line else "" for line in body], "}"]


def quoted(value: str) -> str:
    """A double-quoted HCL string. Only ever called with closed-enum/constant text."""
    return f'"{value}"'


# --- R27: the per-kind template registry ----------------------------------------

#: A template renders one component into HCL lines, given its R28 identifier.
TemplateFn = Callable[[ArchitectureComponent, str], list[str]]

# Invariant (BUG-6): a template that references ``count.index`` MUST also emit
# the ``count`` meta-argument, for every count including the model default of 1
# — Terraform rejects ``count.index`` in a non-counted block ("Reference to
# 'count' in non-counted context"), which would make the skeleton invalid for
# an ordinary single-instance design. ``count`` is emitted unconditionally so
# the two always travel together and the rendered shape is uniform.


def _resource(kind: str, identifier: str, pairs: Sequence[tuple[str, str]]) -> list[str]:
    return block(f'resource "{kind}" {quoted(identifier)}', assignments(pairs))


def _ec2_instance(component: ArchitectureComponent, identifier: str) -> list[str]:
    assert isinstance(component, Ec2InstanceComponent)
    pairs = [
        ("ami", "var.ami_id"),
        ("instance_type", quoted(component.instance_type)),
        ("subnet_id", "element(var.subnet_ids, count.index)"),
    ]
    pairs.insert(0, ("count", str(component.count)))
    return _resource("aws_instance", identifier, pairs)


def _ebs_volume(component: ArchitectureComponent, identifier: str) -> list[str]:
    assert isinstance(component, EbsVolumeComponent)
    pairs = [
        ("availability_zone", "element(var.availability_zones, count.index)"),
        ("size", str(component.size_gb)),
        ("type", quoted(component.volume_type)),
    ]
    pairs.insert(0, ("count", str(component.count)))
    return _resource("aws_ebs_volume", identifier, pairs)


def _rds_instance(component: ArchitectureComponent, identifier: str) -> list[str]:
    assert isinstance(component, RdsInstanceComponent)
    pairs = [
        ("allocated_storage", str(component.allocated_storage_gb)),
        ("db_subnet_group_name", "var.db_subnet_group_name"),
        ("engine", quoted(component.engine)),
        ("identifier", quoted(identifier.replace("_", "-"))),
        ("instance_class", quoted(component.instance_class)),
        ("manage_master_user_password", "true"),
        ("multi_az", "true" if component.multi_az else "false"),
        ("skip_final_snapshot", "true"),
        ("storage_type", quoted(component.storage_type)),
        ("username", "var.db_username"),
    ]
    return _resource("aws_db_instance", identifier, pairs)


def _nat_gateway(component: ArchitectureComponent, identifier: str) -> list[str]:
    assert isinstance(component, NatGatewayComponent)
    pairs = [
        ("allocation_id", "element(var.nat_eip_allocation_ids, count.index)"),
        ("subnet_id", "element(var.public_subnet_ids, count.index)"),
    ]
    pairs.insert(0, ("count", str(component.count)))
    return _resource("aws_nat_gateway", identifier, pairs)


def _load_balancer(component: ArchitectureComponent, identifier: str) -> list[str]:
    assert isinstance(component, LoadBalancerComponent)
    pairs = [
        ("internal", "false"),
        ("load_balancer_type", quoted(component.lb_type)),
        ("subnets", "var.public_subnet_ids"),
    ]
    return _resource("aws_lb", identifier, pairs)


def _lambda_function(component: ArchitectureComponent, identifier: str) -> list[str]:
    assert isinstance(component, LambdaFunctionComponent)
    pairs = [
        ("filename", "var.lambda_package_path"),
        ("function_name", quoted(identifier)),
        ("handler", "var.lambda_handler"),
        ("memory_size", str(component.memory_mb)),
        ("role", "var.lambda_execution_role_arn"),
        ("runtime", "var.lambda_runtime"),
    ]
    return _resource("aws_lambda_function", identifier, pairs)


def _dynamodb_table(component: ArchitectureComponent, identifier: str) -> list[str]:
    assert isinstance(component, DynamodbTableComponent)
    body = [
        *assignments(
            [
                ("billing_mode", quoted("PAY_PER_REQUEST")),
                ("hash_key", quoted("id")),
                ("name", quoted(identifier)),
            ]
        ),
        "",
        *block("attribute", assignments([("name", quoted("id")), ("type", quoted("S"))])),
    ]
    return block(f'resource "aws_dynamodb_table" {quoted(identifier)}', body)


def _s3_bucket(component: ArchitectureComponent, identifier: str) -> list[str]:
    assert isinstance(component, S3BucketComponent)
    # No bucket name is emitted: names are globally unique and would be the one
    # place a component name could reach an HCL value. Terraform generates one.
    return _resource("aws_s3_bucket", identifier, [("force_destroy", "false")])


def _sqs_queue(component: ArchitectureComponent, identifier: str) -> list[str]:
    assert isinstance(component, SqsQueueComponent)
    is_fifo = component.queue_type == "fifo"
    pairs = [("name", quoted(f"{identifier}.fifo" if is_fifo else identifier))]
    if is_fifo:
        pairs.append(("fifo_queue", "true"))
    return _resource("aws_sqs_queue", identifier, pairs)


def _other(component: ArchitectureComponent, identifier: str) -> list[str]:
    """Kind ``other``: a clearly marked stub, never a ``resource`` block (R27)."""
    assert isinstance(component, OtherComponent)
    return [
        f"# STUB: no Terraform template for component {identifier} (kind: other).",
        comment(f"Described as: {component.description}"),
        "# Add the appropriate resource block by hand.",
    ]


#: Kind -> template (R27). Adding a kind is one entry here.
TEMPLATES: dict[ComponentKind, TemplateFn] = {
    ComponentKind.EC2_INSTANCE: _ec2_instance,
    ComponentKind.EBS_VOLUME: _ebs_volume,
    ComponentKind.RDS_INSTANCE: _rds_instance,
    ComponentKind.NAT_GATEWAY: _nat_gateway,
    ComponentKind.LOAD_BALANCER: _load_balancer,
    ComponentKind.LAMBDA_FUNCTION: _lambda_function,
    ComponentKind.DYNAMODB_TABLE: _dynamodb_table,
    ComponentKind.S3_BUCKET: _s3_bucket,
    ComponentKind.SQS_QUEUE: _sqs_queue,
    ComponentKind.OTHER: _other,
}


# --- R30: the three files ---------------------------------------------------------


def render_versions_tf() -> str:
    """``versions.tf``: pinned Terraform and AWS provider constraints (R30)."""
    # `required_providers` takes attribute syntax (`aws = { … }`), not a
    # nested block, so this is an assignment whose value is an object.
    provider = block(
        "aws =",
        assignments(
            [("source", quoted("hashicorp/aws")), ("version", quoted(AWS_PROVIDER_VERSION))]
        ),
    )
    lines = [
        *block(
            "terraform",
            [
                *assignments([("required_version", quoted(TERRAFORM_REQUIRED_VERSION))]),
                "",
                *block("required_providers", provider),
            ],
        ),
        "",
        *block("provider \"aws\"", assignments([("region", "var.region")])),
    ]
    return "\n".join(lines) + "\n"


def _variable(name: str, description: str, type_: str, default: str | None) -> list[str]:
    pairs = [("description", quoted(description)), ("type", type_)]
    if default is not None:
        pairs.append(("default", default))
    return block(f"variable {quoted(name)}", assignments(pairs))


def render_variables_tf(design: FinalDesign) -> str:
    """``variables.tf``: the region plus the placeholders the templates use (R30).

    The region default is emitted only when the design's region is a plain
    region token; anything else would put engine-derived free text in an HCL
    value (R29), so it is left to the operator with a note instead.

    That note names the rejected region inside a sanitized ``#`` comment
    (R29's sanctioned door), mirroring how R24 reports an unsupported region
    in the cost estimate: honest and marked, rather than quietly missing. The
    operator can therefore see what the design asked for without opening
    another document, and the value still never reaches HCL.
    """
    kinds = {component.kind for component in design.components}
    # fullmatch for the same reason as assert_identifier (BUG-7): a region of
    # "us-east-1\n..." must not pass a token check and reach an HCL value.
    region_valid = bool(REGION_TOKEN.fullmatch(design.region))
    lines: list[str] = _variable(
        "region",
        "AWS region for every resource in this skeleton.",
        "string",
        quoted(design.region) if region_valid else None,
    )
    if not region_valid:
        lines = [
            "# The design's region was rejected as not a valid region token, so no",
            "# default is set; pass -var region=<region> when running Terraform.",
            comment(f"Region the design requested: {design.region}"),
            *lines,
        ]

    needed: list[tuple[str, str, str, str | None]] = []
    if ComponentKind.EC2_INSTANCE in kinds:
        needed.append(("ami_id", "AMI id for the EC2 instances.", "string", None))
        needed.append(
            ("subnet_ids", "Private subnet ids for the EC2 instances.", "list(string)", None)
        )
    if ComponentKind.EBS_VOLUME in kinds:
        needed.append(
            (
                "availability_zones",
                "Availability zones for the EBS volumes.",
                "list(string)",
                None,
            )
        )
    if ComponentKind.RDS_INSTANCE in kinds:
        needed.append(
            ("db_subnet_group_name", "DB subnet group for the databases.", "string", None)
        )
        needed.append(("db_username", "Master username for the databases.", "string", None))
    if ComponentKind.NAT_GATEWAY in kinds:
        needed.append(
            (
                "nat_eip_allocation_ids",
                "Elastic IP allocation ids for the NAT gateways.",
                "list(string)",
                None,
            )
        )
    if kinds & {ComponentKind.NAT_GATEWAY, ComponentKind.LOAD_BALANCER}:
        needed.append(
            ("public_subnet_ids", "Public subnet ids.", "list(string)", None)
        )
    if ComponentKind.LAMBDA_FUNCTION in kinds:
        needed.append(
            ("lambda_package_path", "Path to the Lambda deployment package.", "string", None)
        )
        needed.append(("lambda_handler", "Lambda handler entry point.", "string", None))
        needed.append(("lambda_runtime", "Lambda runtime identifier.", "string", None))
        needed.append(
            (
                "lambda_execution_role_arn",
                "IAM role ARN the Lambda functions assume.",
                "string",
                None,
            )
        )

    for name, description, type_, default in needed:
        lines.append("")
        lines.extend(_variable(name, description, type_, default))
    return "\n".join(lines) + "\n"


def render_main_tf(design: FinalDesign) -> str:
    """``main.tf``: every component's resource block, in component order (R30)."""
    lines: list[str] = []
    for component, identifier in zip(
        design.components, identifiers(design.components), strict=True
    ):
        assert_identifier(identifier)
        if lines:
            lines.append("")
        # The component's name and summary are engine-derived, so they appear
        # only here, as sanitized single-line comments (R29).
        lines.append(comment(f"{component.kind.value}: {component.name}"))
        if component.summary:
            lines.append(comment(component.summary))
        lines.extend(TEMPLATES[component.kind](component, identifier))
    return "\n".join(lines) + "\n"


def render_skeleton(design: FinalDesign) -> dict[str, str]:
    """The three skeleton files keyed by their zip entry name, in R30 order."""
    return {
        VERSIONS_TF: render_versions_tf(),
        VARIABLES_TF: render_variables_tf(design),
        MAIN_TF: render_main_tf(design),
    }
