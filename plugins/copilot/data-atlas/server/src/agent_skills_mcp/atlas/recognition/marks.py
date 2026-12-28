from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.marks import NamesMarked
from agent_skills_mcp.atlas.ranges.candidates import describe_mentions_with_candidates
from agent_skills_mcp.atlas.recognition.directives import TextPlace
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.ranges import Range


@dataclass(frozen=True)
class Mark:
    """A name in the text of a range. `place` is the one place that the directive of the mark matches."""

    place: TextPlace


def mark_names(session: Session, settings: Settings, text_range: Range, marks: Sequence[Mark]) -> NamesMarked:
    """Store each mark as a quote of a mention of the range. The reply has the mention of each mark."""
    mentions = [text_range.add_quote(mark.place.start, mark.place.stop) for mark in marks]
    session.flush()
    marked = list({mention.key: mention for mention in mentions}.values())
    return NamesMarked(mentions=describe_mentions_with_candidates(session, settings, marked))
