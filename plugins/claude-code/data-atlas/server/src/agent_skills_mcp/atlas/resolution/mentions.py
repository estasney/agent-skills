from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.resolutions import MentionResolved, MentionsResolved
from agent_skills_mcp.atlas.search.index import index_names
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.ranges import Mention, Range


@dataclass(frozen=True)
class MentionResolution:
    """A resolution whose mention and entity are in the session."""

    mention: Mention
    entity: Entity


def resolve_mentions(session: Session, resolutions: Sequence[MentionResolution]) -> list[MentionResolved]:
    """Give each mention the entity of its resolution."""
    for resolution in resolutions:
        resolution.mention.entity = resolution.entity
        for quote in resolution.mention.quotes:
            resolution.entity.add_alias(quote)
    session.flush()
    index_names(session, [resolution.entity for resolution in resolutions])
    return [MentionResolved(mention=resolution.mention.id, entity=resolution.entity.id) for resolution in resolutions]


def resolve_mentions_of_range(
    session: Session, text_range: Range, resolutions: Sequence[MentionResolution]
) -> MentionsResolved:
    resolved = resolve_mentions(session, resolutions)
    return MentionsResolved(resolved=resolved, unresolved=[mention.id for mention in text_range.unresolved])
