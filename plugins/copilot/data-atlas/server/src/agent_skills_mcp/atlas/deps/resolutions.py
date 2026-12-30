from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.entities import find_redirect_targets
from agent_skills_mcp.atlas.entities.known import KnownEntityId
from agent_skills_mcp.atlas.models.ranges import Stage
from agent_skills_mcp.atlas.models.resolutions import SentResolutions
from agent_skills_mcp.atlas.resolution.mentions import MentionIdOfMarkedRange, VerifiedResolution
from agent_skills_mcp.atlas.tables.ranges import Mention, Range

sent_resolutions = CallArgument("resolutions")


def get_mentions_of_marked_ranges(
    resolutions: SentResolutions = sent_resolutions, session: Session = SessionDep
) -> list[MentionIdOfMarkedRange]:
    sent = [resolution.mention for resolution in resolutions]
    found = session.scalars(
        select(Mention.id).join(Mention.range).where(Range.stage != Stage.mark, Mention.id.in_(sent))
    ).all()
    if unknown := [mention for mention in sent if mention not in found]:
        raise ToolError(f"{', '.join(unknown)} is not a mention of a range with complete marks")
    return [MentionIdOfMarkedRange(mention) for mention in sent]


def get_entities_of_resolutions(
    resolutions: SentResolutions = sent_resolutions, session: Session = SessionDep
) -> list[KnownEntityId]:
    sent = [resolution.entity for resolution in resolutions]
    targets = find_redirect_targets(session, sent)
    return [targets[entity] for entity in sent]


MentionsOfMarkedRangesDep = Depends(get_mentions_of_marked_ranges)
EntitiesOfResolutionsDep = Depends(get_entities_of_resolutions)


def get_verified_resolutions(
    mentions: list[MentionIdOfMarkedRange] = MentionsOfMarkedRangesDep,
    entities: list[KnownEntityId] = EntitiesOfResolutionsDep,
) -> list[VerifiedResolution]:
    return [VerifiedResolution(mention, entity) for mention, entity in zip(mentions, entities, strict=True)]


VerifiedResolutionsDep = Depends(get_verified_resolutions)
