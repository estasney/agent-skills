from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.models.ids import ListedRangeId
from agent_skills_mcp.atlas.models.ranges import Stage
from agent_skills_mcp.atlas.tables.ranges import Range

sent_range = CallArgument("range")


def get_known_range(range_id: ListedRangeId = sent_range, session: Session = SessionDep) -> Range:
    """The current range of the sent id."""
    match session.get(Range, range_id):
        case Range(is_current=True) as known_range:
            return known_range
        case _:
            raise ToolError(f"{range_id} is not a range of the inventory")


KnownRangeDep = Depends(get_known_range)


def get_range_to_mark(known_range: Range = KnownRangeDep) -> Range:
    if known_range.stage is not Stage.mark:
        raise ToolError(f"{known_range.id} is at stage {known_range.stage}. It takes marks at stage {Stage.mark} only")
    return known_range


def get_range_to_resolve(known_range: Range = KnownRangeDep) -> Range:
    if known_range.stage is not Stage.resolve:
        raise ToolError(
            f"{known_range.id} is at stage {known_range.stage}. It takes resolutions at stage {Stage.resolve} only"
        )
    return known_range


RangeToMarkDep = Depends(get_range_to_mark)
RangeToResolveDep = Depends(get_range_to_resolve)
