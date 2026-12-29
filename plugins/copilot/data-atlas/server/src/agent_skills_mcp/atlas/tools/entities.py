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
    No two entities have the same label and the same description.
    Case and extra white space do not count.
    A new entity with the label and the description of an entity fails the whole call, and the call creates nothing.
    The error names that entity. Use its Q id.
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
    Each result has its id, label and description.
    Its `name` is the label or alias that was found.
    A search that equals a label or an alias returns only the entities with that name.
    Case and extra white space do not count.
    Any other search returns similar names.
    """
    normalized_name = normalize_name(search)
    named = session.execute(select_entities_named(normalized_name)).all()
    found = named or find_similar_entities(session, settings, [normalized_name])
    return Results(result=[SearchHit.model_validate(each, from_attributes=True) for each in found])


def get_entities(
    known_entities: list[KnownEntity] = KnownEntitiesDep,
) -> Results[FoundEntity | RedirectedEntity]:
    """
    Return the label, the description, the aliases and the linked files of each entity.
    A merged id is a redirect.
    It returns the entity it was merged into.
    That result names in `redirected_from` the id that it was redirected from.
    A result for the own id of an entity has no `redirected_from`.
    """
    return Results(result=[describe_known_entity(each) for each in known_entities])


def get_mentions(
    known_entities: list[KnownEntity] = KnownEntitiesDep,
    session: Session = SessionDep,
) -> Results[EntityMention]:
    """
    List each place where the entities are mentioned.
    A place has the file, the line and the exact quote.
    Its `mention` is the M id of its mention, which is the id that revise_resolutions takes.
    A merged id returns the mentions of the entity it was merged into.
    """
    places = session.execute(select_entity_mentions([each.entity.id for each in known_entities])).all()
    return Results(result=[EntityMention.model_validate(each, from_attributes=True) for each in places])
