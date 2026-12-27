from collections.abc import Sequence
from typing import assert_never

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import models
from agent_skills_mcp.atlas.tables import Entity, File, Item, Mention, Name, Range, Role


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
    The entity with the lowest id is kept. Each other id, and each id that led to it, leads to the kept entity.
    The kept entity gets the items, the files and the names of the others. Each of those names is an alias of it.
    The names of an entity are a set, so a name that the kept entity has is not moved. It is deleted with the rest.
    """
    sent = [entity.id for entity in entities]
    kept, *others = session.scalars(select(Entity.id).where(Entity.id.in_(sent)).order_by(Entity.id))
    connection = session.connection()
    connection.execute(
        update(Entity).where(or_(Entity.id.in_(others), Entity.merged_into_id.in_(others))).values(merged_into_id=kept)
    )
    connection.execute(update(Item).where(Item.entity_id.in_(others)).values(entity_id=kept))
    connection.execute(update(File).where(File.entity_id.in_(others)).values(entity_id=kept))
    names_of_others = Name.entity_id.in_(others)
    connection.execute(
        update(Name).prefix_with("OR IGNORE").where(names_of_others).values(entity_id=kept, role=Role.alias)
    )
    connection.execute(delete(Name).where(names_of_others))
    session.expire_all()
    return models.FoundEntity.model_validate(session.get_one(Entity, kept), from_attributes=True)


def change_entity(session: Session, edited: Entity, change: models.Change) -> models.FoundEntity:
    match change:
        case models.AliasChange(aliases=aliases):
            for alias in aliases:
                edited.add_alias(alias)
        case models.RelabelChange(label=label):
            refuse_the_words_of_another_entity(session, edited, label, edited.description)
            edited.relabel(label)
        case models.DescribeChange(description=description):
            refuse_the_words_of_another_entity(session, edited, edited.label, description)
            edited.description = description
        case models.LinkFilesChange(files=paths):
            link_files(session, edited, paths)
        case models.UnlinkFilesChange(unlink_files=paths):
            unlink_files(edited, paths)
        case _ as never:
            assert_never(never)
    return models.FoundEntity.model_validate(edited, from_attributes=True)


def refuse_the_words_of_another_entity(session: Session, edited: Entity, label: str, description: str) -> None:
    """No two entities have the same label and the same description."""
    other = select(Entity.id).where(Entity.label == label, Entity.description == description, Entity.id != edited.id)
    if owner := session.scalars(other).first():
        raise ValueError(f"{owner} has this label and this description")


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
