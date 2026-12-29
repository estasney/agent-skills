from typing import Annotated

from pydantic import Field

from agent_skills_mcp.atlas.models.base import ClosedModel
from agent_skills_mcp.atlas.models.ids import EntityId, MentionId


class Resolution(ClosedModel):
    mention: MentionId = Field(description="the M id of a mention")
    entity: EntityId = Field(description="the Q id of the entity that the mention means")


SentResolutions = Annotated[
    list[Resolution],
    Field(
        min_length=1,
        description="Each resolution says which entity a mention means.\n"
        "The entity exists: take a candidate, search for one, or create one with create_entities first.",
    ),
]


class MentionsResolved(ClosedModel):
    unresolved_mentions: list[MentionId]


class ResolutionsRevised(ClosedModel):
    resolutions_revised: int
