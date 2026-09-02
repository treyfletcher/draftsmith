"""The CANDIDATES stage (R8, R12)."""

from __future__ import annotations

from pydantic import BaseModel

from draftsmith.core.models import CandidateSet, Session, StageId
from draftsmith.llm.client import Message
from draftsmith.llm.structured import RequestParts
from draftsmith.stages.base import bullet_list, render_prompt

#: The sole user turn of a post-interview stage call: the accumulated context
#: lives in the system prompt, so this stays a fixed, deterministic string.
CANDIDATES_USER_TURN = "Propose the candidate architectures."


class CandidatesStage:
    """Builds the candidate-set request from the accumulated requirements."""

    @property
    def stage_id(self) -> StageId:
        return StageId.CANDIDATES

    @property
    def output_model(self) -> type[BaseModel]:
        return CandidateSet

    def request_parts(self, session: Session) -> RequestParts:
        return RequestParts(
            system=render_prompt(
                "candidates",
                notes=bullet_list(session.requirements.notes),
                assumptions=bullet_list(session.requirements.assumptions),
            ),
            messages=[Message(role="user", content=CANDIDATES_USER_TURN)],
        )
