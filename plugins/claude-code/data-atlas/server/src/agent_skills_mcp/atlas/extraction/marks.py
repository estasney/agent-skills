from collections.abc import Sequence

from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.extraction.directives import Directive, find_directive_places
from agent_skills_mcp.atlas.extraction.ranges import describe_items_with_candidates
from agent_skills_mcp.atlas.models.extraction import NamesMarked, UnmatchedDirective
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.ranges import Item, Range


def mark_names(session: Session, settings: Settings, text_range: Range, directives: Sequence[Directive]) -> NamesMarked:
    """Store a mention for each directive that matches one place. The reply names each directive that does not."""
    marked: dict[str, Item] = {}
    unmatched: list[UnmatchedDirective] = []
    for directive in directives:
        match find_directive_places(text_range.text, directive):
            case [place]:
                item = text_range.add_mention(place.start, place.stop)
                marked[item.key] = item
            case places:
                unmatched.append(UnmatchedDirective(directive=directive.root, places=len(places)))
    session.flush()
    return NamesMarked(
        items=describe_items_with_candidates(session, settings, list(marked.values())),
        unmatched=unmatched,
    )
