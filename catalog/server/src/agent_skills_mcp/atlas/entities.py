from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import assert_never

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, aliased

from agent_skills_mcp.atlas import models, tables
from agent_skills_mcp.atlas.queries.names import select_entities_with_similar_names
from agent_skills_mcp.atlas.settings import Settings


@dataclass(frozen=True)
class SimilarEntity:
    """An entity with a name like a sought folded name. `key` is the sought name and `name` is the name of the entity."""

    key: str
    entity: tables.Entity
    name: str


def find_similar_entities(session: Session, settings: Settings, keys: Collection[str]) -> list[SimilarEntity]:
    """The entities with a name like each folded name, in the order of the names, the most alike first."""
    if not any(tables.split_trigrams(key) for key in keys):
        return []
    similar = select_entities_with_similar_names(keys, settings.similarity, settings.candidate_limit)
    return [SimilarEntity(*row) for row in session.execute(similar)]


def search_entities_by_name(session: Session, settings: Settings, search: str) -> list[models.SearchHit]:
    """The entities with this name. When no entity has it, the entities with a similar name, the most alike first."""
    key = tables.fold_name(search)
    named = (
        select(tables.Entity, tables.Name.text)
        .join(tables.Entity.names)
        .where(tables.Name.key == key, ~tables.Entity.is_merged)
    )
    exact = [
        models.SearchHit(id=entity.id, label=entity.label, description=entity.description, match=name)
        for entity, name in session.execute(named)
    ]
    return exact or [
        models.SearchHit(
            id=similar.entity.id, label=similar.entity.label, description=similar.entity.description, match=similar.name
        )
        for similar in find_similar_entities(session, settings, [key])
    ]


def read_entity_mentions(session: Session, entities: Sequence[tables.Entity]) -> list[models.EntityMention]:
    mentions = (
        select(tables.Entity.id, tables.Item.id, tables.File.path, tables.Mention.line, tables.Mention.quote)
        .join_from(tables.Entity, tables.Entity.items)
        .join(tables.Item.mentions)
        .join(tables.Item.range)
        .join(tables.Range.file)
        .where(tables.Entity.id.in_([entity.id for entity in entities]))
        .order_by(tables.Entity.id, tables.File.path, tables.Mention.line)
    )
    return [
        models.EntityMention(entity=entity, item=item, file=file, line=line, quote=quote)
        for entity, item, file, line, quote in session.execute(mentions)
    ]


def merge_entities_into_lowest_id(session: Session, entities: Sequence[tables.Entity]) -> models.FoundEntity:
    """
    The entity with the lowest id is kept. Each id that led to another entity leads to it.
    It gets the items and the files of the others, and one name for each text that it does not have.
    """
    sent = [entity.id for entity in entities]
    kept, *others = session.scalars(
        select(tables.Entity.id).where(tables.Entity.id.in_(sent)).order_by(tables.Entity.id)
    )
    theirs = aliased(tables.Name)
    one_per_text = select(func.min(theirs.id)).where(theirs.entity_id.in_(others)).group_by(theirs.text)
    texts_of_kept = select(theirs.text).where(theirs.entity_id == kept)
    led_to_others = or_(tables.Entity.id.in_(others), tables.Entity.merged_into_id.in_(others))
    session.execute(update(tables.Entity).where(led_to_others).values(merged_into_id=kept))
    session.execute(update(tables.Item).where(tables.Item.entity_id.in_(others)).values(entity_id=kept))
    session.execute(update(tables.File).where(tables.File.entity_id.in_(others)).values(entity_id=kept))
    session.execute(
        update(tables.Name)
        .where(tables.Name.id.in_(one_per_text), tables.Name.text.not_in(texts_of_kept))
        .values(entity_id=kept)
    )
    session.expire_all()
    return models.FoundEntity.model_validate(session.get_one(tables.Entity, kept), from_attributes=True)


def change_entity(session: Session, edited: tables.Entity, change: models.Change) -> models.FoundEntity:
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
            unlink_files(session, edited, paths)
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


def unlink_files(session: Session, entity: tables.Entity, paths: Sequence[str]) -> None:
    """Unlink each file from the entity, in one statement. A path that the entity does not have stops the call."""
    unlinked = update(tables.File).where(tables.File.entity_id == entity.id, tables.File.path.in_(paths))
    done = set(session.scalars(unlinked.values(entity_id=None).returning(tables.File.path)))
    if missing := [path for path in paths if path not in done]:
        raise ValueError(f"{', '.join(missing)} is not linked to this entity")
    session.expire(entity, ["files"])
