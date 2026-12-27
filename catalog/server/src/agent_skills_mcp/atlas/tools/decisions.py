from typing import Annotated

from pydantic import Field
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.decisions import DoneItemDecisionsDep, RangeDecisionsDep
from agent_skills_mcp.atlas.deps.ranges import RangeToResolveDep
from agent_skills_mcp.atlas.models.base import Results
from agent_skills_mcp.atlas.models.decisions import Decisions, ItemDecided, ItemsResolved
from agent_skills_mcp.atlas.models.ids import ListedRangeId
from agent_skills_mcp.atlas.resolution.decisions import ItemDecision, decide_items, resolve_items
from agent_skills_mcp.atlas.tables.ranges import Range


def resolve(
    range: ListedRangeId,
    decisions: Annotated[
        Decisions,
        Field(
            min_length=1,
            description="decisions on items of this range.\n"
            "A decision of kind `match` matches the item to an entity that exists.\n"
            "A decision of kind `create` creates an entity for the item.",
        ),
    ],
    known: Range = RangeToResolveDep,
    parsed: list[ItemDecision] = RangeDecisionsDep,
    session: Session = SessionDep,
) -> ItemsResolved:
    """
    Decide which entity each item of a range at the resolve stage is.
    No two entities have the same label and the same description.
    Case and extra white space do not count.
    A create with the label and the description of an entity fails the whole call, and the call decides nothing.
    The error names that entity.
    Match the item to it and send all decisions again.
    Two creates in one call with the same label and description fail the whole call too.
    A match on a merged id matches the entity it was merged into.
    The reply lists the items that are still undecided.
    Call it again to decide more items or to change a decision.
    """
    resolved = resolve_items(session, known, parsed)
    session.commit()
    return resolved


def revise(
    decisions: Annotated[Decisions, Field(min_length=1, description="decisions on items of finished ranges")],
    parsed: list[ItemDecision] = DoneItemDecisionsDep,
    session: Session = SessionDep,
) -> Results[ItemDecided]:
    """
    Change the decision on an item of a finished range.
    A create follows the same rules as in resolve.
    """
    decided = decide_items(session, parsed)
    session.commit()
    return Results(result=decided)
