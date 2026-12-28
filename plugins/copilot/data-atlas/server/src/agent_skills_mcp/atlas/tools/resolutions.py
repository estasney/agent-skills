from typing import Annotated

from pydantic import Field
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.ranges import RangeToResolveDep
from agent_skills_mcp.atlas.deps.resolutions import DoneMentionResolutionsDep, RangeResolutionsDep
from agent_skills_mcp.atlas.models.base import Results
from agent_skills_mcp.atlas.models.ids import ListedRangeId
from agent_skills_mcp.atlas.models.resolutions import MentionResolved, MentionsResolved, Resolutions
from agent_skills_mcp.atlas.resolution.mentions import MentionResolution, resolve_mentions, resolve_mentions_of_range
from agent_skills_mcp.atlas.tables.ranges import Range


def resolve(
    range: ListedRangeId,
    resolutions: Annotated[
        Resolutions,
        Field(
            min_length=1,
            description="resolutions for mentions of this range.\n"
            "A resolution of kind `match` matches the mention to an entity that exists.\n"
            "A resolution of kind `create` creates an entity for the mention.",
        ),
    ],
    known: Range = RangeToResolveDep,
    parsed: list[MentionResolution] = RangeResolutionsDep,
    session: Session = SessionDep,
) -> MentionsResolved:
    """
    Resolve each mention of a range at the resolve stage: say which entity it means.
    No two entities have the same label and the same description.
    Case and extra white space do not count.
    A create with the label and the description of an entity fails the whole call, and the call resolves nothing.
    The error names that entity.
    Match the mention to it and send all resolutions again.
    Two creates in one call with the same label and description fail the whole call too.
    A match on a merged id matches the entity it was merged into.
    The reply lists the mentions that are still unresolved.
    Call it again to resolve more mentions or to change a resolution.
    """
    resolved = resolve_mentions_of_range(session, known, parsed)
    session.commit()
    return resolved


def revise(
    resolutions: Annotated[Resolutions, Field(min_length=1, description="resolutions for mentions of finished ranges")],
    parsed: list[MentionResolution] = DoneMentionResolutionsDep,
    session: Session = SessionDep,
) -> Results[MentionResolved]:
    """
    Change the resolution of a mention of a finished range.
    A create follows the same rules as in resolve.
    """
    resolved = resolve_mentions(session, parsed)
    session.commit()
    return Results(result=resolved)
