from typing import Annotated

from pydantic import Field

from agent_skills_mcp.atlas.models.base import ClosedModel
from agent_skills_mcp.atlas.models.ids import EntityId, MentionId


class LinkedFile(ClosedModel):
    path: str


class FoundEntity(ClosedModel):
    id: EntityId
    label: str
    description: str
    aliases: list[str]
    files: list[LinkedFile]


class RedirectedEntity(FoundEntity):
    """The entity that a merged id redirects to."""

    redirected_from: EntityId


class EntitiesMerged(ClosedModel):
    kept_entity: EntityId
    merged_entities: list[EntityId]


class EntityEdited(ClosedModel):
    edited_entity: EntityId


class SearchHit(ClosedModel):
    id: EntityId
    label: str
    description: str
    name: str


class EntityMention(ClosedModel):
    entity: EntityId
    mention: MentionId
    file: str
    line: int
    quote: str


SentEntities = Annotated[
    list[EntityId], Field(min_length=1, description="ids of entities in the database, such as Q12")
]
SentEntitiesToMerge = Annotated[list[EntityId], Field(min_length=2, description="ids of different entities")]
