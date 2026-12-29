from collections import Counter
from functools import cached_property
from typing import Annotated

from pydantic import AfterValidator, Field

from agent_skills_mcp.atlas.models.base import ClosedModel, NonEmptyText
from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.names import NormalizedPair, normalize_name


class NewEntity(ClosedModel):
    label: NonEmptyText = Field(description="the name of the new entity")
    description: NonEmptyText = Field(description="what tells the new entity apart from others with the same name")

    @cached_property
    def normalized_pair(self) -> NormalizedPair:
        return NormalizedPair(label=normalize_name(self.label), description=normalize_name(self.description))


def refuse_equal_new_entities(new_entities: list[NewEntity]) -> list[NewEntity]:
    times = Counter(entity.normalized_pair for entity in new_entities)
    if equal := [
        f"{count} new entities have the label {pair.label} and the same description"
        for pair, count in times.items()
        if count > 1
    ]:
        raise ValueError(". ".join(equal))
    return new_entities


SentNewEntities = Annotated[
    list[NewEntity],
    Field(min_length=1, description="the label and the description of each entity to create"),
    AfterValidator(refuse_equal_new_entities),
]


class CreatedEntity(ClosedModel):
    id: EntityId
    label: str


class EntitiesCreated(ClosedModel):
    entities_created: list[CreatedEntity]
