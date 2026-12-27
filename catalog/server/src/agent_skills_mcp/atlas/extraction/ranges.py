from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.extraction import (
    Candidate,
    ItemWithCandidates,
    RangesListed,
    RangeWork,
    Stage,
    StageCommitted,
)
from agent_skills_mcp.atlas.search.similar import find_similar_entities
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.ranges import Item, Range


def read_range_work(session: Session, settings: Settings, text_range: Range) -> RangeWork:
    return RangeWork(
        range=text_range.id,
        stage=text_range.stage,
        path=text_range.file.path,
        line=text_range.line,
        text=text_range.text,
        items=describe_items_with_candidates(session, settings, text_range.undecided),
    )


def describe_items_with_candidates(
    session: Session, settings: Settings, items: Sequence[Item]
) -> list[ItemWithCandidates]:
    candidates: defaultdict[str, list[Candidate]] = defaultdict(list)
    for similar in find_similar_entities(session, settings, [item.key for item in items]):
        candidates[similar.key].append(Candidate.model_validate(similar.entity, from_attributes=True))
    return [
        ItemWithCandidates(id=item.id, quotes=item.quotes, candidates=candidates.get(item.key, [])) for item in items
    ]


@dataclass(frozen=True)
class StageCommit:
    """
    A commit that closes the current stage of a range. `next_stage` is the stage that the range gets.
    At the resolve stage, every item of the range has a decision.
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
