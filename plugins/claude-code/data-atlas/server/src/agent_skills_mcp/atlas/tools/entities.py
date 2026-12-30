from dataclasses import asdict
from typing import Annotated

from pydantic import Field
from sqlalchemy import insert
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import GetSettingsDep, SessionDep
from agent_skills_mcp.atlas.deps.entities import KnownEntitiesDep
from agent_skills_mcp.atlas.deps.new_entities import VerifiedNewEntitiesDep, VerifiedNewEntity
from agent_skills_mcp.atlas.entities.known import KnownEntity, describe_known_entity
from agent_skills_mcp.atlas.entities.mentions import select_entity_mentions
from agent_skills_mcp.atlas.models.base import NonEmptyText, Results
from agent_skills_mcp.atlas.models.entities import EntityMention, FoundEntity, RedirectedEntity, SearchHit
from agent_skills_mcp.atlas.models.new_entities import CreatedEntity, EntitiesCreated
from agent_skills_mcp.atlas.names import normalize_name
from agent_skills_mcp.atlas.search.by_name import select_entities_named
from agent_skills_mcp.atlas.search.similar import find_similar_entities
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.entities import Entity


def create_entities(
    verified_new_entities: list[VerifiedNewEntity] = VerifiedNewEntitiesDep,
    session: Session = SessionDep,
) -> EntitiesCreated:
    """
    Create entities. Each one has a label and a description.
    No two entities have the same label and the same description. Case and extra white space do not count.
    A new entity that repeats an entity fails the whole call, and the error names that entity.
    The reply has the Q id of each new entity, in the order of the call.
    """
    created = session.execute(
        insert(Entity).returning(Entity.id, Entity.label, sort_by_parameter_order=True),
        [asdict(entity) for entity in verified_new_entities],
    ).all()
    session.commit()
    return EntitiesCreated(
        entities_created=[CreatedEntity.model_validate(each, from_attributes=True) for each in created]
    )


def search_entities(
    search: Annotated[NonEmptyText, Field(description="the name to look for")],
    settings: Settings = GetSettingsDep,
    session: Session = SessionDep,
) -> Results[SearchHit]:
    """
    Find entities by name.
    A search that equals a label or an alias returns only the entities with that name.
    Any other search returns similar names. `name` is the label or alias that was found.
    """
    normalized_name = normalize_name(search)
    match session.execute(select_entities_named(normalized_name)).all():
        case []:
            found = find_similar_entities(session, settings, [normalized_name])
        case named:
            found = named
    return Results(result=[SearchHit.model_validate(each, from_attributes=True) for each in found])


def get_entities(
    known_entities: list[KnownEntity] = KnownEntitiesDep,
) -> Results[FoundEntity | RedirectedEntity]:
    """
    Return each entity with its aliases and its linked files.
    A merged id returns the entity that it was merged into, with the merged id in `redirected_from`.
    """
    return Results(result=[describe_known_entity(each) for each in known_entities])


def get_mentions(
    known_entities: list[KnownEntity] = KnownEntitiesDep,
    session: Session = SessionDep,
) -> Results[EntityMention]:
    """
    List each place where the entities are mentioned: the file, the line and the exact quote.
    `mention` is the M id that resolve_mentions takes.
    """
    places = session.execute(select_entity_mentions([each.entity.id for each in known_entities])).all()
    return Results(result=[EntityMention.model_validate(each, from_attributes=True) for each in places])
