"""Wires the four concrete stages for the engine (R44 injection seam).

``core.engine`` runs stages through its :class:`~draftsmith.core.engine.
StageProvider` protocol because ``core`` may not import ``stages`` (R44).
:class:`DefaultStageProvider` is the production implementation: it holds the
prompt vocabulary and hands out stage objects, structurally satisfying that
protocol without either subpackage importing the other.

Until the pricing snapshot lands (increment 3), construct it with
:func:`~draftsmith.stages.vocabulary.placeholder_vocabulary`; afterwards the
web wiring builds the vocabulary from the snapshot and passes it here, and no
stage changes.
"""

from __future__ import annotations

from draftsmith.core.models import DesignVocabulary, Stage
from draftsmith.stages.candidates import CandidatesStage
from draftsmith.stages.design import DesignStage
from draftsmith.stages.interview import InterviewStage
from draftsmith.stages.selection import SelectionStage
from draftsmith.stages.vocabulary import placeholder_vocabulary


class DefaultStageProvider:
    """Hands the engine its stages; satisfies ``StageProvider`` structurally."""

    def __init__(self, vocabulary: DesignVocabulary | None = None) -> None:
        self._vocabulary = vocabulary if vocabulary is not None else placeholder_vocabulary()

    @property
    def vocabulary(self) -> DesignVocabulary:
        """The vocabulary the prompts enumerate (R8)."""
        return self._vocabulary

    def interview_stage(self) -> Stage:
        return InterviewStage(self._vocabulary)

    def candidates_stage(self) -> Stage:
        return CandidatesStage()

    def selection_stage(self, candidate_id: str) -> Stage:
        return SelectionStage(candidate_id)

    def design_stage(self) -> Stage:
        return DesignStage(self._vocabulary)
