"""The DESIGN stage (R8, R15).

The prompt enumerates, sorted for byte-stability: the closed component-kind
list (R14) and the vocabulary's instance types, EBS volume types, RDS
``engine:class`` pairs, load-balancer types, and supported regions — so the
model never invents a value the pricing snapshot cannot resolve (R8). Until
increment 3 the vocabulary comes from
:mod:`draftsmith.stages.vocabulary`; the stage only ever sees the type.
"""

from __future__ import annotations

from pydantic import BaseModel

from draftsmith.core.models import (
    ComponentKind,
    DesignVocabulary,
    FinalDesign,
    Session,
    StageId,
)
from draftsmith.llm.client import Message
from draftsmith.llm.structured import RequestParts
from draftsmith.stages.base import bullet_list, inline_list, render_prompt

DESIGN_USER_TURN = "Produce the final design."

#: Rendered into the prompt when the interview never established a region
#: (A11): an unset region is not an error, the model simply chooses.
NO_INTENDED_REGION = (
    "The interview did not establish a target region; choose the most "
    "appropriate supported region."
)


def intended_region_line(region: str | None) -> str:
    """The prompt's intended-region sentence, or the A11 fallback."""
    if region is None:
        return NO_INTENDED_REGION
    return f"The interview established this intended region: {region}"

#: The closed kind list, sorted so the prompt is byte-stable (R8, R14).
COMPONENT_KINDS: tuple[str, ...] = tuple(sorted(kind.value for kind in ComponentKind))


class DesignStage:
    """Builds the final-design request from the selected candidate and rationale."""

    def __init__(self, vocabulary: DesignVocabulary) -> None:
        self._vocabulary = vocabulary

    @property
    def stage_id(self) -> StageId:
        return StageId.DESIGN

    @property
    def output_model(self) -> type[BaseModel]:
        return FinalDesign

    def request_parts(self, session: Session) -> RequestParts:
        if session.candidates is None or session.selection is None:  # pragma: no cover
            raise AssertionError("DESIGN requires a stored candidate set and selection")
        chosen = session.candidates.get(session.selection.candidate_id)
        if chosen is None:  # pragma: no cover - engine validated the id already
            raise AssertionError("DESIGN requires the selected candidate to exist")
        vocab = self._vocabulary
        return RequestParts(
            system=render_prompt(
                "design",
                notes=bullet_list(session.requirements.notes),
                assumptions=bullet_list(session.requirements.assumptions),
                chosen_id=chosen.id,
                chosen_title=chosen.title,
                chosen_summary=chosen.summary,
                rationale=session.selection.rationale,
                regions=inline_list(vocab.regions),
                intended_region=intended_region_line(session.requirements.region),
                component_kinds=inline_list(COMPONENT_KINDS),
                ec2_instance_types=inline_list(vocab.ec2_instance_types),
                ebs_volume_types=inline_list(vocab.ebs_volume_types),
                rds_engine_classes=inline_list(vocab.rds_engine_classes),
                lb_types=inline_list(vocab.lb_types),
            ),
            messages=[Message(role="user", content=DESIGN_USER_TURN)],
        )
