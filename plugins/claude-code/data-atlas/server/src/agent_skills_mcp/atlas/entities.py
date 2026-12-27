from collections.abc import Sequence
from typing import assert_never

from sqlalchemy import or_, select, update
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
            link_files(session, edited, paths)
        case models.UnlinkFilesChange(unlink_files=paths):
            unlinked = update(tables.File).where(tables.File.entity_id == edited.id, tables.File.path.in_(paths))
            done = set(session.scalars(unlinked.values(entity_id=None).returning(tables.File.path)))
            if missing := [path for path in paths if path not in done]:
                raise ValueError(f"{', '.join(missing)} is not linked to this entity")
            session.expire(edited, ["files"])
        case _ as never:
            assert_never(never)
    session.flush()
    return models.FoundEntity.model_validate(edited, from_attributes=True)


def link_files(session: Session, entity: tables.Entity, paths: Sequence[str]) -> None:
    """Link each file that no other entity has, in one statement. A path that it cannot link stops the call."""
    free = or_(tables.File.entity_id.is_(None), tables.File.entity_id == entity.id)
    linked = update(tables.File).where(tables.File.path.in_(paths), free).values(entity_id=entity.id)
    done = set(session.scalars(linked.returning(tables.File.path)))
    if refused := [path for path in paths if path not in done]:
        owners = dict(
            session.execute(select(tables.File.path, tables.File.entity_id).where(tables.File.path.in_(refused))).all()
        )
        raise ValueError(
            ". ".join(
                f"{path} is linked to {owners[path]}. Unlink it there first"
                if path in owners
                else f"{path} is not a file in the inventory"
                for path in refused
            )
        )
    session.expire(entity, ["files"])
