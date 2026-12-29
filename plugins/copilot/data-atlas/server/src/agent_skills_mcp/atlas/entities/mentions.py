from collections.abc import Sequence

from sqlalchemy import Select, select

from agent_skills_mcp.atlas.models.ids import EntityId, MentionId
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.files import Content, File
from agent_skills_mcp.atlas.tables.quotes import Quote
from agent_skills_mcp.atlas.tables.ranges import Mention, Range


def select_entity_mentions(entities: Sequence[EntityId]) -> Select[EntityId, MentionId, str, int, str]:
    """Each quote of each mention of the entities: the entity, the mention, the file, the line and the exact text."""
    return (
        select(
            Entity.id.label("entity"),
            Mention.id.label("mention"),
            File.path.label("file"),
            Content.line_at(Quote.start).label("line"),
            Content.text_between(Quote.start, Quote.stop).label("quote"),
        )
        .join_from(Mention, Mention.entity)
        .join(Mention.quotes)
        .join(Mention.range)
        .join(Range.content)
        .join(Content.file)
        .where(Entity.id.in_(entities))
        .order_by(Entity.id, File.path, Quote.start)
    )
