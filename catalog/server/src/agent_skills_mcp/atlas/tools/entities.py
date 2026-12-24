from datetime import UTC, datetime
from typing import Annotated

from pydantic import Field
from sqlalchemy import Engine

from agent_skills_mcp.atlas.deps import CallSettings, ReadingEngine, WritingEngine
from agent_skills_mcp.atlas.entities import merges
from agent_skills_mcp.atlas.entities.edits import edit_terms
from agent_skills_mcp.atlas.entities.search import read_entities, read_mentions, search_names
from agent_skills_mcp.atlas.models.base import Results, Text
from agent_skills_mcp.atlas.models.changes import build_worker_agent
from agent_skills_mcp.atlas.models.entities import Found, Hit, Mentioned
from agent_skills_mcp.atlas.models.ids import SentEntities, SentEntity
from agent_skills_mcp.atlas.settings import RangeSearchSettings


def get_entities(
    entities: SentEntities,
    engine: Engine = ReadingEngine,
) -> Results[Found]:
    """
    Return the label, the description and the aliases of each entity.
    A merged id returns the entity it was merged into, with the old id in `redirected_from`.
    """
    with engine.begin() as connection:
        return Results(result=read_entities(connection, entities))


def search_entities(
    search: Annotated[Text, Field(description="the name to look for")],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = ReadingEngine,
) -> Results[Hit]:
    """
    Find entities by name.
    Each result has its id, label and description.
    Its `match` is the label or alias that was found.
    A search that equals a label or an alias returns only the entities with that name.
    Case and extra white space do not count.
    Any other search returns similar names.
    """
    with engine.begin() as connection:
        return Results(result=search_names(connection, settings, search))


def get_mentions(
    entities: SentEntities,
    engine: Engine = ReadingEngine,
) -> Results[Mentioned]:
    """
    List each place where the entities are mentioned.
    A mention has the file, the line and the exact quote.
    Its item is the id that revise takes.
    A merged id returns the mentions of the entity it was merged into, with the old id in `redirected_from`.
    """
    with engine.begin() as connection:
        return Results(result=read_mentions(connection, entities))


def merge_entities(
    entities: Annotated[list[SentEntity], Field(min_length=2, description="ids of different entities")],
    engine: Engine = WritingEngine,
) -> Found:
    """
    Merge entities that are the same thing.
    The entity with the lowest id is kept and every other id leads to it.
    The kept entity gets the mentions and the aliases of the others.
    A file or folder in the inventory cannot be merged.
    """
    with engine.begin() as connection:
        kept = merges.merge_entities(connection, build_worker_agent(), entities, datetime.now(UTC))
        [found] = read_entities(connection, [kept])
    return found


def edit_entity(
    entity: Annotated[SentEntity, Field(description="the id of the entity to edit")],
    label: Annotated[Text | None, Field(description="the new label.\nThe old label becomes an alias.")] = None,
    description: Annotated[
        Text | None, Field(description="the new description.\nThe old one stays in the history.")
    ] = None,
    aliases: Annotated[
        list[Text] | None, Field(description="aliases to add.\nThe entity keeps the ones it has.")
    ] = None,
    engine: Engine = WritingEngine,
) -> Found:
    """
    Change the label or the description of an entity, or add aliases.
    Only the fields you send change.
    A file or folder in the inventory takes new aliases only.
    """
    with engine.begin() as connection:
        edit_terms(connection, build_worker_agent(), entity, label, description, aliases, datetime.now(UTC))
        [found] = read_entities(connection, [entity])
    return found
