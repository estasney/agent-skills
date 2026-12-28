from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.ranges import RangesListed, Stage, StageCommitted
from agent_skills_mcp.atlas.tables.ranges import Range


@dataclass(frozen=True)
class StageCommit:
    """
    A commit that closes the current stage of a range. `next_stage` is the stage that the range gets.
    At the resolve stage, every mention of the range has a decision.
    """

    text_range: Range
    next_stage: Stage


def commit_range_stage(commit: StageCommit) -> StageCommitted:
    commit.text_range.stage = commit.next_stage
    return StageCommitted(range=commit.text_range.id, stage=commit.next_stage)


def list_ranges_by_stage(session: Session) -> RangesListed:
    current = select(Range.id).where(Range.is_current)
    done = select(func.count()).select_from(Range).where(Range.is_current)
    return RangesListed(
        unmarked=list(session.scalars(current.where(Range.stage == Stage.mark))),
        unresolved=list(session.scalars(current.where(Range.stage == Stage.resolve))),
        done=session.scalars(done.where(Range.stage == Stage.done)).one(),
    )
