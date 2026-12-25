from collections.abc import Sequence
from operator import attrgetter
from typing import assert_never

from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import models, tables
from agent_skills_mcp.atlas.queries.entities import select_mentions, select_targets
from agent_skills_mcp.atlas.queries.names import select_exact_names, select_similar_names
from agent_skills_mcp.atlas.settings import Settings


def get_targets(session: Session, entities: Sequence[int]) -> list[tables.Entity]:
    """The entity that each id leads to after merges, in the order of the ids. An id of no entity stops the call."""
    targets = dict(session.execute(select_targets(entities)).all())
    if unknown := [f"Q{each}" for each in entities if each not in targets]:
        raise ValueError(f"{', '.join(unknown)} is not an entity")
    return [targets[each] for each in entities]


def read_entities(session: Session, entities: Sequence[int]) -> list[models.Found]:
    return [models.Found.model_validate(target, from_attributes=True) for target in get_targets(session, entities)]


def search_names(session: Session, settings: Settings, search: str) -> list[models.Hit]:
    """The entities with this name. When no entity has it, the entities with a similar name, the most alike first."""
    key = tables.fold(search)
    best: dict[tables.Entity, tables.Name] = {}
    similar = select_similar_names(key, settings.similarity, settings.candidate_limit)
    for name in session.scalars(select_exact_names(key)).all() or session.scalars(similar):
        best.setdefault(name.entity, name)
    return [
        models.Hit(id=entity.id, label=entity.label, description=entity.description, match=name.text)
        for entity, name in best.items()
    ]


def read_mentions(session: Session, entities: Sequence[int]) -> list[models.Mentioned]:
    targets = [target.id for target in get_targets(session, entities)]
    return [
        models.Mentioned(entity=entity, item=item, file=file, line=line, quote=quote)
        for entity, item, file, line, quote in session.execute(select_mentions(targets))
    ]


def absorb_entities(session: Session, entities: Sequence[int]) -> models.Found:
    """The entity with the lowest id is kept. It gets the names and the items of the others, and their ids lead to it."""
    kept, *others = sorted(set(get_targets(session, entities)), key=attrgetter("id"))
    if files := [f"Q{entity.id}" for entity in (kept, *others) if entity.file is not None]:
        raise ValueError(f"{', '.join(files)} is a file in the inventory. A file cannot be merged")
    for other in others:
        for led in (other, *other.absorbed):
            led.merged_into = kept
        for name in other.names:
            kept.add_name(name)
        for item in list(other.items):
            item.entity = kept
    return models.Found.model_validate(kept, from_attributes=True)


def change_entity(session: Session, entity: int, change: models.Change) -> models.Found:
    edited = session.get_one(tables.Entity, entity).target
    match change:
        case models.Alias(aliases=aliases):
            for alias in aliases:
                edited.add_name(alias)
        case models.Relabel() | models.Describe() if edited.file is not None:
            raise ValueError(f"Q{edited.id} is a file in the inventory. Its label is its path. It takes aliases only")
        case models.Relabel(label=label):
            edited.label = label
            edited.add_name(label)
        case models.Describe(description=description):
            edited.description = description
        case _ as never:
            assert_never(never)
    session.flush()
    return models.Found.model_validate(edited, from_attributes=True)
