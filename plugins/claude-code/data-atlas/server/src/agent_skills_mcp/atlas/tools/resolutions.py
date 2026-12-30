from sqlalchemy import select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import GetSettingsDep, SessionDep
from agent_skills_mcp.atlas.deps.ranges import KnownRangeDep, RangeToResolveDep
from agent_skills_mcp.atlas.deps.resolutions import DoneRangeResolutionsDep, RangeResolutionsDep
from agent_skills_mcp.atlas.models.base import Results
from agent_skills_mcp.atlas.models.mentions import UnresolvedMention
from agent_skills_mcp.atlas.models.resolutions import MentionsResolved, ResolutionsRevised
from agent_skills_mcp.atlas.resolution.mentions import (
    VerifiedResolution,
    describe_unresolved_mentions,
    select_unresolved_mentions,
    store_resolutions,
)
from agent_skills_mcp.atlas.search.similar import find_similar_entities
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.ranges import Mention, Range


def list_unresolved_mentions(
    known_range: Range = KnownRangeDep,
    settings: Settings = GetSettingsDep,
    session: Session = SessionDep,
) -> Results[UnresolvedMention]:
    """
    List the mentions of a range that have no entity yet, each with its quotes and its candidates.
    The candidates are the entities with a name like the name of the mention, the most alike first.
    """
    mentions = session.execute(select_unresolved_mentions(known_range.id)).all()
    similar = find_similar_entities(session, settings, [normalized_name for _, normalized_name, _ in mentions])
    return Results(result=describe_unresolved_mentions(mentions, similar))


def resolve_mentions(
    known_range: Range = RangeToResolveDep,
    verified_resolutions: list[VerifiedResolution] = RangeResolutionsDep,
    session: Session = SessionDep,
) -> MentionsResolved:
    """
    Say which entity each mention of a range at the resolve stage means.
    One mention or one entity that the database does not have fails the whole call.
    The reply has the M ids of the range that are still unresolved. When it has none, the range is done.
    """
    store_resolutions(session, verified_resolutions)
    unresolved = session.scalars(
        select(Mention.id).where(Mention.range_id == known_range.id, Mention.is_unresolved).order_by(Mention.id)
    ).all()
    session.commit()
    return MentionsResolved(unresolved_mentions=list(unresolved))


def revise_resolutions(
    verified_resolutions: list[VerifiedResolution] = DoneRangeResolutionsDep,
    session: Session = SessionDep,
) -> ResolutionsRevised:
    """
    Change the entity of mentions of ranges that are done. get_mentions gives the M ids.
    One mention or one entity that the database does not have fails the whole call.
    """
    store_resolutions(session, verified_resolutions)
    session.commit()
    return ResolutionsRevised(resolutions_revised=len(verified_resolutions))
