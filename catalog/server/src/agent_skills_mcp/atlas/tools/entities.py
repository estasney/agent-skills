from typing import Annotated

from pydantic import Field
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import GetSettingsDep, SessionDep
from agent_skills_mcp.atlas.deps.entities import KnownEntitiesDep, KnownEntityDep
from agent_skills_mcp.atlas.entities.edit import change_entity
from agent_skills_mcp.atlas.entities.known import KnownEntity, describe_known_entity
from agent_skills_mcp.atlas.entities.mentions import read_entity_mentions
from agent_skills_mcp.atlas.entities.merge import merge_entities_into_lowest_id
from agent_skills_mcp.atlas.models.base import NonEmptyText, Results
from agent_skills_mcp.atlas.models.entities import Change, EntityMention, FoundEntity, RedirectedEntity, SearchHit
from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.search.by_name import search_entities_by_name
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.entities import Entity

SentEntities = Annotated[
    list[EntityId], Field(min_length=1, description="ids of entities in the database, such as Q12")
]


def search_entities(
    search: Annotated[NonEmptyText, Field(description="the name to look for")],
    settings: Settings = GetSettingsDep,
    session: Session = SessionDep,
) -> Results[SearchHit]:
    """
    Find entities by name.
    Each result has its id, label and description.
    Its `name` is the label or alias that was found.
    A search that equals a label or an alias returns only the entities with that name.
    Case and extra white space do not count.
    Any other search returns similar names.
    """
    return Results(result=search_entities_by_name(session, settings, search))


def get_entities(
    entities: SentEntities,
    known: list[KnownEntity] = KnownEntitiesDep,
) -> Results[FoundEntity | RedirectedEntity]:
    """
    Return the label, the description, the aliases and the linked files of each entity.
    A merged id is a redirect.
    It returns the entity it was merged into.
    That result names in `redirected_from` the id that it was redirected from.
    A result for the own id of an entity has no `redirected_from`.
    """
    return Results(result=[describe_known_entity(each) for each in known])


def get_mentions(
    entities: SentEntities,
    known: list[KnownEntity] = KnownEntitiesDep,
    session: Session = SessionDep,
) -> Results[EntityMention]:
    """
    List each place where the entities are mentioned.
    A place has the file, the line and the exact quote.
    Its `mention` is the M id of its mention, which is the id that revise takes.
    A merged id returns the mentions of the entity it was merged into.
    """
    return Results(result=read_entity_mentions(session, [each.entity for each in known]))


def merge_entities(
    entities: Annotated[list[EntityId], Field(min_length=2, description="ids of different entities")],
    known: list[KnownEntity] = KnownEntitiesDep,
    session: Session = SessionDep,
) -> FoundEntity:
    """
    Merge entities that are the same thing.
    The entity with the lowest id is kept and every other id redirects to it.
    The kept entity gets the mentions and the linked files of the others.
    Their labels and their aliases become aliases of the kept entity.
    """
    kept = merge_entities_into_lowest_id(session, [each.entity for each in known])
    session.commit()
    return kept


def edit_entity(
    entity: Annotated[EntityId, Field(description="the Q id of the entity to edit")],
    change: Annotated[
        Change,
        Field(description="a new label, a new description, aliases to add, files to link, or files to unlink"),
    ],
    known: Entity = KnownEntityDep,
    session: Session = SessionDep,
) -> FoundEntity:
    """
    Change the label or the description of an entity, add aliases, or link and unlink files of the inventory.
    Link a file when the entity is that file or the file is the document about the entity.
    """
    edited = change_entity(session, known, change)
    session.commit()
    return edited
