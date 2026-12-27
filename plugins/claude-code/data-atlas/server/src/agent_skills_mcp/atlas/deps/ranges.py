from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.models.extraction import Stage
from agent_skills_mcp.atlas.models.ids import RangeId
from agent_skills_mcp.atlas.tables.ranges import Range

sent_range = CallArgument("range")


def get_known_range(sent: RangeId = sent_range, session: Session = SessionDep) -> Range:
    """The range of the sent id, with its file, its items and their mentions. It is part of the work of the last survey."""
    match session.get(Range, sent):
        case Range(is_current=True) as known:
            return known
        case _:
            raise ToolError(f"{sent} is not a range of the inventory")


KnownRangeDep = Depends(get_known_range)


def get_range_to_mark(known: Range = KnownRangeDep) -> Range:
    if known.stage is not Stage.mark:
        raise ToolError(f"{known.id} is at stage {known.stage}. It takes marks at stage {Stage.mark} only")
    return known


def get_range_to_resolve(known: Range = KnownRangeDep) -> Range:
    if known.stage is not Stage.resolve:
        raise ToolError(f"{known.id} is at stage {known.stage}. It takes decisions at stage {Stage.resolve} only")
    return known


RangeToMarkDep = Depends(get_range_to_mark)
RangeToResolveDep = Depends(get_range_to_resolve)
