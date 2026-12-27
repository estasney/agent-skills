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
from agent_skills_mcp.atlas.models.decisions import CreateDecision, Decision, MatchDecision
from agent_skills_mcp.atlas.models.ids import EntityId, ItemId
from agent_skills_mcp.atlas.models.ranges import Stage
from agent_skills_mcp.atlas.names import NormalizedPair
from agent_skills_mcp.atlas.resolution.decisions import ItemDecision
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.ranges import Item, Range

sent_decisions = CallArgument("decisions")


def parse_decisions(
    session: Session, decisions: Sequence[Decision], items: Mapping[ItemId, Item], place: str
) -> list[ItemDecision]:
    """
    Each decision with its item and its entity. An item outside `items` or an id of no entity stops the call.
    A create with the normalized pair of an entity stops the call. The error names the redirect target of that entity.
    """
    if unknown := [decision.item for decision in decisions if decision.item not in items]:
        raise ToolError(f"{', '.join(unknown)} is not an item of {place}")
    matches: list[EntityId] = []
    creates: list[CreateDecision] = []
    for decision in decisions:
        match decision:
            case MatchDecision(entity=entity):
                matches.append(entity)
            case CreateDecision():
                creates.append(decision)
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
        f"The create for {create.item} has the label and the description of {taken[create.normalized_pair]}"
        for create in creates
        if create.normalized_pair in taken
    ]
    if refused:
        raise ToolError(". ".join(refused))

    def choose_entity(decision: Decision) -> Entity:
        match decision:
            case MatchDecision(entity=entity):
                return matched[entity]
            case CreateDecision(label=label, description=description):
                return Entity(label, description)
            case _ as never:
                assert_never(never)

    return [ItemDecision(item=items[decision.item], entity=choose_entity(decision)) for decision in decisions]


def get_decisions_on_range(
    decisions: Sequence[Decision] = sent_decisions, known: Range = RangeToResolveDep, session: Session = SessionDep
) -> list[ItemDecision]:
    return parse_decisions(session, decisions, {item.id: item for item in known.items.values()}, "this range")


def get_decisions_on_done_items(
    decisions: Sequence[Decision] = sent_decisions, session: Session = SessionDep
) -> list[ItemDecision]:
    sent = [decision.item for decision in decisions]
    done = session.scalars(select(Item).join(Item.range).where(Item.id.in_(sent), Range.stage == Stage.done))
    return parse_decisions(session, decisions, {item.id: item for item in done}, "a finished range")


RangeDecisionsDep = Depends(get_decisions_on_range)
DoneItemDecisionsDep = Depends(get_decisions_on_done_items)
