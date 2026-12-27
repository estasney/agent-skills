from collections import defaultdict
from collections.abc import Sequence
from typing import assert_never

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.extraction import (
    Candidate,
    ItemsUndecided,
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


def commit_range_stage(text_range: Range) -> StageCommitted | ItemsUndecided:
    match text_range.stage, text_range.undecided:
        case Stage.mark, _:
            text_range.stage = Stage.resolve
        case Stage.resolve, []:
            text_range.stage = Stage.done
        case Stage.resolve, undecided:
            return ItemsUndecided(undecided=[item.id for item in undecided])
        case Stage.done, _:
            raise ValueError("The range is done")
        case _ as never:
            assert_never(never)
    return StageCommitted(range=text_range.id, stage=text_range.stage)


def list_ranges_by_stage(session: Session) -> RangesListed:
    current = select(Range.id).where(Range.is_current)
    done = select(func.count()).select_from(Range).where(Range.is_current)
    return RangesListed(
        unmarked=list(session.scalars(current.where(Range.stage == Stage.mark))),
        unresolved=list(session.scalars(current.where(Range.stage == Stage.resolve))),
        done=session.scalars(done.where(Range.stage == Stage.done)).one(),
    )
