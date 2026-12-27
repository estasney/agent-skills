from typing import Annotated

from pydantic import Field
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.decisions import DoneItemDecisionsDep, RangeDecisionsDep
from agent_skills_mcp.atlas.deps.ranges import RangeToResolveDep
from agent_skills_mcp.atlas.extraction.decisions import ItemDecision, decide_items, resolve_items
from agent_skills_mcp.atlas.models.base import Results
from agent_skills_mcp.atlas.models.extraction import Decision, ItemDecided, ItemsResolved
from agent_skills_mcp.atlas.models.ids import ListedRangeId
from agent_skills_mcp.atlas.tables.ranges import Range


def resolve(
    range: ListedRangeId,
    decisions: Annotated[
        list[Decision],
        Field(
            min_length=1,
            description="decisions on items of this range.\n"
            "A decision with `entity` matches an entity that exists.\n"
            "A decision with `label` and `description` creates an entity.",
        ),
    ],
    known: Range = RangeToResolveDep,
    parsed: list[ItemDecision] = RangeDecisionsDep,
    session: Session = SessionDep,
) -> ItemsResolved:
    """
    Decide which entity each item of a range at the resolve stage is.
    A create whose label and description equal those of an entity matches that entity.
    A match on a merged id matches the entity it was merged into.
    The reply lists the items that are still undecided.
    Call it again to decide more items or to change a decision.
    """
    resolved = resolve_items(session, known, parsed)
    session.commit()
    return resolved


def revise(
    decisions: Annotated[list[Decision], Field(min_length=1, description="decisions on items of finished ranges")],
    parsed: list[ItemDecision] = DoneItemDecisionsDep,
    session: Session = SessionDep,
) -> Results[ItemDecided]:
    """
    Change the decision on an item of a finished range.
    """
    decided = decide_items(session, parsed)
    session.commit()
    return Results(result=decided)
