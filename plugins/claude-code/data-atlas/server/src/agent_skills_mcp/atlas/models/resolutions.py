from functools import cached_property
from typing import Annotated, Literal, assert_never

from pydantic import AfterValidator, Field

from agent_skills_mcp.atlas.models.base import ClosedModel, NonEmptyText
from agent_skills_mcp.atlas.models.ids import EntityId, MentionId
from agent_skills_mcp.atlas.names import NormalizedPair, normalize_name


class MatchResolution(ClosedModel):
    kind: Literal["match"]
    mention: MentionId = Field(description="an M id of a mention")
    entity: EntityId = Field(description="the Q id of the entity that the mention means")


class CreateResolution(ClosedModel):
    kind: Literal["create"]
    mention: MentionId = Field(description="an M id of a mention")
    label: NonEmptyText = Field(description="the name of the new entity")
    description: NonEmptyText = Field(description="what tells the new entity apart from others with the same name")

    @cached_property
    def normalized_pair(self) -> NormalizedPair:
        return NormalizedPair(label=normalize_name(self.label), description=normalize_name(self.description))


type Resolution = Annotated[MatchResolution | CreateResolution, Field(discriminator="kind")]


def refuse_equal_creates(resolutions: list[Resolution]) -> list[Resolution]:
    mentions: dict[NormalizedPair, list[MentionId]] = {}
    for resolution in resolutions:
        match resolution:
            case MatchResolution():
                pass
            case CreateResolution(mention=mention, normalized_pair=pair):
                mentions.setdefault(pair, []).append(mention)
            case _ as never:
                assert_never(never)
    equal = [
        f"The creates for {', '.join(alike)} have the same label and description"
        for alike in mentions.values()
        if len(alike) > 1
    ]
    if equal:
        raise ValueError(". ".join(equal))
    return resolutions


Resolutions = Annotated[list[Resolution], AfterValidator(refuse_equal_creates)]


class MentionResolved(ClosedModel):
    mention: MentionId
    entity: EntityId


class MentionsResolved(ClosedModel):
    resolved: list[MentionResolved]
    unresolved: list[MentionId]
