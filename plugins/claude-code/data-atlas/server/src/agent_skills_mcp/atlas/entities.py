from collections.abc import Sequence
from typing import assert_never

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import models
from agent_skills_mcp.atlas.search import index_names
from agent_skills_mcp.atlas.tables import Entity, File, Item, Mention, Range


def read_entity_mentions(session: Session, entities: Sequence[Entity]) -> list[models.EntityMention]:
    mentions = (
        select(Entity.id, Item.id, File.path, Mention.line, Mention.quote)
        .join_from(Entity, Entity.items)
        .join(Item.mentions)
        .join(Item.range)
        .join(Range.file)
        .where(Entity.id.in_([entity.id for entity in entities]))
        .order_by(Entity.id, File.path, Mention.line)
    )
    return [
        models.EntityMention(entity=entity, item=item, file=file, line=line, quote=quote)
        for entity, item, file, line, quote in session.execute(mentions)
    ]


def merge_entities_into_lowest_id(session: Session, entities: Sequence[Entity]) -> models.FoundEntity:
    """
    The entity with the lowest id is kept. It takes the names and the files of the others, and their items.
    Each other id, and each id that led to it, leads to the kept entity.
    """
    sent = [entity.id for entity in entities]
    kept, *others = session.scalars(select(Entity).where(Entity.id.in_(sent)).order_by(Entity.id))
    for other in others:
        other.merge_into(kept)
    gone = [other.id for other in others]
    session.execute(update(Entity).where(Entity.merged_into_id.in_(gone)).values(merged_into_id=kept.id))
    session.execute(update(Item).where(Item.entity_id.in_(gone)).values(entity_id=kept.id))
    return models.FoundEntity.model_validate(kept, from_attributes=True)


def change_entity(session: Session, edited: Entity, change: models.Change) -> models.FoundEntity:
    match change:
        case models.AliasChange(aliases=aliases):
            for alias in aliases:
                edited.add_alias(alias)
        case models.RelabelChange(label=label):
            edited.relabel(label)
        case models.DescribeChange(description=description):
            edited.description = description
        case models.LinkFilesChange(files=paths):
            link_files(session, edited, paths)
        case models.UnlinkFilesChange(unlink_files=paths):
            unlink_files(edited, paths)
        case _ as never:
            assert_never(never)
    try:
        session.flush()
    except IntegrityError as two_alike:
        raise ValueError("Another entity has this label and this description") from two_alike
    index_names(session, [edited])
    return models.FoundEntity.model_validate(edited, from_attributes=True)


def link_files(session: Session, entity: Entity, paths: Sequence[str]) -> None:
    """Link each file to the entity. A file of another entity, or a path outside the inventory, stops the call."""
    found = {file.path: file for file in session.scalars(select(File).where(File.path.in_(paths)))}
    refused: list[str] = []
    for path in paths:
        match found.get(path):
            case None:
                refused.append(f"{path} is not a file in the inventory")
            case File(entity_id=None | entity.id) as free:
                free.entity = entity
            case File(entity_id=owner):
                refused.append(f"{path} is linked to {owner}. Unlink it there first")
            case _ as never:
                assert_never(never)
    if refused:
        raise ValueError(". ".join(refused))


def unlink_files(entity: Entity, paths: Sequence[str]) -> None:
    """Unlink each file from the entity. A path that the entity does not have stops the call."""
    linked = {file.path: file for file in entity.files}
    if missing := [path for path in paths if path not in linked]:
        raise ValueError(f"{', '.join(missing)} is not linked to this entity")
    for path in paths:
        entity.files.remove(linked[path])
