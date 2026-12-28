from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import GetSettingsDep, SessionDep
from agent_skills_mcp.atlas.deps.ranges import KnownRangeDep, StageCommitDep
from agent_skills_mcp.atlas.models.ids import ListedRangeId
from agent_skills_mcp.atlas.models.ranges import RangesListed, RangeWork, StageCommitted
from agent_skills_mcp.atlas.ranges.read import read_range_work
from agent_skills_mcp.atlas.ranges.stages import StageCommit, commit_range_stage, list_ranges_by_stage
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.ranges import Range


def list_ranges(
    session: Session = SessionDep,
) -> RangesListed:
    """
    List the ranges of the listed files that have work.
    The reply has the R ids that wait for marks in `unmarked` and the R ids that wait for resolutions in `unresolved`.
    It has the number of ranges that are done.
    """
    return list_ranges_by_stage(session)


def read_range(
    range: ListedRangeId,
    known: Range = KnownRangeDep,
    settings: Settings = GetSettingsDep,
    session: Session = SessionDep,
) -> RangeWork:
    """
    Read one range of text and its work.
    The reply has the stage of the range.
    It also has the absolute path of the file, the line where the range starts, and the text.
    The text is the one that the last survey read.
    The mentions are the ones that have no resolution yet.
    """
    return read_range_work(session, settings, known)


def commit(
    range: ListedRangeId,
    stage_commit: StageCommit = StageCommitDep,
    session: Session = SessionDep,
) -> StageCommitted:
    """
    Close the current stage of a range.
    At the mark stage its marks become the mentions to resolve.
    At the resolve stage the range is done.
    A commit at the resolve stage fails when a mention has no resolution, and then nothing changes.
    The error names each such mention.
    Call resolve for them and commit again.
    A commit of a range that is done fails.
    """
    committed = commit_range_stage(stage_commit)
    session.commit()
    return committed
