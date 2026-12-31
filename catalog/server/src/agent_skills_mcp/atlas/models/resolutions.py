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
        description="Each one is a mention and the entity that it means.\n"
        "The entity must exist: take a candidate, search, or create it with create_entities.",
    ),
]


class MentionsResolved(ClosedModel):
    unresolved_mentions: list[MentionId]
