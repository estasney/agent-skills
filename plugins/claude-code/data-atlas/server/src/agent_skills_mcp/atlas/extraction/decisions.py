from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.extraction import ItemDecided, ItemsResolved
from agent_skills_mcp.atlas.search.names import index_names
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.ranges import Item, Range


@dataclass(frozen=True)
class ItemDecision:
    """A decision whose item and entity are in the session. A new entity has no id before the flush."""

    item: Item
    entity: Entity


def decide_items(session: Session, decisions: Sequence[ItemDecision]) -> list[ItemDecided]:
    """Make each item the entity of its decision. The entity gets each quote of the item as an alias."""
    for decision in decisions:
        decision.item.entity = decision.entity
        for quote in decision.item.quotes:
            decision.entity.add_alias(quote)
    session.flush()
    index_names(session, [decision.entity for decision in decisions])
    return [ItemDecided(item=decision.item.id, entity=decision.entity.id) for decision in decisions]


def resolve_items(session: Session, text_range: Range, decisions: Sequence[ItemDecision]) -> ItemsResolved:
    decided = decide_items(session, decisions)
    return ItemsResolved(decided=decided, undecided=[item.id for item in text_range.undecided])
