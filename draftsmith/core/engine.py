"""The stage state machine with commit-on-success semantics (R7, R10, R11, R13, R16).

The engine owns transitions and accumulation; the stages own prompts. It never
mutates the session it is given: every entry point works on a deep copy and
returns it, so the caller swaps the copy in only when the whole stage chain
succeeded and a :class:`~draftsmith.core.errors.StageError` leaves the stored
session byte-identical (R16, R37).

``core`` may not import ``stages`` (R44), so the stage objects arrive through
the :class:`StageProvider` protocol, wired by whoever owns both — the web layer
in production, the caller directly in tests.
"""

from __future__ import annotations

from typing import Protocol, TypeVar

from pydantic import BaseModel

from draftsmith.core.models import (
    CandidateSet,
    FinalDesign,
    InterviewTurn,
    Selection,
    Session,
    Stage,
    StageId,
)
from draftsmith.llm.client import LLMClient, Message
from draftsmith.llm.structured import StructuredCaller

ModelT = TypeVar("ModelT", bound=BaseModel)

#: The only legal stage transitions (R7).
LEGAL_TRANSITIONS: frozenset[tuple[StageId, StageId]] = frozenset(
    {
        (StageId.INTERVIEW, StageId.CANDIDATES),
        (StageId.CANDIDATES, StageId.SELECTION),
        (StageId.SELECTION, StageId.DESIGN),
        (StageId.DESIGN, StageId.COMPLETE),
    }
)

#: At most this many LLM interview turns, the opening turn included (R11, A8).
MAX_INTERVIEW_TURNS = 8

#: Appended verbatim when the turn cap forces the interview closed (R11).
FORCED_COMPLETE_ASSUMPTION = (
    "Interview reached the 8-turn limit; unresolved details are assumed to "
    "follow AWS defaults."
)


class IllegalTransitionError(RuntimeError):
    """A stage transition outside :data:`LEGAL_TRANSITIONS` was attempted (R7).

    A programming error, deliberately *not* a ``StageError``: no user input can
    reach it, and it must not be mapped to a retryable 502.
    """


class WrongStageError(Exception):
    """An operation was requested that this session's stage does not allow.

    Caused by client sequencing, not by a bug or an LLM failure; the web layer
    maps it to 409 ``wrong_stage`` (R34, R36).
    """

    def __init__(self, expected: StageId, actual: StageId) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(f"expected stage {expected.value}, session is in {actual.value}")


class UnknownCandidateError(Exception):
    """The chosen candidate id is not in the session's stored candidate set (R13).

    Raised before any LLM call is made; the web layer maps it to 409
    ``unknown_candidate`` (R34, R36).
    """

    def __init__(self, candidate_id: str) -> None:
        self.candidate_id = candidate_id
        super().__init__("candidate id is not in this session's candidate set")


class StageProvider(Protocol):
    """Supplies the stage objects the engine runs (injected; see R44)."""

    def interview_stage(self) -> Stage:
        """The INTERVIEW stage."""
        ...

    def candidates_stage(self) -> Stage:
        """The CANDIDATES stage."""
        ...

    def selection_stage(self, candidate_id: str) -> Stage:
        """The SELECTION stage, bound to the already-validated chosen id (R13)."""
        ...

    def design_stage(self) -> Stage:
        """The DESIGN stage."""
        ...


class Engine:
    """Runs stages against a session, committing only on success (R16)."""

    def __init__(self, client: LLMClient, stages: StageProvider) -> None:
        self._client = client
        self._stages = stages

    # -- entry points --------------------------------------------------------

    def start_session(self, session_id: str) -> Session:
        """Create a session and run the opening INTERVIEW turn (R34, A3).

        Raises:
            StageError: the opening turn failed; the caller stores nothing.
        """
        session = Session(session_id=session_id)
        return self._advance_interview(session)

    def submit_message(self, session: Session, message: str) -> Session:
        """Process one user answer, chaining CANDIDATES when the interview ends.

        Returns a new session; the one passed in is never mutated (R16).

        Raises:
            WrongStageError: the session is not in INTERVIEW.
            StageError: a stage failed; nothing in the returned copy is
                committed by the caller, so the stored session is unchanged.
        """
        self._require_stage(session, StageId.INTERVIEW)
        working = session.model_copy(deep=True)
        working.transcript.append(Message(role="user", content=message))
        return self._advance_interview(working)

    def select_candidate(self, session: Session, candidate_id: str) -> Session:
        """Record the user's choice, then chain SELECTION and DESIGN (R13, R34).

        The id is checked against the stored candidate set *before* any LLM
        call, so an unknown id costs nothing.

        Raises:
            WrongStageError: the session is not in SELECTION.
            UnknownCandidateError: the id is not in the stored candidate set.
            StageError: a stage failed (nothing committed).
        """
        self._require_stage(session, StageId.SELECTION)
        if session.candidates is None or session.candidates.get(candidate_id) is None:
            raise UnknownCandidateError(candidate_id)

        working = session.model_copy(deep=True)
        selection = self._run(
            self._stages.selection_stage(candidate_id), working, Selection
        )
        working.selection = selection
        self._transition(working, StageId.DESIGN)

        design = self._run(self._stages.design_stage(), working, FinalDesign)
        working.design = design
        self._transition(working, StageId.COMPLETE)
        return working

    # -- interview ------------------------------------------------------------

    def _advance_interview(self, working: Session) -> Session:
        """One interview turn plus, on completion, the CANDIDATES chain."""
        turn = working.interview_turns + 1
        result = self._run(self._stages.interview_stage(), working, InterviewTurn)

        working.interview_turns = turn
        # Order preserved, duplicates kept (R10).
        working.requirements.notes.extend(result.notes)
        working.requirements.assumptions.extend(result.assumptions)
        if result.region is not None:
            # Last non-null wins, so a later turn corrects an earlier answer; a
            # turn omitting the region never resets it (R10 amendment).
            working.requirements.region = result.region

        if not result.complete and turn < MAX_INTERVIEW_TURNS:
            # XOR guarantees a non-empty question when complete is false (R9).
            assert result.question is not None
            working.transcript.append(Message(role="assistant", content=result.question))
            return working

        if not result.complete:
            # R11: discard the pending question, record the cap, never ask the
            # model to confirm.
            working.requirements.forced_complete = True
            working.requirements.assumptions.append(FORCED_COMPLETE_ASSUMPTION)

        self._transition(working, StageId.CANDIDATES)
        working.candidates = self._run(self._stages.candidates_stage(), working, CandidateSet)
        self._transition(working, StageId.SELECTION)
        return working

    # -- helpers --------------------------------------------------------------

    def _run(self, stage: Stage, session: Session, expected: type[ModelT]) -> ModelT:
        """Run one stage's structured call and return its validated output."""
        caller = StructuredCaller(stage.stage_id.value)
        result = caller.call(self._client, stage.request_parts(session), stage.output_model)
        if not isinstance(result, expected):  # pragma: no cover - stage wiring bug
            raise AssertionError(
                f"{stage.stage_id.value} produced {type(result).__name__}, "
                f"expected {expected.__name__}"
            )
        return result

    def _transition(self, session: Session, to: StageId) -> None:
        """Move the session to ``to``, enforcing R7's closed transition set."""
        if (session.stage, to) not in LEGAL_TRANSITIONS:
            raise IllegalTransitionError(
                f"illegal stage transition {session.stage.value} -> {to.value}"
            )
        session.stage = to

    def _require_stage(self, session: Session, expected: StageId) -> None:
        if session.stage is not expected:
            raise WrongStageError(expected, session.stage)
