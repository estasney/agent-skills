from collections.abc import Collection
from datetime import datetime

from sqlalchemy import Connection

from agent_skills_mcp.atlas.editing import build_statements, choose_claims, has_changes
from agent_skills_mcp.atlas.entities import BuiltIn, RemovedEntity, check_unique, find_name_owners, require_changeable
from agent_skills_mcp.atlas.holding import Holding, read_holdings
from agent_skills_mcp.atlas.ids import UnknownEntity, read_counters, save_counters
from agent_skills_mcp.atlas.log import record_changes
from agent_skills_mcp.atlas.places import is_inventoried
from agent_skills_mcp.atlas.records import Agent, Body, EntityId, ItemId, Statement
from agent_skills_mcp.atlas.statements import list_statements
from agent_skills_mcp.atlas.terms import list_descriptions


class Inventoried(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(entity)
        self.entity = entity


type Barred = UnknownEntity | BuiltIn | RemovedEntity | Inventoried


class MergeRefused(ValueError):
    def __init__(self, failures: dict[int, Barred]) -> None:
        super().__init__(failures)
        self.failures = failures


class SameEntity(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(entity)
        self.entity = entity


def build_gain(
    kept: Holding,
    gone: list[Holding],
    statements: list[Statement],
    removed: list[str],
    label: str | None,
    description: str | None,
) -> Body:
    return Body(
        label=label,
        set_label=label != kept.label,
        description=description,
        set_description=description != kept.description,
        aliases_added=sorted({name for each in gone for name in each.list_names()} - {*kept.aliases, label}),
        added=statements,
        removed=removed,
        mentions_added=sorted(mention for each in gone for mention in each.mentions),
    )


def require_mergeable(connection: Connection, entity: ItemId) -> EntityId:
    target = require_changeable(connection, entity)
    if is_inventoried(list_statements(connection, [target])[target]):
        raise Inventoried(target)
    return target


def require_targets(connection: Connection, entities: list[ItemId]) -> frozenset[EntityId]:
    targets: list[EntityId] = []
    failures: dict[int, Barred] = {}
    for index, entity in enumerate(entities):
        try:
            targets.append(require_mergeable(connection, entity))
        except (UnknownEntity, BuiltIn, RemovedEntity, Inventoried) as why:
            failures[index] = why
    if failures:
        raise MergeRefused(failures)
    if len(set(targets)) == 1:
        raise SameEntity(targets[0])
    return frozenset(targets)


def merge_targets(connection: Connection, agent: Agent, entities: frozenset[EntityId], now: datetime) -> EntityId:
    ids = sorted(entities, key=lambda each: int(each[1:]))
    holdings = read_holdings(connection, ids)
    descriptions = list_descriptions(connection, ids)
    kept, *gone = [holdings[each] for each in ids]
    label = next((each.label for each in holdings.values() if each.label is not None), None)
    description = next((each.description for each in holdings.values() if each.description is not None), None)
    if label is not None and description is not None and (label, description) != (kept.label, kept.description):
        owners = find_name_owners(connection, [label], [description])
        check_unique(owners, label, description, path=None, besides=entities)
    counters = read_counters(connection)
    change = choose_claims([claim for each in gone for claim in each.list_claims()], [], kept.statements)
    statements = build_statements(counters, kept.entity, change.add)
    save_counters(connection, counters)
    gain = build_gain(kept, gone, statements, change.remove, label, description)
    carried = build_carried(
        {*descriptions[kept.entity], description},
        description,
        [text for each in gone for text in descriptions[each.entity]],
    )
    record_changes(
        connection,
        agent,
        now,
        [
            *((each.entity, each.build_removal(kept.entity)) for each in gone),
            *((kept.entity, body) for body in (gain, *carried) if has_changes(body)),
        ],
    )
    return kept.entity


def build_carried(known: Collection[str | None], current: str | None, descriptions: list[str]) -> list[Body]:
    carried = [each for each in dict.fromkeys(descriptions) if each not in known]
    return [Body(description=each, set_description=True) for each in ([*carried, current] if carried else [])]
