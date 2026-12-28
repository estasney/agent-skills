from typing import Annotated

from pydantic import Field
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.decisions import DoneMentionDecisionsDep, RangeDecisionsDep
from agent_skills_mcp.atlas.deps.ranges import RangeToResolveDep
from agent_skills_mcp.atlas.models.base import Results
from agent_skills_mcp.atlas.models.decisions import Decisions, MentionDecided, MentionsResolved
from agent_skills_mcp.atlas.models.ids import ListedRangeId
from agent_skills_mcp.atlas.resolution.decisions import MentionDecision, decide_mentions, resolve_mentions
from agent_skills_mcp.atlas.tables.ranges import Range


def resolve(
    range: ListedRangeId,
    decisions: Annotated[
        Decisions,
        Field(
            min_length=1,
            description="decisions on mentions of this range.\n"
            "A decision of kind `match` matches the mention to an entity that exists.\n"
            "A decision of kind `create` creates an entity for the mention.",
        ),
    ],
    known: Range = RangeToResolveDep,
    parsed: list[MentionDecision] = RangeDecisionsDep,
    session: Session = SessionDep,
) -> MentionsResolved:
    """
    Decide which entity each mention of a range at the resolve stage means.
    No two entities have the same label and the same description.
    Case and extra white space do not count.
    A create with the label and the description of an entity fails the whole call, and the call decides nothing.
    The error names that entity.
    Match the mention to it and send all decisions again.
    Two creates in one call with the same label and description fail the whole call too.
    A match on a merged id matches the entity it was merged into.
    The reply lists the mentions that are still undecided.
    Call it again to decide more mentions or to change a decision.
    """
    resolved = resolve_mentions(session, known, parsed)
    session.commit()
    return resolved


def revise(
    decisions: Annotated[Decisions, Field(min_length=1, description="decisions on mentions of finished ranges")],
    parsed: list[MentionDecision] = DoneMentionDecisionsDep,
    session: Session = SessionDep,
) -> Results[MentionDecided]:
    """
    Change the decision on a mention of a finished range.
    A create follows the same rules as in resolve.
    """
    decided = decide_mentions(session, parsed)
    session.commit()
    return Results(result=decided)
