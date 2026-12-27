from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.entities import EntityMention
from agent_skills_mcp.atlas.tables.entities import Entity, File
from agent_skills_mcp.atlas.tables.ranges import Item, Mention, Range


def read_entity_mentions(session: Session, entities: Sequence[Entity]) -> list[EntityMention]:
    mentions = (
        select(Entity.id, Item.id, File.path, Mention.line, Mention.quote)
        .join_from(Item, Item.entity)
        .join(Item.mentions)
        .join(Item.range)
        .join(Range.file)
        .where(Entity.id.in_([entity.id for entity in entities]))
        .order_by(Entity.id, File.path, Mention.line)
    )
    return [
        EntityMention(entity=entity, item=item, file=file, line=line, quote=quote)
        for entity, item, file, line, quote in session.execute(mentions)
    ]
