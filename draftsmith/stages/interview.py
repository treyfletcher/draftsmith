"""The INTERVIEW stage (R8, R9, R10).

The prompt enumerates the supported regions so the model picks exactly one
(R8), and the session's whole transcript is replayed on every call (R10).
"""

from __future__ import annotations

from pydantic import BaseModel

from draftsmith.core.models import DesignVocabulary, InterviewTurn, Session, StageId
from draftsmith.llm.client import Message
from draftsmith.llm.structured import RequestParts
from draftsmith.stages.base import inline_list, render_prompt

#: Sent as the sole user turn of the opening call, when the transcript is still
#: empty, because providers require at least one message. It is never stored in
#: the session transcript, so the user-visible history stays exactly the real
#: exchange (A-e2).
OPENING_USER_TURN = "Begin the interview."


class InterviewStage:
    """Builds one interview turn's request. Satisfies :class:`~draftsmith.stages.base.Stage`."""

    def __init__(self, vocabulary: DesignVocabulary) -> None:
        self._vocabulary = vocabulary

    @property
    def stage_id(self) -> StageId:
        return StageId.INTERVIEW

    @property
    def output_model(self) -> type[BaseModel]:
        return InterviewTurn

    def request_parts(self, session: Session) -> RequestParts:
        """System prompt plus the full transcript replayed in order (R10)."""
        messages = list(session.transcript) or [
            Message(role="user", content=OPENING_USER_TURN)
        ]
        return RequestParts(
            system=render_prompt("interview", regions=inline_list(self._vocabulary.regions)),
            messages=messages,
        )
