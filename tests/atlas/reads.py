from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
from pathlib import Path

from sqlalchemy import Connection, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.entities import search
from agent_skills_mcp.atlas.models.changes import Agent, Body
from agent_skills_mcp.atlas.models.entities import Candidate
from agent_skills_mcp.atlas.models.inventory import Kind, Reason
from agent_skills_mcp.atlas.queries.locations import build_location_condition
from agent_skills_mcp.atlas.queries.places import join_places
from agent_skills_mcp.atlas.settings import Settings

from .tools import call_store


@dataclass(frozen=True)
class Change:
    number: int
    entity: int
    agent: Agent
    at: datetime
    body: Body


@dataclass(frozen=True)
class Filed:
    entry: str
    reason: Reason | None


@dataclass(frozen=True)
class Mention:
    file: int
    version: str
    start: int
    stop: int
    quote: str


@dataclass(frozen=True)
class Kept:
    id: int
    lease: int
    name: str
    mentions: list[Mention]


def read_base(connection: Connection) -> str:
    return connection.scalars(select(orm.Setting.value).where(orm.Setting.name == "base")).one()


def read_label(connection: Connection, entity: int) -> str:
    return search.read_terms(connection, [entity])[entity].label


def read_description(connection: Connection, entity: int) -> str:
    return search.read_terms(connection, [entity])[entity].description


def list_aliases(connection: Connection, entity: int) -> list[str]:
    return search.read_terms(connection, [entity])[entity].aliases


def list_entities(connection: Connection) -> list[int]:
    return list(connection.scalars(select(orm.Entity.id).order_by(orm.Entity.id)))


def read_target(connection: Connection, entity: int) -> int | None:
    return connection.scalar(select(orm.Entity.merged_into).where(orm.Entity.id == entity))


def find_inventoried(connection: Connection, path: str) -> int | None:
    return connection.scalar(select(orm.File.entity).where(orm.File.path == path))


def select_items(connection: Connection) -> list[Kept]:
    found = connection.execute(
        select(
            orm.Item.id,
            orm.Item.lease,
            orm.Item.name,
            orm.Version.file,
            orm.Version.hash,
            orm.Mention.start,
            orm.Mention.stop,
            orm.Mention.quote,
        )
        .select_from(join_places())
        .join(orm.Chunk, orm.Chunk.id == orm.Item.chunk)
        .join(orm.Version, orm.Version.id == orm.Chunk.version)
        .where(orm.Item.committed.is_(True))
        .order_by(orm.Item.id, orm.Mention.start, orm.Mention.stop)
    )
    return [
        Kept(
            id=item,
            lease=lease,
            name=name,
            mentions=[
                Mention(file=row.file, version=row.hash, start=row.start, stop=row.stop, quote=row.quote)
                for row in rows
            ],
        )
        for (item, lease, name), rows in groupby(found, key=lambda row: (row.id, row.lease, row.name))
    ]


def list_items(settings: Settings) -> list[Kept]:
    return call_store(settings.get_engine(), select_items)


def select_inventory(connection: Connection, location: Path) -> list[Filed]:
    return sorted(
        (
            Filed(entry=Path(path).relative_to(location).as_posix(), reason=reason)
            for path, reason in connection.execute(
                select(orm.File.path, orm.File.reason).where(
                    build_location_condition(location), orm.File.kind == Kind.FILE
                )
            )
        ),
        key=lambda each: each.entry,
    )


def read_inventory(settings: Settings, location: Path) -> list[Filed]:
    return call_store(settings.get_engine(), select_inventory, location.expanduser().resolve())


def search_candidates(connection: Connection, name: str, settings: Settings) -> list[Candidate]:
    return search.find_candidates(connection, settings, [name])[name]


def find_candidates(settings: Settings, name: str) -> list[Candidate]:
    return call_store(settings.get_engine(), search_candidates, name, settings)


def list_rows(connection: Connection) -> dict[str, list[tuple[object, ...]]]:
    return {
        table.name: sorted((tuple(row) for row in connection.execute(select(table))), key=repr)
        for table in (*orm.Base.metadata.sorted_tables, *orm.SearchBase.metadata.sorted_tables)
    }


def select_changes(connection: Connection) -> list[Change]:
    return [
        Change(number=number, entity=entity, agent=agent, at=at, body=body)
        for number, entity, agent, at, body in connection.execute(
            select(orm.Change.number, orm.Change.entity, orm.Change.agent, orm.Change.at, orm.Change.body).order_by(
                orm.Change.number
            )
        )
    ]


def list_changes(settings: Settings) -> list[Change]:
    return call_store(settings.get_engine(), select_changes)


def read_history(connection: Connection, entity: int) -> list[Body]:
    return [each.body for each in select_changes(connection) if each.entity == entity]
