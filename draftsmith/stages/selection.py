"""The SELECTION stage (R13).

The engine checks the chosen id against the stored candidate set *before* any
LLM call. The model's echo of that id is checked at validation time by
:func:`selection_model_for`, which binds the expected id into a per-call
subclass — so a mismatch is an ordinary validation failure and takes the R4
repair path rather than becoming a special case in the engine.
"""

from __future__ import annotations

from pydantic import BaseModel, model_validator

from draftsmith.core.models import CandidateSet, Selection, Session, StageId
from draftsmith.llm.client import Message
from draftsmith.llm.structured import RequestParts
from draftsmith.stages.base import bullet_list, render_prompt

SELECTION_USER_TURN = "Explain the selection."


def selection_model_for(candidate_id: str) -> type[Selection]:
    """A :class:`Selection` subclass that requires the echoed id to match (R13).

    The subclass keeps the name ``Selection`` so the derived tool name — and
    therefore the prompt, the fixture scripts, and the repair message — is
    unchanged.
    """

    @model_validator(mode="after")
    def _echoes_choice(self: Selection) -> Selection:
        if self.candidate_id != candidate_id:
            # No interpolation of model-supplied text: the message names the
            # rule, never the value the model returned.
            raise ValueError("candidate_id must echo the candidate the user selected")
        return self

    return type(
        "Selection",
        (Selection,),
        {"__doc__": Selection.__doc__, "_echoes_choice": _echoes_choice},
    )


def _candidate_block(candidates: CandidateSet) -> str:
    """The candidate options rendered for the prompt, in their produced order."""
    lines: list[str] = []
    for option in candidates.options:
        lines.append(f"- {option.id}: {option.title}")
        lines.append(f"  {option.summary}")
        lines.extend(f"  tradeoff: {tradeoff}" for tradeoff in option.tradeoffs)
    return "\n".join(lines)


class SelectionStage:
    """Builds the rationale request for one already-validated candidate id."""

    def __init__(self, candidate_id: str) -> None:
        self._candidate_id = candidate_id
        self._output_model = selection_model_for(candidate_id)

    @property
    def stage_id(self) -> StageId:
        return StageId.SELECTION

    @property
    def output_model(self) -> type[BaseModel]:
        return self._output_model

    def request_parts(self, session: Session) -> RequestParts:
        if session.candidates is None:  # pragma: no cover - engine checks first
            raise AssertionError("SELECTION requires a stored candidate set")
        return RequestParts(
            system=render_prompt(
                "selection",
                notes=bullet_list(session.requirements.notes),
                assumptions=bullet_list(session.requirements.assumptions),
                candidates=_candidate_block(session.candidates),
                chosen_id=self._candidate_id,
            ),
            messages=[Message(role="user", content=SELECTION_USER_TURN)],
        )
