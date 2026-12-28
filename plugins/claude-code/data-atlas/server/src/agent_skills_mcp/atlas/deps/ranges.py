from typing import assert_never

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.models.ids import RangeId
from agent_skills_mcp.atlas.models.ranges import Stage
from agent_skills_mcp.atlas.ranges.stages import StageCommit
from agent_skills_mcp.atlas.tables.ranges import Range

sent_range = CallArgument("range")


def get_known_range(sent: RangeId = sent_range, session: Session = SessionDep) -> Range:
    """
    The range of the sent id, with its content, the file of that content, its mentions and their quotes.
    It is part of the work of the last survey. The text of the range and of its content is not read here.
    """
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


def get_stage_commit(known: Range = KnownRangeDep) -> StageCommit:
    """
    The commit that closes the current stage of the range. A range at the done stage stops the call.
    A range at the resolve stage with a mention that has no decision stops the call. The error names each such mention.
    """
    match known.stage, known.undecided:
        case Stage.mark, _:
            return StageCommit(text_range=known, next_stage=Stage.resolve)
        case Stage.resolve, []:
            return StageCommit(text_range=known, next_stage=Stage.done)
        case Stage.resolve, undecided:
            mentions = ", ".join(mention.id for mention in undecided)
            raise ToolError(f"{known.id} has no decision for {mentions}. It stays at stage {Stage.resolve}")
        case Stage.done, _:
            raise ToolError(f"{known.id} is at stage {Stage.done}. It has no stage to close")
        case _ as never:
            assert_never(never)


RangeToMarkDep = Depends(get_range_to_mark)
RangeToResolveDep = Depends(get_range_to_resolve)
StageCommitDep = Depends(get_stage_commit)
