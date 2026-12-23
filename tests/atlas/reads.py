from datetime import datetime
from itertools import groupby
from pathlib import Path

import pytest
from pydantic import AwareDatetime
from sqlalchemy import Connection, and_, select

from agent_skills_mcp.atlas import entities, orm, places, search, statements, terms
from agent_skills_mcp.atlas.chunks import RangeId, Stage
from agent_skills_mcp.atlas.holding import read_holdings
from agent_skills_mcp.atlas.ids import check_entity
from agent_skills_mcp.atlas.inventory import Reason, Row
from agent_skills_mcp.atlas.listing import resolve_location
from agent_skills_mcp.atlas.places import find_source, list_files
from agent_skills_mcp.atlas.queries.folders import build_folder_walk
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.records import (
    Agent,
    Change,
    Closed,
    DateTimeValue,
    DecimalValue,
    EntityId,
    EntityValue,
    Statement,
    StringValue,
    Value,
)
from agent_skills_mcp.atlas.search import Candidate
from agent_skills_mcp.atlas.settings import SearchSettings, load_settings
from agent_skills_mcp.atlas.tagging import NotSurveyed
from agent_skills_mcp.atlas.vocabulary import Start

from .tools import call_store, open_store


class Ref(Closed):
    id: EntityId
    removed: bool


class Read(Closed):
    id: str
    property: Ref
    value: Ref | StringValue | DecimalValue | DateTimeValue
    references: list[str]


class Entity(Closed):
    id: EntityId
    label: str | None
    removed: bool
    statements: list[Read]


class Step(Closed):
    seq: int
    at: AwareDatetime
    agent: Agent
    label: str | None
    description: str | None
    statements: list[Statement]


class Scoped(Closed):
    scope: EntityId
    statements: list[Read]


def read_label(connection: Connection, entity: str) -> str | None:
    return terms.read_labels(connection, [entity]).get(entity)


def read_description(connection: Connection, entity: str) -> str | None:
    return terms.read_descriptions(connection, [entity]).get(entity)


def list_aliases(connection: Connection, entity: str) -> list[str]:
    return terms.list_aliases(connection, [entity])[entity]


def list_statements(connection: Connection, entity: str) -> list[Statement]:
    return statements.list_statements(connection, [entity])[entity]


def is_removed(connection: Connection, entity: str) -> bool:
    return entities.is_removed(read_holdings(connection, [entity])[entity])


def read_redirect(connection: Connection, entity: str) -> EntityId | None:
    return connection.scalar(select(orm.Redirect.target).where(orm.Redirect.entity == entity))


def find_inventoried(connection: Connection, path: str) -> EntityId | None:
    return places.find_inventoried(connection, [path]).get(path)


def is_alive(start: int, end: int | None, seq: int) -> bool:
    return start <= seq and (end is None or end > seq)


def build_ref(connection: Connection, entity: str) -> Ref:
    return Ref(id=entity, removed=is_removed(connection, entity))


def build_read(connection: Connection, statement: Statement) -> Read:
    match statement.value:
        case EntityValue(id=value):
            shown: Ref | StringValue | DecimalValue | DateTimeValue = build_ref(connection, value)
        case other:
            shown = other
    return Read(
        id=statement.id,
        property=build_ref(connection, statement.property),
        value=shown,
        references=sorted(statement.references, key=lambda each: int(each[1:])),
    )


def read_entity(connection: Connection, entity: str) -> Entity:
    check_entity(connection, entity)
    return Entity(
        id=entity,
        label=read_label(connection, entity),
        removed=is_removed(connection, entity),
        statements=[build_read(connection, statement) for statement in list_statements(connection, entity)],
    )


def read_history(connection: Connection, entity: str) -> list[Step]:
    check_entity(connection, entity)
    added = connection.execute(
        select(orm.History.body, orm.History.from_seq, orm.History.to_seq).where(orm.History.subject == entity)
    ).all()
    labels = connection.execute(
        select(orm.LabelHistory.label, orm.LabelHistory.from_seq, orm.LabelHistory.to_seq).where(
            orm.LabelHistory.entity == entity
        )
    ).all()
    descriptions = connection.execute(
        select(
            orm.DescriptionHistory.description, orm.DescriptionHistory.from_seq, orm.DescriptionHistory.to_seq
        ).where(orm.DescriptionHistory.entity == entity)
    ).all()
    changes = connection.execute(
        select(orm.Change.seq, orm.Change.at, orm.Change.agent)
        .where(orm.Change.entity == entity)
        .order_by(orm.Change.seq)
    )
    return [
        Step(
            seq=seq,
            at=datetime.fromisoformat(at),
            agent=agent,
            label=next((label for label, start, end in labels if is_alive(start, end, seq)), None),
            description=next((found for found, start, end in descriptions if is_alive(start, end, seq)), None),
            statements=sorted(
                (statement for statement, start, end in added if is_alive(start, end, seq)),
                key=lambda each: int(each.id[1:]),
            ),
        )
        for seq, at, agent in changes
    ]


def find_parent(connection: Connection, entity: str) -> EntityId | None:
    for statement in list_statements(connection, entity):
        match statement:
            case Statement(property=Start.PART_OF, value=EntityValue(id=found)):
                return found
            case _:
                continue
    return None


def read_scopes(connection: Connection, entity: str) -> list[Scoped]:
    check_entity(connection, entity)
    seen: list[str] = []
    at: str | None = entity
    while at is not None and at not in seen and not is_removed(connection, at):
        seen.append(at)
        at = find_parent(connection, at)
    return [
        Scoped(
            scope=scope,
            statements=[build_read(connection, statement) for statement in list_statements(connection, scope)],
        )
        for scope in seen
    ]


def list_inside(connection: Connection, entity: str) -> list[EntityId]:
    below = build_folder_walk(entity)
    return list(
        connection.scalars(select(below.c.id).where(below.c.id != entity).order_by(build_number_order(below.c.id)))
    )


class Mention(Closed):
    file: EntityId
    version: str
    start: int
    end: int
    quote: str


class Kept(Closed):
    id: str
    range: RangeId
    name: str
    mentions: list[Mention]


def select_items(connection: Connection) -> list[Kept]:
    found = connection.execute(
        select(
            orm.Item.id,
            orm.Item.range,
            orm.Item.name,
            orm.Annotation.file,
            orm.Annotation.version,
            orm.Annotation.start,
            orm.Annotation.stop,
            orm.Annotation.exact,
        )
        .join(orm.StageCommit, and_(orm.StageCommit.lease == orm.Item.range, orm.StageCommit.stage == Stage.MARK))
        .join(orm.Mention, orm.Mention.item == orm.Item.id)
        .join(orm.Annotation, orm.Annotation.id == orm.Mention.annotation)
        .order_by(orm.Item.id, orm.Annotation.start, orm.Annotation.stop)
    )
    return [
        Kept(
            id=f"M{item}",
            range=f"R{lease}",
            name=name,
            mentions=[
                Mention(file=row.file, version=row.version, start=row.start, end=row.stop, quote=row.exact)
                for row in rows
            ],
        )
        for (item, lease, name), rows in groupby(found, key=lambda row: (row.id, row.range, row.name))
    ]


def list_items(database: Path) -> list[Kept]:
    return call_store(open_store(database), select_items)


def select_inventory(connection: Connection, root: Path) -> list[Row]:
    source = find_source(connection, root)
    if source is None:
        raise NotSurveyed(root)
    return [
        Row(entry=entry, reason=None if reason is None else Reason(reason))
        for _, entry, reason in list_files(connection, source)
    ]


def read_inventory(database: Path, location: Path) -> list[Row]:
    return call_store(open_store(database), select_inventory, resolve_location(location))


def search_candidates(connection: Connection, name: str, settings: SearchSettings) -> list[Candidate]:
    return search.find_candidates(connection, [name], settings)[name]


def find_candidates(database: Path, name: str) -> list[Candidate]:
    return call_store(open_store(database), search_candidates, name, load_settings(SearchSettings))


def list_rows(connection: Connection) -> dict[str, list[tuple[object, ...]]]:
    return {
        table.name: sorted((tuple(row) for row in connection.execute(select(table))), key=repr)
        for table in (*orm.Base.metadata.sorted_tables, *orm.SearchBase.metadata.sorted_tables)
    }


def select_changes(connection: Connection) -> list[Change]:
    return [
        Change(number=number, entity=entity, seq=seq, agent=agent, at=datetime.fromisoformat(at), body=body)
        for number, entity, seq, agent, at, body in connection.execute(
            select(
                orm.Change.number, orm.Change.entity, orm.Change.seq, orm.Change.agent, orm.Change.at, orm.Change.body
            ).order_by(orm.Change.number)
        )
    ]


def list_changes(database: Path) -> list[Change]:
    return call_store(open_store(database), select_changes)


def require_string(value: Value) -> str:
    match value:
        case StringValue(value=text):
            return text
        case other:
            pytest.fail(f"{other} is not a string")
