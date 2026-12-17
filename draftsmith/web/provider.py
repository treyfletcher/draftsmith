"""Provider selection: wiring only, and the only environment read there is (R43).

``create_app`` takes its client as an argument and reads nothing (R32). This
module is the seam above it: it turns three environment variables into an
:class:`~draftsmith.llm.client.LLMClient` and hands it to the factory.

===========================  ===================================================
``DRAFTSMITH_PROVIDER``      ``fixture`` (default) | ``bedrock`` | ``anthropic``
``DRAFTSMITH_MODEL``         the model id, required for the two real providers
``AWS_REGION``               read by the AWS chain itself, for ``bedrock``
===========================  ===================================================

**Fail fast.** Selecting a real provider whose SDK, credentials or model id are
missing raises :class:`ProviderConfigError` here, while the process is starting
— never at the first request, when a user is already mid-interview (R43). The
message is a sanitized single line naming *what* is missing: a package, a
variable name, or a credential chain. It never contains the value of any
environment variable, because no value is ever interpolated into it (R42).

``fixture`` selects :class:`DemoLLMClient`, a canned local model that needs no
credentials and contacts nothing, so the README quickstart runs on a clean
checkout (T14). It is a demo prop, not a provider: it does not read the user's
answers, and it says so in the transcript and in the deliverables it produces.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any, Final

from fastapi import FastAPI

from draftsmith.adapters import ProviderUnavailableError
from draftsmith.llm.client import (
    LLMClient,
    LLMError,
    LLMRequest,
    LLMResponse,
    LLMResponseError,
    ToolCall,
    single_line,
)
from draftsmith.web.app import create_app
from draftsmith.web.store import InMemorySessionStore, SessionStore

#: The three variables R43 pins. Nothing else in the package reads an env var.
PROVIDER_ENV: Final = "DRAFTSMITH_PROVIDER"
MODEL_ENV: Final = "DRAFTSMITH_MODEL"
REGION_ENV: Final = "AWS_REGION"

FIXTURE_PROVIDER: Final = "fixture"
BEDROCK_PROVIDER: Final = "bedrock"
ANTHROPIC_PROVIDER: Final = "anthropic"

#: The closed provider set, in the order error messages list it.
PROVIDERS: Final[tuple[str, ...]] = (FIXTURE_PROVIDER, BEDROCK_PROVIDER, ANTHROPIC_PROVIDER)
DEFAULT_PROVIDER: Final = FIXTURE_PROVIDER

#: Longest startup error line (R42's cap, applied here too).
MAX_STARTUP_MESSAGE_CHARS = 200


class ProviderConfigError(RuntimeError):
    """Startup wiring cannot build the selected provider (R43).

    The message is a sanitized single line naming what is missing. Values of
    environment variables are never part of it: only variable *names*, package
    names, and the adapter's own summaries reach here (R42).
    """

    def __init__(self, message: str) -> None:
        flattened = single_line(message)[:MAX_STARTUP_MESSAGE_CHARS]
        super().__init__(flattened)
        self.message = flattened


# --- The no-credentials demo model (T14 quickstart) --------------------------

#: How the demo model learns which candidate the user picked: the SELECTION
#: prompt states it, exactly as it does for a real model, and R13 requires the
#: answer to echo it. Pinned here because a change to the prompt template must
#: change this line too.
CHOSEN_ID_PATTERN: Final = re.compile(r"^The user chose: (\S+)\s*$", re.MULTILINE)

#: How the demo model learns, at the DESIGN stage, which candidate was selected:
#: the design prompt states it as ``Selected option: <title> (<id>)``, exactly
#: as it does for a real model. Pinned for the same reason as the line above —
#: and a test renders the real template and matches this against it, so a
#: template change cannot silently turn every demo design into the fallback.
DESIGN_CHOSEN_ID_PATTERN: Final = re.compile(
    r"^Selected option: .*\((\S+)\)\s*$", re.MULTILINE
)

#: Said in the first note of every demo run, so the transcript, the architecture
#: document and the cost estimate all state plainly what produced them.
DEMO_DISCLOSURE: Final = (
    "Demo provider: answers are recorded but not interpreted; this architecture "
    "is a fixed sample for the approach you picked, not a design for your system."
)

DEMO_QUESTIONS: Final[tuple[str, ...]] = (
    "Welcome to the draftsmith demo. This run uses the built-in demo model, "
    "which needs no API keys and always offers the same two sample architectures. "
    "What are you hoping to build on AWS?",
    "Roughly how much traffic and how much data should it handle?",
    "What availability do you need, and which AWS region should it run in?",
)

DEMO_TURN_NOTES: Final[tuple[tuple[str, ...], ...]] = (
    (DEMO_DISCLOSURE,),
    ("A small web application with a persistent data store",),
    ("Should survive the loss of a single availability zone",),
    ("Modest traffic to start with",),
)

DEMO_REGION: Final = "us-east-1"

DEMO_CANDIDATES: Final[dict[str, Any]] = {
    "options": [
        {
            "id": "three-tier",
            "title": "Classic three-tier on EC2 and RDS",
            "summary": (
                "An Application Load Balancer fronts a pair of EC2 application servers in "
                "private subnets, backed by a Multi-AZ PostgreSQL RDS instance."
            ),
            "tradeoffs": [
                "You patch and operate the EC2 fleet yourself",
                "The baseline cost is paid around the clock, even at low traffic",
            ],
        },
        {
            "id": "serverless",
            "title": "Serverless API on Lambda and DynamoDB",
            "summary": (
                "Requests are served by Lambda functions over a DynamoDB table, with S3 "
                "for static assets and no servers to manage."
            ),
            "tradeoffs": [
                "Relational queries have to be modelled as key-value access patterns",
                "Cold starts add latency to infrequent requests",
            ],
        },
    ]
}

THREE_TIER_DESIGN: Final[dict[str, Any]] = {
    "title": "Sample three-tier web application (draftsmith demo)",
    "overview": (
        "This design is the demo provider's fixed three-tier sample: an Application Load "
        "Balancer in public subnets forwards to two t3.medium EC2 instances spread across two "
        "availability zones, which read and write a Multi-AZ PostgreSQL RDS instance on "
        "gp3 storage. A NAT gateway gives the private subnets outbound access. Run "
        "draftsmith against Bedrock or the Anthropic API to get a design for your own "
        "system."
    ),
    "region": DEMO_REGION,
    "components": [
        {
            "kind": "load_balancer",
            "name": "public ALB",
            "summary": "Terminates HTTPS and spreads traffic across the application tier",
            "lb_type": "application",
        },
        {
            "kind": "ec2_instance",
            "name": "application tier",
            "summary": "Two application servers, one per availability zone",
            "instance_type": "t3.medium",
            "count": 2,
        },
        {
            "kind": "ebs_volume",
            "name": "application root volumes",
            "summary": "One root volume per application server",
            "volume_type": "gp3",
            "size_gb": 30,
            "count": 2,
        },
        {
            "kind": "rds_instance",
            "name": "primary database",
            "summary": "Multi-AZ PostgreSQL instance holding the application's data",
            "engine": "postgres",
            "instance_class": "db.t3.medium",
            "multi_az": True,
            "storage_type": "gp3",
            "allocated_storage_gb": 100,
        },
        {
            "kind": "nat_gateway",
            "name": "outbound NAT",
            "summary": "Outbound internet access for the private subnets",
            "count": 1,
        },
        {
            "kind": "other",
            "name": "demo disclosure",
            "summary": "Marks this document as demo output",
            "description": DEMO_DISCLOSURE,
        },
    ],
    "well_architected": {
        "operational_excellence": {
            "notes": (
                "Deployments are immutable AMI replacements behind the load balancer; logs "
                "and metrics go to CloudWatch."
            ),
            "risks": ["No runbook exists for a failed database failover"],
        },
        "security": {
            "notes": (
                "Application servers sit in private subnets and reach the internet only "
                "through the NAT gateway; the database is reachable only from the "
                "application security group."
            ),
            "risks": ["Secrets management is not addressed in this sample"],
        },
        "reliability": {
            "notes": (
                "Two availability zones and a Multi-AZ database survive the loss of one AZ."
            ),
            "risks": ["A single NAT gateway is itself an AZ-local dependency"],
        },
        "performance_efficiency": {
            "notes": "t3.medium instances suit steady, modest load; scale out behind the ALB.",
            "risks": ["Burstable instances can exhaust CPU credits under sustained load"],
        },
        "cost_optimization": {
            "notes": (
                "The bill is dominated by the always-on instances, the Multi-AZ database "
                "and the NAT gateway."
            ),
            "risks": ["Nothing scales to zero, so idle time is paid for in full"],
        },
    },
}


SERVERLESS_DESIGN: Final[dict[str, Any]] = {
    "title": "Sample serverless API (draftsmith demo)",
    "overview": (
        "This design is the demo provider's fixed serverless sample: an API Gateway HTTP "
        "API invokes Lambda functions that read and write an on-demand DynamoDB table, "
        "with an S3 bucket for static assets and uploads. Nothing runs while nothing is "
        "requested. The request and storage volumes are illustrative sample figures, "
        "not estimates drawn from your answers. Run draftsmith against Bedrock or the "
        "Anthropic API to get a design for your own system."
    ),
    "region": DEMO_REGION,
    "components": [
        {
            "kind": "other",
            "name": "HTTP API",
            "summary": "Routes HTTPS requests to the Lambda functions",
            "description": (
                "Amazon API Gateway HTTP API in front of the Lambda functions. API "
                "Gateway is not one of the priced component kinds, so it is reported "
                "as unpriced."
            ),
        },
        {
            "kind": "lambda_function",
            "name": "API handlers",
            "summary": "Request handlers; sample volume of one million invocations a month",
            "memory_mb": 512,
            "est_invocations_per_month": 1_000_000,
            "avg_duration_ms": 120,
        },
        {
            "kind": "dynamodb_table",
            "name": "application table",
            "summary": "On-demand table holding the application's data",
            "est_reads_per_month": 3_000_000,
            "est_writes_per_month": 1_000_000,
            "est_storage_gb": 5,
        },
        {
            "kind": "s3_bucket",
            "name": "assets bucket",
            "summary": "Static assets and uploaded files",
            "est_storage_gb": 10,
        },
        {
            "kind": "other",
            "name": "demo disclosure",
            "summary": "Marks this document as demo output",
            "description": DEMO_DISCLOSURE,
        },
    ],
    "well_architected": {
        "operational_excellence": {
            "notes": (
                "There are no servers to patch; functions are deployed as versioned "
                "packages and logs and metrics go to CloudWatch."
            ),
            "risks": ["Distributed tracing across functions is not set up in this sample"],
        },
        "security": {
            "notes": (
                "Each function runs under its own IAM role scoped to the table and the "
                "bucket; the table and the bucket are encrypted at rest."
            ),
            "risks": ["Authentication on the HTTP API is not addressed in this sample"],
        },
        "reliability": {
            "notes": (
                "Lambda, DynamoDB and S3 are regional services that already span "
                "availability zones."
            ),
            "risks": ["Account concurrency limits can throttle a sudden traffic spike"],
        },
        "performance_efficiency": {
            "notes": "Capacity follows demand automatically for the functions and the table.",
            "risks": ["Cold starts add latency to infrequent requests"],
        },
        "cost_optimization": {
            "notes": (
                "Every component is billed per request or per gigabyte stored, so an idle "
                "system costs close to nothing."
            ),
            "risks": ["Per-request pricing overtakes fixed capacity at sustained high volume"],
        },
    },
}

#: One fixed design per demo candidate, keyed by candidate id. The DESIGN stage
#: answers with the one the user selected; a test requires this mapping's keys
#: to equal the candidate ids, so a candidate cannot be offered without a
#: design behind it.
DEMO_DESIGNS: Final[dict[str, dict[str, Any]]] = {
    "three-tier": THREE_TIER_DESIGN,
    "serverless": SERVERLESS_DESIGN,
}


class DemoLLMClient:
    """The no-credentials client behind ``DRAFTSMITH_PROVIDER=fixture`` (T14).

    A canned local model, not a provider: it opens no socket, reads no
    environment, and answers from the constants above. It satisfies
    :class:`~draftsmith.llm.client.LLMClient` structurally and is deterministic
    — the same request always produces the same response, so the quickstart's
    deliverables are byte-identical run to run (R46).

    It is *stateless*: the interview turn number is derived from the transcript
    the engine replays on every call (R10), so concurrent sessions never see
    each other's progress, and the chosen candidate id is read out of the
    SELECTION prompt exactly as a real model would read it (R13). The DESIGN
    stage reads it the same way from the design prompt and answers with that
    candidate's design, so the choice the user makes is the design they get.
    """

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Answer the forced tool with a canned payload."""
        tool = request.tool_choice
        if tool == "interview_turn":
            payload = self._interview_turn(request)
        elif tool == "candidate_set":
            payload = DEMO_CANDIDATES
        elif tool == "selection":
            payload = self._selection(request)
        elif tool == "final_design":
            payload = self._final_design(request)
        else:  # pragma: no cover - a stage the demo model does not know
            raise LLMResponseError("the demo provider has no canned answer for that tool")
        return LLMResponse(
            tool_calls=[ToolCall(name=tool, input=payload)],
            stop_reason="tool_use",
        )

    def _interview_turn(self, request: LLMRequest) -> dict[str, Any]:
        """One scripted interview turn, numbered from the replayed transcript.

        Turn *n* is one more than the number of assistant turns the engine
        replayed, so the count is per session and needs no client state. The
        last scripted turn completes the interview; the R11 cap would end it
        anyway if the sequence were ever extended past eight.
        """
        asked = sum(1 for message in request.messages if message.role == "assistant")
        index = min(asked, len(DEMO_TURN_NOTES) - 1)
        notes = list(DEMO_TURN_NOTES[index])
        if index < len(DEMO_QUESTIONS):
            return {
                "notes": notes,
                "assumptions": [],
                "question": DEMO_QUESTIONS[index],
                "complete": False,
            }
        return {
            "notes": notes,
            "assumptions": ["The demo model asked a fixed set of questions and read no answers"],
            "question": None,
            "complete": True,
            "region": DEMO_REGION,
        }

    def _selection(self, request: LLMRequest) -> dict[str, Any]:
        """Echo the chosen candidate id back with a canned rationale (R13).

        The id is read from the SELECTION prompt, which states it in one pinned
        line. If that line ever goes missing the first demo candidate is used —
        a wrong echo is a validation failure, not a crash, and it takes the R4
        repair path like any other.
        """
        match = CHOSEN_ID_PATTERN.search(request.system)
        chosen = match.group(1) if match else str(DEMO_CANDIDATES["options"][0]["id"])
        return {
            "candidate_id": chosen,
            "rationale": (
                "The demo provider does not weigh your answers, so this rationale is "
                "illustrative: the option you chose is carried through to the "
                "design, the cost estimate and the Terraform skeleton so you can see the "
                "whole pipeline end to end. Point DRAFTSMITH_PROVIDER at bedrock or "
                "anthropic for a real recommendation."
            ),
        }

    def _final_design(self, request: LLMRequest) -> dict[str, Any]:
        """The fixed design for the candidate the user selected.

        The id is read from the DESIGN prompt's ``Selected option`` line. If
        that line ever goes missing, or names an id with no design, the first
        candidate's design is used — the same fallback as ``_selection`` — and
        never a crash.
        """
        match = DESIGN_CHOSEN_ID_PATTERN.search(request.system)
        fallback = str(DEMO_CANDIDATES["options"][0]["id"])
        chosen = match.group(1) if match else fallback
        return DEMO_DESIGNS.get(chosen, DEMO_DESIGNS[fallback])


# --- Provider selection (R43) ------------------------------------------------


def resolve_provider(environ: Mapping[str, str]) -> str:
    """The provider named by ``DRAFTSMITH_PROVIDER``, defaulting to ``fixture``.

    Raises:
        ProviderConfigError: the variable names something outside the closed
            set. The message lists the legal values and never repeats the
            value supplied, which could be anything at all (R42).
    """
    raw = environ.get(PROVIDER_ENV, "").strip()
    if not raw:
        return DEFAULT_PROVIDER
    if raw not in PROVIDERS:
        raise ProviderConfigError(
            f"{PROVIDER_ENV} must be one of: {', '.join(PROVIDERS)}"
        )
    return raw


def _required_model(environ: Mapping[str, str], provider: str) -> str:
    model = environ.get(MODEL_ENV, "").strip()
    if not model:
        raise ProviderConfigError(
            f"{PROVIDER_ENV}={provider} requires {MODEL_ENV} to name a model id"
        )
    return model


def build_llm_client(environ: Mapping[str, str] | None = None) -> LLMClient:
    """Build the client the environment selects (R43).

    Args:
        environ: the mapping to read; defaults to the process environment.

    Returns:
        An :class:`~draftsmith.llm.client.LLMClient`: :class:`DemoLLMClient` for
        ``fixture``, or the adapter for the selected provider, already
        constructed — which means its SDK is importable and its credentials
        resolved.

    Raises:
        ProviderConfigError: the provider name is unknown, the model id is
            missing, the SDK is not installed, or credentials are absent. One
            sanitized line, naming what is missing (R42, R43).
    """
    source = environ if environ is not None else os.environ
    provider = resolve_provider(source)
    if provider == FIXTURE_PROVIDER:
        return DemoLLMClient()

    model = _required_model(source, provider)
    missing = ""
    try:
        if provider == BEDROCK_PROVIDER:
            # Imported here, not at module scope, so selecting another provider
            # never touches the adapter or its optional SDK (R40).
            from draftsmith.adapters.bedrock import create_client as create_bedrock

            region = source.get(REGION_ENV, "").strip() or None
            return create_bedrock(model, region)

        from draftsmith.adapters.anthropic import create_client as create_anthropic

        return create_anthropic(model)
    except (ProviderUnavailableError, LLMError) as exc:
        # Both carry sanitized single-line messages already (R42); re-raising as
        # one startup type means the entry point has a single thing to catch.
        missing = str(exc)
    except ImportError:
        # The SDK is installed but unimportable. Its own message is not repeated:
        # nothing from outside this module reaches a startup line (R42).
        missing = "the provider SDK is installed but could not be imported"
    # Raised after the handler returns, so no SDK exception is reachable from
    # the startup error either (A-k1).
    raise ProviderConfigError(f"{PROVIDER_ENV}={provider}: {missing}")


def create_app_from_env(
    environ: Mapping[str, str] | None = None,
    store: SessionStore | None = None,
) -> FastAPI:
    """Build the app around the provider the environment selects (R32, R43).

    The ``uvicorn --factory`` target and what :mod:`draftsmith.web.__main__`
    calls. Every failure it can raise is a :class:`ProviderConfigError` raised
    *before* the app exists, so a misconfigured provider can never surface
    mid-session.
    """
    return create_app(build_llm_client(environ), store or InMemorySessionStore())
