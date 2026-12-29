from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.ranges import RangeToResolveDep
from agent_skills_mcp.atlas.models.ranges import Stage
from agent_skills_mcp.atlas.models.resolutions import SentResolutions
from agent_skills_mcp.atlas.resolution.mentions import (
    KnownEntityId,
    MentionIdOfDoneRange,
    MentionIdOfRange,
    VerifiedResolution,
)
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.ranges import Mention, Range

sent_resolutions = CallArgument("resolutions")


def get_mentions_of_range(
    resolutions: SentResolutions = sent_resolutions,
    known_range: Range = RangeToResolveDep,
    session: Session = SessionDep,
) -> list[MentionIdOfRange]:
    sent = [resolution.mention for resolution in resolutions]
    found = session.scalars(select(Mention.id).where(Mention.range_id == known_range.id, Mention.id.in_(sent))).all()
    if unknown := [mention for mention in sent if mention not in found]:
        raise ToolError(f"{', '.join(unknown)} is not a mention of {known_range.id}")
    return [MentionIdOfRange(mention) for mention in sent]


def get_mentions_of_done_ranges(
    resolutions: SentResolutions = sent_resolutions, session: Session = SessionDep
) -> list[MentionIdOfDoneRange]:
    sent = [resolution.mention for resolution in resolutions]
    found = session.scalars(
        select(Mention.id).join(Mention.range).where(Range.stage == Stage.done, Mention.id.in_(sent))
    ).all()
    if unknown := [mention for mention in sent if mention not in found]:
        raise ToolError(f"{', '.join(unknown)} is not a mention of a range that is done")
    return [MentionIdOfDoneRange(mention) for mention in sent]


def get_entities_of_resolutions(
    resolutions: SentResolutions = sent_resolutions, session: Session = SessionDep
) -> list[KnownEntityId]:
    sent = [resolution.entity for resolution in resolutions]
    found = session.scalars(select(Entity.id).where(Entity.id.in_(sent))).all()
    if unknown := [entity for entity in sent if entity not in found]:
        raise ToolError(f"{', '.join(unknown)} is not an entity")
    return [KnownEntityId(entity) for entity in sent]


MentionsOfRangeDep = Depends(get_mentions_of_range)
MentionsOfDoneRangesDep = Depends(get_mentions_of_done_ranges)
EntitiesOfResolutionsDep = Depends(get_entities_of_resolutions)


def get_verified_resolutions(
    mentions: list[MentionIdOfRange] = MentionsOfRangeDep,
    entities: list[KnownEntityId] = EntitiesOfResolutionsDep,
) -> list[VerifiedResolution]:
    return [VerifiedResolution(mention, entity) for mention, entity in zip(mentions, entities, strict=True)]


def get_resolutions_of_done_ranges(
    mentions: list[MentionIdOfDoneRange] = MentionsOfDoneRangesDep,
    entities: list[KnownEntityId] = EntitiesOfResolutionsDep,
) -> list[VerifiedResolution]:
    return [VerifiedResolution(mention, entity) for mention, entity in zip(mentions, entities, strict=True)]


RangeResolutionsDep = Depends(get_verified_resolutions)
DoneRangeResolutionsDep = Depends(get_resolutions_of_done_ranges)
