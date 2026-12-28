from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.entities import EntityMention
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.files import Content, File
from agent_skills_mcp.atlas.tables.quotes import Quote
from agent_skills_mcp.atlas.tables.ranges import Mention, Range


def read_entity_mentions(session: Session, entities: Sequence[Entity]) -> list[EntityMention]:
    quotes = (
        select(Entity.id, Mention.id, File.path, Quote.line, Quote.text)
        .join_from(Mention, Mention.entity)
        .join(Mention.quoted_at)
        .join(Mention.range)
        .join(Range.content)
        .join(Content.file)
        .where(Entity.id.in_([entity.id for entity in entities]))
        .order_by(Entity.id, File.path, Quote.line)
    )
    return [
        EntityMention(entity=entity, mention=mention, file=file, line=line, quote=quote)
        for entity, mention, file, line, quote in session.execute(quotes)
    ]
