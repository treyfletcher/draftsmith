"""Scenario schema, loader, runner, structural checks, and the live gate (R17, R18).

A scenario file is an ordered ``FixtureLLMClient`` script expressed as stage
payloads plus the user's answers. :func:`run_scenario` turns it into a script,
drives :class:`~draftsmith.core.engine.Engine` end to end (opening turn ->
interview turns -> candidates -> selection -> design), and returns an
:class:`EvalRun` carrying the final session, a structured trace, and the
recording client. The structural helpers below return failure lists so a test
can assert ``not failures`` in one line; they never compare prose (R17).

Payload slots (``turn``, ``candidates``, ``selection``, ``design``) accept
either one payload or a list — a list scripts the entries in order, which is
how scenario (d) makes a stage first return an invalid payload and then a valid
one through the R4 repair path. Payloads are never validated on the way in.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from draftsmith.core.engine import Engine
from draftsmith.core.models import (
    CandidateSet,
    ComponentKind,
    DesignVocabulary,
    FinalDesign,
    InterviewTurn,
    Selection,
    Session,
    StageId,
    WellArchitectedReview,
)
from draftsmith.deliverables.cost import SnapshotSource, estimate
from draftsmith.llm.client import LLMClient, LLMError, LLMRequest, LLMResponse
from draftsmith.llm.fixture import FixtureLLMClient, tool_response
from draftsmith.pricing.snapshot import SnapshotPricingSource
from draftsmith.stages.provider import DefaultStageProvider
from draftsmith.stages.vocabulary import vocabulary_from_source

SCENARIO_DIR = Path(__file__).parent / "scenarios"

#: The four R17 scenarios, by file stem.
SCENARIO_NAMES = (
    "three_tier_web_app",
    "serverless_api",
    "vague_user_forced_complete",
    "repair_retry",
)

Payload = dict[str, Any]
PayloadSlot = Payload | list[Payload]

#: R18 gate: live replays run only when this is "1" AND provider credentials
#: are present; CI always deselects the ``live_eval`` marker as well.
LIVE_EVALS_ENV = "DRAFTSMITH_LIVE_EVALS"
PROVIDER_CREDENTIAL_VARS = ("ANTHROPIC_API_KEY", "AWS_ACCESS_KEY_ID", "AWS_PROFILE")


# --- Scenario schema ---------------------------------------------------------


class InterviewStep(BaseModel):
    """One LLM interview turn and, unless it is the last, the user's reply to it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    turn: PayloadSlot
    user_message: str | None = None


class Scenario(BaseModel):
    """A golden scenario: the scripted stage payloads plus the user's answers."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    description: str
    session_id: str
    interview: list[InterviewStep] = Field(min_length=1)
    candidates: PayloadSlot
    candidate_id: str
    selection: PayloadSlot
    design: PayloadSlot
    #: Documentation only: what the scenario is built to exercise.
    expects_forced_complete: bool = False
    expects_repair: bool = False


def load_scenario(name_or_path: str | Path) -> Scenario:
    """Load a scenario by R17 name (file stem under ``scenarios/``) or path."""
    path = Path(name_or_path)
    if not path.suffix:
        path = SCENARIO_DIR / f"{path.name}.json"
    return Scenario.model_validate(json.loads(path.read_text(encoding="utf-8")))


def load_all_scenarios() -> list[Scenario]:
    """All four R17 scenarios in their pinned order."""
    return [load_scenario(name) for name in SCENARIO_NAMES]


# --- Script assembly -----------------------------------------------------------


def _entries(model: type[BaseModel], slot: PayloadSlot) -> list[LLMResponse]:
    payloads = slot if isinstance(slot, list) else [slot]
    return [tool_response(model, payload) for payload in payloads]


def build_script(scenario: Scenario) -> list[LLMResponse | LLMError]:
    """The ordered ``FixtureLLMClient`` script the engine will consume.

    Typed as the fixture's script type so a test can append an ``LLMError``
    entry to inject a transport failure at any point (R5 through the engine).
    """
    script: list[LLMResponse | LLMError] = []
    for step in scenario.interview:
        script.extend(_entries(InterviewTurn, step.turn))
    script.extend(_entries(CandidateSet, scenario.candidates))
    script.extend(_entries(Selection, scenario.selection))
    script.extend(_entries(FinalDesign, scenario.design))
    return script


# --- Runner ----------------------------------------------------------------------


@dataclass(frozen=True)
class TraceEvent:
    """One engine call: what was invoked and the stage before/after it."""

    step: str
    stage_before: StageId | None
    stage_after: StageId
    llm_calls_so_far: int


class CallLog(Protocol):
    """The one thing :class:`EvalRun` needs of a client: what it was asked.

    A protocol rather than :class:`FixtureLLMClient` because a live replay
    drives a *real* adapter, and the grading checks read the call log. Typing
    this field as the fixture client is what let a live run be graded against
    an empty log — see :class:`_RecordingClient`.
    """

    calls: list[LLMRequest]


class _RecordingClient:
    """Any :class:`LLMClient`, plus the call log the structural checks read.

    ``run_scenario_live`` originally handed :class:`EvalRun` a fresh, undriven
    ``FixtureLLMClient`` "for its call log shape", so ``tool_sequence`` was
    always empty and ``check_stage_sequence`` reported ``tool tail []`` and
    ``0 interview calls`` for every live run. The assertion those runs make —
    ``structural_failures(run) == []`` — could therefore never pass. Recording
    the real client's requests is what makes the grading mean anything.
    """

    def __init__(self, inner: LLMClient) -> None:
        self._inner = inner
        self.calls: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.calls.append(request)
        return self._inner.complete(request)


@dataclass
class EvalRun:
    """Everything a structural assertion might want after a scenario ran."""

    scenario: Scenario
    session: Session
    client: CallLog
    vocabulary: DesignVocabulary
    trace: list[TraceEvent] = field(default_factory=list)

    @property
    def tool_sequence(self) -> list[str]:
        """The forced tool of every LLM request, in order (repairs included)."""
        return [request.tool_choice for request in self.client.calls]

    @property
    def stage_sequence(self) -> list[StageId]:
        """Distinct stages the session passed through, in order."""
        seen: list[StageId] = []
        for event in self.trace:
            for stage in (event.stage_before, event.stage_after):
                if stage is not None and (not seen or seen[-1] is not stage):
                    seen.append(stage)
        return seen

    @property
    def design(self) -> FinalDesign:
        assert self.session.design is not None, "scenario did not reach DESIGN"
        return self.session.design

    @property
    def candidates(self) -> CandidateSet:
        assert self.session.candidates is not None, "scenario did not reach CANDIDATES"
        return self.session.candidates


def default_source() -> SnapshotPricingSource:
    """The bundled snapshot: the vocabulary and the cost checks both use it."""
    return SnapshotPricingSource()


def run_scenario(
    scenario: Scenario | str | Path,
    source: SnapshotPricingSource | None = None,
) -> EvalRun:
    """Drive one scenario through the engine offline and return the run.

    Interview steps 0..n-2 must carry ``user_message`` (the answer that
    triggers the next turn); the last step is the turn that completes the
    interview — naturally, or by the R11 cap. Selection uses
    ``scenario.candidate_id``.
    """
    if not isinstance(scenario, Scenario):
        scenario = load_scenario(scenario)
    src = source if source is not None else default_source()
    vocabulary = vocabulary_from_source(src)
    client = FixtureLLMClient(build_script(scenario))
    engine = Engine(client, DefaultStageProvider(vocabulary))
    run = EvalRun(scenario=scenario, session=Session(session_id=scenario.session_id),
                  client=client, vocabulary=vocabulary)

    def record(step: str, before: StageId | None, session: Session) -> None:
        run.session = session
        run.trace.append(TraceEvent(step, before, session.stage, len(client.calls)))

    record("start_session", None, engine.start_session(scenario.session_id))
    for index, step in enumerate(scenario.interview[:-1]):
        if step.user_message is None:
            raise AssertionError(f"interview step {index} needs a user_message")
        before = run.session.stage
        advanced = engine.submit_message(run.session, step.user_message)
        record(f"submit_message[{index}]", before, advanced)
    if run.session.stage is StageId.SELECTION:
        before = run.session.stage
        completed = engine.select_candidate(run.session, scenario.candidate_id)
        record("select_candidate", before, completed)
    return run


# --- Structural checks (R17) -----------------------------------------------------


def check_stage_sequence(run: EvalRun, expect_repair: bool | None = None) -> list[str]:
    """INTERVIEW -> SELECTION -> COMPLETE traversed, with the pinned tool order.

    ``expect_repair`` defaults to the scenario's own ``expects_repair`` flag.
    A live replay passes ``False``: needing a repair is a property of the
    scripted payloads, and a real model that gets the payload right first time
    must not be graded as a failure (R18).
    """
    repair = run.scenario.expects_repair if expect_repair is None else expect_repair
    failures: list[str] = []
    if run.stage_sequence != [StageId.INTERVIEW, StageId.SELECTION, StageId.COMPLETE]:
        failures.append(f"stage sequence {[s.value for s in run.stage_sequence]}")
    tools = run.tool_sequence
    interview_calls = len([t for t in tools if t == "interview_turn"])
    tail = [t for t in tools if t != "interview_turn"]
    expected_tail = ["candidate_set", "selection", "final_design"]
    if repair:
        # The pinned order with exactly one stage repeated immediately (the R4
        # repair is a second call to the same stage): dropping one adjacent
        # duplicate must yield the expected tail. A set comparison here would
        # accept any order and any repeat (S17).
        if not _is_one_adjacent_repeat_of(tail, expected_tail):
            failures.append(f"tool tail with one adjacent repair expected, got {tail}")
    elif tail != expected_tail:
        failures.append(f"tool tail {tail}")
    if interview_calls < 1 or interview_calls > 8:
        failures.append(f"{interview_calls} interview calls")
    if run.session.stage is not StageId.COMPLETE:
        failures.append(f"final stage {run.session.stage.value}")
    return failures


def _is_one_adjacent_repeat_of(tail: list[str], expected: list[str]) -> bool:
    return len(tail) == len(expected) + 1 and any(
        tail[i] == tail[i + 1] and tail[:i] + tail[i + 1 :] == expected
        for i in range(len(tail) - 1)
    )


def check_candidate_count(run: EvalRun) -> list[str]:
    count = len(run.candidates.options)
    return [] if 2 <= count <= 3 else [f"{count} candidates"]


def check_kinds_closed(run: EvalRun) -> list[str]:
    closed = set(ComponentKind)
    return [
        f"component {c.name!r} has kind {c.kind!r}"
        for c in run.design.components
        if c.kind not in closed
    ]


def check_region_in_snapshot(run: EvalRun, source: SnapshotSource) -> list[str]:
    region = run.design.region
    return [] if region in source.supported_regions else [f"region {region!r} not in snapshot"]


def check_five_pillars(run: EvalRun) -> list[str]:
    review = run.design.well_architected
    missing = [p for p in WellArchitectedReview.model_fields if getattr(review, p, None) is None]
    return [f"missing pillar {p}" for p in missing]


def check_every_component_priced_or_unpriced(run: EvalRun, source: SnapshotSource) -> list[str]:
    """Every design component appears exactly once, priced or unpriced with a reason."""
    est = estimate(run.design, source)
    priced = [p.name for p in est.priced]
    unpriced = [u.name for u in est.unpriced]
    names = [c.name for c in run.design.components]
    failures: list[str] = []
    if sorted(priced + unpriced) != sorted(names):
        failures.append(f"priced {priced} + unpriced {unpriced} != components {names}")
    failures.extend(f"{u.name!r} unpriced without a reason" for u in est.unpriced if not u.reason)
    return failures


def check_forced_complete(run: EvalRun) -> list[str]:
    """Scenario (c): the R11 path was taken — 8 interview calls, flag, string last."""
    from draftsmith.core.engine import FORCED_COMPLETE_ASSUMPTION, MAX_INTERVIEW_TURNS

    failures: list[str] = []
    req = run.session.requirements
    if not req.forced_complete:
        failures.append("forced_complete is False")
    if run.session.interview_turns != MAX_INTERVIEW_TURNS:
        failures.append(f"{run.session.interview_turns} interview turns")
    if not req.assumptions or req.assumptions[-1] != FORCED_COMPLETE_ASSUMPTION:
        failures.append("forced-complete assumption string not last")
    return failures


def structural_failures(run: EvalRun, source: SnapshotSource | None = None) -> list[str]:
    """Every R17 structural check in one call; empty means the scenario passed.

    The offline grade: it holds the run to the scripted scenario's own
    expectations as well. :func:`provider_independent_failures` is the subset a
    live replay can fairly be graded on.
    """
    failures = provider_independent_failures(run, source, expect_repair=None)
    if run.scenario.expects_forced_complete:
        failures += check_forced_complete(run)
    return failures


def provider_independent_failures(
    run: EvalRun,
    source: SnapshotSource | None = None,
    *,
    expect_repair: bool | None = False,
) -> list[str]:
    """The R17 checks that hold for *any* competent model, not just the script.

    :func:`structural_failures` is the offline grade, and it is stricter in one
    way that only makes sense against a script: ``expects_forced_complete``
    demands the R11 cap was hit after exactly eight turns, and
    ``expects_repair`` (inside :func:`check_stage_sequence`) demands the model
    returned an invalid payload once. Both are properties the *fixture* was
    written to produce. A real provider that answers well on the first attempt,
    or that finishes the interview in four turns, is behaving correctly and
    would fail them — so a live replay grades on this subset instead (R18).

    What is still asserted is everything a live run can honestly be held to:
    the stage sequence, the pinned tool order, the interview-call bounds, the
    candidate count, the closed component-kind union, a region the snapshot
    knows, all five pillars, and every component either priced or explicitly
    unpriced.

    ``expect_repair`` is forwarded to :func:`check_stage_sequence`; ``None``
    means "use the scenario's own flag", which is what the offline grade wants.
    """
    src = source if source is not None else default_source()
    failures: list[str] = []
    failures += check_stage_sequence(run, expect_repair=expect_repair)
    failures += check_candidate_count(run)
    failures += check_kinds_closed(run)
    failures += check_region_in_snapshot(run, src)
    failures += check_five_pillars(run)
    failures += check_every_component_priced_or_unpriced(run, src)
    return failures


# --- Live replay gate (R18) ---------------------------------------------------------


def live_evals_enabled() -> bool:
    """True only when the R18 gate is open: env flag AND provider credentials."""
    if os.environ.get(LIVE_EVALS_ENV) != "1":
        return False
    return any(os.environ.get(var) for var in PROVIDER_CREDENTIAL_VARS)


def live_skip_reason() -> str | None:
    """Why a live replay would skip on the *gate*; ``None`` when the gate is open.

    Provider selection is a separate condition — see
    :func:`live_client_or_skip_reason`, which checks this first and then the
    R43 wiring.
    """
    if os.environ.get(LIVE_EVALS_ENV) != "1":
        return f"live evals are gated behind {LIVE_EVALS_ENV}=1"
    if not any(os.environ.get(var) for var in PROVIDER_CREDENTIAL_VARS):
        names = ", ".join(PROVIDER_CREDENTIAL_VARS)
        return f"{LIVE_EVALS_ENV}=1 but no provider credentials set ({names})"
    return None


def live_client() -> LLMClient:
    """Build the real adapter ``DRAFTSMITH_PROVIDER`` selects (R18, R43).

    The harness keeps no provider knowledge of its own: it asks the web layer's
    R43 wiring, which is the one place in the project that maps environment to
    adapter, so a live replay talks to exactly the provider a served draftsmith
    would. Imported inside the function so the offline harness never imports
    ``web`` or an adapter.

    Raises:
        ProviderConfigError: the provider, model id, SDK or credentials are
            missing — the same sanitized one-line failure a real startup gives.
    """
    from draftsmith.web.provider import build_llm_client

    return build_llm_client()


def live_client_or_skip_reason() -> tuple[LLMClient | None, str | None]:
    """The live client, or the reason a live replay must skip (R18).

    Exactly one half is ``None``. The gate is checked in order: the
    ``DRAFTSMITH_LIVE_EVALS`` flag and credentials first (:func:`live_skip_reason`),
    then the provider selection — ``fixture`` is the default and is *not* a live
    provider, so it skips rather than silently replaying against the offline
    demo client — and finally the adapter build, whose own failure message names
    what is missing.
    """
    reason = live_skip_reason()
    if reason is not None:
        return None, reason

    from draftsmith.web.provider import (
        DEFAULT_PROVIDER,
        PROVIDER_ENV,
        ProviderConfigError,
        resolve_provider,
    )

    try:
        provider = resolve_provider(os.environ)
        if provider == DEFAULT_PROVIDER:
            return None, (
                f"{PROVIDER_ENV} selects the offline demo client; set it to a real "
                "provider for a live replay"
            )
        return live_client(), None
    except ProviderConfigError as exc:
        return None, exc.message


def run_scenario_live(
    scenario: Scenario | str | Path,
    client: LLMClient,
    source: SnapshotPricingSource | None = None,
    user_answers: Sequence[str] | None = None,
) -> EvalRun:
    """Replay a scenario's user answers against a real provider (R18).

    The scripted LLM payloads are ignored; the user's answers drive the
    interview until the model completes it or the R11 cap does, and the first
    candidate the model proposed is selected (real ids differ from the
    script's). Pass :func:`live_client` for ``client``; the harness itself has
    no provider dependency, and :func:`structural_failures` grades the result
    exactly as it grades an offline run.
    """
    if not isinstance(scenario, Scenario):
        scenario = load_scenario(scenario)
    src = source if source is not None else default_source()
    vocabulary = vocabulary_from_source(src)
    recorder = _RecordingClient(client)
    engine = Engine(recorder, DefaultStageProvider(vocabulary))
    run = EvalRun(scenario=scenario, session=Session(session_id=scenario.session_id),
                  client=recorder, vocabulary=vocabulary)
    answers = list(user_answers) if user_answers is not None else [
        step.user_message for step in scenario.interview if step.user_message is not None
    ]

    def record(step: str, before: StageId | None, session: Session) -> None:
        run.session = session
        run.trace.append(TraceEvent(step, before, session.stage, 0))

    record("start_session", None, engine.start_session(scenario.session_id))
    for index, answer in enumerate(answers):
        if run.session.stage is not StageId.INTERVIEW:
            break
        record(f"submit_message[{index}]", run.session.stage,
               engine.submit_message(run.session, answer))
    if run.session.stage is StageId.SELECTION:
        chosen = run.candidates.options[0].id
        record("select_candidate", run.session.stage, engine.select_candidate(run.session, chosen))
    return run
