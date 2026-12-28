from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.decisions import MentionDecided, MentionsResolved
from agent_skills_mcp.atlas.search.index import index_names
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.ranges import Mention, Range


@dataclass(frozen=True)
class MentionDecision:
    """A decision whose mention and entity are in the session. A new entity has no id before the flush."""

    mention: Mention
    entity: Entity


def decide_mentions(session: Session, decisions: Sequence[MentionDecision]) -> list[MentionDecided]:
    """Give each mention the entity of its decision. The entity gets each quote of the mention as an alias."""
    for decision in decisions:
        decision.mention.entity = decision.entity
        for quote in decision.mention.quotes:
            decision.entity.add_alias(quote)
    session.flush()
    index_names(session, [decision.entity for decision in decisions])
    return [MentionDecided(mention=decision.mention.id, entity=decision.entity.id) for decision in decisions]


def resolve_mentions(session: Session, text_range: Range, decisions: Sequence[MentionDecision]) -> MentionsResolved:
    decided = decide_mentions(session, decisions)
    return MentionsResolved(decided=decided, undecided=[mention.id for mention in text_range.undecided])
