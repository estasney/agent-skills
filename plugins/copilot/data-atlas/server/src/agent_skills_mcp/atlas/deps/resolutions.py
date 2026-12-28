from collections.abc import Mapping, Sequence
from dataclasses import astuple
from typing import assert_never

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.ranges import RangeToResolveDep
from agent_skills_mcp.atlas.models.ids import EntityId, MentionId
from agent_skills_mcp.atlas.models.ranges import Stage
from agent_skills_mcp.atlas.models.resolutions import CreateResolution, MatchResolution, Resolution
from agent_skills_mcp.atlas.names import NormalizedPair
from agent_skills_mcp.atlas.resolution.mentions import MentionResolution
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.ranges import Mention, Range

sent_resolutions = CallArgument("resolutions")


def parse_resolutions(
    session: Session, resolutions: Sequence[Resolution], mentions: Mapping[MentionId, Mention], place: str
) -> list[MentionResolution]:
    """Each resolution with its mention and its entity."""
    if unknown := [resolution.mention for resolution in resolutions if resolution.mention not in mentions]:
        raise ToolError(f"{', '.join(unknown)} is not a mention of {place}")
    matches: list[EntityId] = []
    creates: list[CreateResolution] = []
    for resolution in resolutions:
        match resolution:
            case MatchResolution(entity=entity):
                matches.append(entity)
            case CreateResolution():
                creates.append(resolution)
            case _ as never:
                assert_never(never)
    known = session.scalars(select(Entity).where(Entity.id.in_(matches)))
    matched = {entity.id: entity.redirect_target for entity in known}
    if unknown := [entity for entity in matches if entity not in matched]:
        raise ToolError(f"{', '.join(unknown)} is not an entity")
    pairs = [astuple(create.normalized_pair) for create in creates]
    same = session.scalars(select(Entity).where(tuple_(Entity.key, Entity.description_key).in_(pairs)))
    taken = {NormalizedPair(entity.key, entity.description_key): entity.redirect_target.id for entity in same}
    refused = [
        f"The create for {create.mention} has the label and the description of {taken[create.normalized_pair]}"
        for create in creates
        if create.normalized_pair in taken
    ]
    if refused:
        raise ToolError(". ".join(refused))

    def choose_entity(resolution: Resolution) -> Entity:
        match resolution:
            case MatchResolution(entity=entity):
                return matched[entity]
            case CreateResolution(label=label, description=description):
                return Entity(label, description)
            case _ as never:
                assert_never(never)

    return [
        MentionResolution(mention=mentions[resolution.mention], entity=choose_entity(resolution))
        for resolution in resolutions
    ]


def get_resolutions_on_range(
    resolutions: Sequence[Resolution] = sent_resolutions,
    known: Range = RangeToResolveDep,
    session: Session = SessionDep,
) -> list[MentionResolution]:
    mentions = {mention.id: mention for mention in known.mentions.values()}
    return parse_resolutions(session, resolutions, mentions, "this range")


def get_resolutions_on_done_mentions(
    resolutions: Sequence[Resolution] = sent_resolutions, session: Session = SessionDep
) -> list[MentionResolution]:
    sent = [resolution.mention for resolution in resolutions]
    done = session.scalars(select(Mention).join(Mention.range).where(Mention.id.in_(sent), Range.stage == Stage.done))
    return parse_resolutions(session, resolutions, {mention.id: mention for mention in done}, "a finished range")


RangeResolutionsDep = Depends(get_resolutions_on_range)
DoneMentionResolutionsDep = Depends(get_resolutions_on_done_mentions)
