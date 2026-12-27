import asyncio
from collections.abc import Callable, Mapping, Sequence
from typing import assert_never

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session
from uncalled_for import CallArgument, without_dependencies

from agent_skills_mcp.atlas.extraction import ItemDecision
from agent_skills_mcp.atlas.models import CreateDecision, Decision, EntityId, ItemId, MatchDecision, RangeId, Stage
from agent_skills_mcp.atlas.sessions import open_session
from agent_skills_mcp.atlas.settings import get_settings
from agent_skills_mcp.atlas.tables import Entity, Item, Range

GetSettingsDep = Depends(get_settings)

SessionDep = Depends(open_session)
sent_entities = CallArgument("entities")


def get_known_entities(entities: Sequence[EntityId] = sent_entities, session: Session = SessionDep) -> list[Entity]:
    """The entity that each sent id leads to after merges, in the order of the ids."""
    known = session.scalars(select(Entity).where(Entity.id.in_(entities)))
    targets = {entity.id: entity.merge_target for entity in known}
    if unknown := [each for each in entities if each not in targets]:
        raise ToolError(f"{', '.join(unknown)} is not an entity")
    return [targets[each] for each in entities]


KnownEntitiesDep = Depends(get_known_entities)
sent_entity = CallArgument("entity")


def get_known_entity(sent: EntityId = sent_entity, session: Session = SessionDep) -> Entity:
    """The entity that the sent id leads to after merges."""
    match session.get(Entity, sent):
        case None:
            raise ToolError(f"{sent} is not an entity")
        case known:
            return known.merge_target


KnownEntityDep = Depends(get_known_entity)
sent_range = CallArgument("range")


def get_known_range(sent: RangeId = sent_range, session: Session = SessionDep) -> Range:
    """The range of the sent id, with its file, its items and their mentions. It is part of the work of the last survey."""
    match session.get(Range, sent):
        case Range(is_current=True) as known:
            return known
        case _:
            raise ToolError(f"{sent} is not a range of the inventory")


KnownRangeDep = Depends(get_known_range)


def get_range_to_mark(known: Range = KnownRangeDep) -> Range:
    if known.stage is not Stage.mark:
        raise ToolError(f"{known.id} is at stage {known.stage}. It takes marks at stage {Stage.mark} only")
    return known


def get_range_to_resolve(known: Range = KnownRangeDep) -> Range:
    if known.stage is not Stage.resolve:
        raise ToolError(f"{known.id} is at stage {known.stage}. It takes decisions at stage {Stage.resolve} only")
    return known


RangeToMarkDep = Depends(get_range_to_mark)
RangeToResolveDep = Depends(get_range_to_resolve)
sent_decisions = CallArgument("decisions")


def parse_decisions(
    session: Session, decisions: Sequence[Decision], items: Mapping[ItemId, Item], place: str
) -> list[ItemDecision]:
    """
    Each decision with its item and its entity. An item outside `items` or an id of no entity stops the call.
    A create with the label and the description of an entity is that entity, and two equal creates are one new entity.
    """
    if unknown := [decision.item for decision in decisions if decision.item not in items]:
        raise ToolError(f"{', '.join(unknown)} is not an item of {place}")
    matches: list[EntityId] = []
    creates: list[tuple[str, str]] = []
    for decision in decisions:
        match decision:
            case MatchDecision(entity=entity):
                matches.append(entity)
            case CreateDecision(label=label, description=description):
                creates.append((label, description))
            case _ as never:
                assert_never(never)
    known = session.scalars(select(Entity).where(Entity.id.in_(matches)))
    matched = {entity.id: entity.merge_target for entity in known}
    if unknown := [entity for entity in matches if entity not in matched]:
        raise ToolError(f"{', '.join(unknown)} is not an entity")
    same = session.scalars(select(Entity).where(tuple_(Entity.label, Entity.description).in_(creates)))
    described = {(entity.label, entity.description): entity.merge_target for entity in same}
    described |= {pair: Entity(*pair) for pair in dict.fromkeys(creates) if pair not in described}
    parsed: list[ItemDecision] = []
    for decision in decisions:
        match decision:
            case MatchDecision(item=item, entity=entity):
                parsed.append(ItemDecision(item=items[item], entity=matched[entity]))
            case CreateDecision(item=item, label=label, description=description):
                parsed.append(ItemDecision(item=items[item], entity=described[label, description]))
            case _ as never:
                assert_never(never)
    return parsed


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


def run_command(command: Callable[..., None]) -> None:
    """Call a function that is not a tool with its dependencies resolved, as the server does for a tool."""
    asyncio.run(without_dependencies(command)())
