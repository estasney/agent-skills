from collections.abc import Sequence
from typing import assert_never

from sqlalchemy import select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import models, tables
from agent_skills_mcp.atlas.queries.entities import select_entity_mentions
from agent_skills_mcp.atlas.queries.names import select_exact_names, select_similar_names
from agent_skills_mcp.atlas.settings import Settings


def search_entities_by_name(session: Session, settings: Settings, search: str) -> list[models.SearchHit]:
    """The entities with this name. When no entity has it, the entities with a similar name, the most alike first."""
    key = tables.fold_name(search)
    best: dict[tables.Entity, tables.Name] = {}
    similar = select_similar_names(key, settings.similarity, settings.candidate_limit)
    for name in session.scalars(select_exact_names(key)).all() or session.scalars(similar):
        best.setdefault(name.entity, name)
    return [
        models.SearchHit(id=entity.id, label=entity.label, description=entity.description, match=name.text)
        for entity, name in best.items()
    ]


def read_entity_mentions(session: Session, entities: Sequence[tables.Entity]) -> list[models.EntityMention]:
    targets = [entity.id for entity in entities]
    return [
        models.EntityMention(entity=entity, item=item, file=file, line=line, quote=quote)
        for entity, item, file, line, quote in session.execute(select_entity_mentions(targets))
    ]


def merge_entities_into_lowest_id(session: Session, entities: Sequence[tables.Entity]) -> models.FoundEntity:
    """The entity with the lowest id is kept. It gets the names, the items and the files of the others, and their ids lead to it."""
    targets = [entity.id for entity in entities]
    kept, *others = session.scalars(
        select(tables.Entity).where(tables.Entity.id.in_(targets)).order_by(tables.Entity.id)
    ).all()
    for other in others:
        for led in (other, *other.merged_from):
            led.merged_into = kept
        for name in other.names:
            kept.add_name(name)
        for item in list(other.items):
            item.entity = kept
        for file in list(other.files):
            file.entity = kept
    return models.FoundEntity.model_validate(kept, from_attributes=True)


def change_entity(session: Session, entity: models.EntityId, change: models.Change) -> models.FoundEntity:
    edited = session.get_one(tables.Entity, entity).merge_target
    match change:
        case models.AliasChange(aliases=aliases):
            for alias in aliases:
                edited.add_name(alias)
        case models.RelabelChange(label=label):
            edited.label = label
            edited.add_name(label)
        case models.DescribeChange(description=description):
            edited.description = description
        case models.LinkFilesChange(files=paths):
            listed = {
                file.path: file for file in session.scalars(select(tables.File).where(tables.File.path.in_(paths)))
            }
            if unknown := [path for path in paths if path not in listed]:
                raise ValueError(f"{', '.join(unknown)} is not a file in the inventory")
            if taken := [
                f"{file.path} is linked to {file.entity_id}"
                for file in listed.values()
                if file.entity not in (None, edited)
            ]:
                raise ValueError(f"{'. '.join(taken)}. Unlink it there first")
            for file in listed.values():
                file.entity = edited
        case models.UnlinkFilesChange(unlink_files=paths):
            linked = {file.path: file for file in edited.files}
            if unknown := [path for path in paths if path not in linked]:
                raise ValueError(f"{', '.join(unknown)} is not linked to this entity")
            for path in paths:
                linked[path].entity = None
        case _ as never:
            assert_never(never)
    session.flush()
    return models.FoundEntity.model_validate(edited, from_attributes=True)
