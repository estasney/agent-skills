from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection

from agent_skills_mcp.atlas.editing import choose_claims, has_changes, write_statements
from agent_skills_mcp.atlas.entities import BuiltIn, RemovedEntity, check_unique, require_changeable
from agent_skills_mcp.atlas.ids import UnknownEntity
from agent_skills_mcp.atlas.log import record_change
from agent_skills_mcp.atlas.mentions import list_annotations
from agent_skills_mcp.atlas.places import is_inventoried
from agent_skills_mcp.atlas.records import Agent, Body, Claim, EntityId, ItemId, Statement
from agent_skills_mcp.atlas.statements import list_statements
from agent_skills_mcp.atlas.terms import list_aliases, list_descriptions, read_description, read_label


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


@dataclass(frozen=True)
class Holding:
    entity: EntityId
    label: str | None
    description: str | None
    aliases: list[str]
    descriptions: list[str]
    statements: list[Statement]
    mentions: list[int]

    def list_names(self) -> list[str]:
        return [*([self.label] if self.label is not None else []), *self.aliases]

    def list_claims(self) -> list[Claim]:
        return [Claim(property=each.property, value=each.value, references=each.references) for each in self.statements]

    def build_removal(self, kept: EntityId) -> Body:
        return Body(
            set_label=self.label is not None,
            set_description=self.description is not None,
            aliases_removed=self.aliases,
            redirect=kept,
            removed=[each.id for each in self.statements],
            mentions_removed=self.mentions,
        )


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
    if is_inventoried(connection, target):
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


def read_holding(connection: Connection, entity: EntityId) -> Holding:
    return Holding(
        entity=entity,
        label=read_label(connection, entity),
        description=read_description(connection, entity),
        aliases=list_aliases(connection, entity),
        descriptions=list_descriptions(connection, entity),
        statements=list_statements(connection, entity),
        mentions=list_annotations(connection, entity),
    )


def merge_targets(connection: Connection, agent: Agent, entities: frozenset[EntityId], now: datetime) -> EntityId:
    ids = sorted(entities, key=lambda each: int(each[1:]))
    held = [read_holding(connection, entity) for entity in ids]
    kept, *gone = held
    label = next((each.label for each in held if each.label is not None), None)
    description = next((each.description for each in held if each.description is not None), None)
    if (label, description) != (kept.label, kept.description):
        check_unique(connection, label, description, set(ids))
    for each in gone:
        record_change(connection, agent, now, each.entity, each.build_removal(kept.entity))
    change = choose_claims([claim for each in gone for claim in each.list_claims()], [], kept.statements)
    statements = write_statements(connection, kept.entity, change.add)
    gain = build_gain(kept, gone, statements, change.remove, label, description)
    if has_changes(gain):
        record_change(connection, agent, now, kept.entity, gain)
    carry_descriptions(connection, agent, now, kept.entity, [text for each in gone for text in each.descriptions])
    return kept.entity


def carry_descriptions(
    connection: Connection, agent: Agent, now: datetime, kept: EntityId, descriptions: list[str]
) -> None:
    known = list_descriptions(connection, kept)
    current = read_description(connection, kept)
    if carried := [each for each in dict.fromkeys(descriptions) if each not in known]:
        for each in [*carried, current]:
            record_change(connection, agent, now, kept, Body(description=each, set_description=True))
