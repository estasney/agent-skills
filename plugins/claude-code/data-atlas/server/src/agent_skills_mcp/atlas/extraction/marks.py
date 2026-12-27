from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.extraction.directives import TextPlace
from agent_skills_mcp.atlas.extraction.ranges import describe_items_with_candidates
from agent_skills_mcp.atlas.models.extraction import NamesMarked
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.ranges import Range


@dataclass(frozen=True)
class Mark:
    """A name in the text of a range. `place` is the one place that the directive of the mark matches."""

    place: TextPlace


def mark_names(session: Session, settings: Settings, text_range: Range, marks: Sequence[Mark]) -> NamesMarked:
    """Store each mark as a mention of the range. The reply has the item of each mark."""
    items = [text_range.add_mention(mark.place.start, mark.place.stop) for mark in marks]
    session.flush()
    marked = list({item.key: item for item in items}.values())
    return NamesMarked(items=describe_items_with_candidates(session, settings, marked))
