from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import Connection, bindparam, case, func, insert, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.engine import execute_each
from agent_skills_mcp.atlas.extraction.marks import build_items
from agent_skills_mcp.atlas.inventory.disk import read_version
from agent_skills_mcp.atlas.models.extraction import Counts, Leased, NothingLeft, Stage
from agent_skills_mcp.atlas.models.inventory import State
from agent_skills_mcp.atlas.queries.chunks import build_held_condition, join_current_files
from agent_skills_mcp.atlas.settings import RangeSearchSettings


@dataclass(frozen=True)
class ReadableChunk:
    id: int
    stage: Stage
    path: str
    text: str


def lease_chunk(connection: Connection, settings: RangeSearchSettings, now: datetime) -> Leased | NothingLeft:
    chunk, passed_over = find_readable_chunk(connection, now)
    execute_each(
        connection,
        update(orm.File).where(orm.File.entity == bindparam("passed_over")).values(state=bindparam("found")),
        [{"passed_over": file, "found": state} for file, state in passed_over.items()],
    )
    match chunk:
        case NothingLeft():
            return chunk
        case ReadableChunk():
            return insert_lease(connection, settings, chunk, now)


def find_readable_chunk(connection: Connection, now: datetime) -> tuple[ReadableChunk | NothingLeft, dict[int, State]]:
    passed_over: dict[int, State] = {}
    for row in connection.execute(
        select(
            orm.Chunk.id,
            orm.Chunk.stage,
            orm.Chunk.start,
            orm.Chunk.stop,
            orm.File.entity,
            orm.File.path,
            orm.Version.hash,
        )
        .select_from(join_current_files())
        .join(orm.Version, orm.Version.id == orm.Chunk.version)
        .where(orm.Chunk.stage != Stage.DONE, ~build_held_condition())
        .order_by(orm.Chunk.stage != Stage.RESOLVE, orm.File.entity, orm.Chunk.start),
        {"now": now.timestamp()},
    ):
        if row.entity in passed_over:
            continue
        match read_version(Path(row.path), row.hash):
            case State() as state:
                passed_over[row.entity] = state
            case whole:
                chunk = ReadableChunk(id=row.id, stage=row.stage, path=row.path, text=whole[row.start : row.stop])
                return chunk, passed_over
    return NothingLeft(), passed_over


def insert_lease(connection: Connection, settings: RangeSearchSettings, chunk: ReadableChunk, now: datetime) -> Leased:
    leased = connection.execute(
        insert(orm.Lease).values(chunk=chunk.id, held_until=settings.compute_lease_end(now)).returning(orm.Lease.id)
    ).scalar_one()
    items = connection.scalars(
        select(orm.Item.id).where(orm.Item.chunk == chunk.id, orm.Item.committed.is_(True)).order_by(orm.Item.id)
    ).all()
    return Leased(
        range=leased,
        stage=chunk.stage,
        path=chunk.path,
        text=chunk.text,
        items=build_items(connection, settings, items),
    )


def count_chunks(connection: Connection, now: datetime) -> Counts:
    progress = case(
        (orm.Chunk.stage == Stage.DONE, "done"),
        (build_held_condition(), "held"),
        (orm.Chunk.stage == Stage.RESOLVE, "waiting_for_resolve"),
        else_="not_leased",
    )
    chunks = Counter(
        dict(
            connection.execute(
                select(progress, func.count()).select_from(join_current_files()).group_by(progress),
                {"now": now.timestamp()},
            ).all()
        )
    )
    files = Counter(
        dict(
            connection.execute(
                select(orm.File.state, func.count())
                .join(orm.Version, orm.Version.id == orm.File.version)
                .where(orm.Version.is_text.is_(True))
                .group_by(orm.File.state)
            ).all()
        )
    )
    return Counts(
        not_leased=chunks["not_leased"],
        held=chunks["held"],
        waiting_for_resolve=chunks["waiting_for_resolve"],
        done=chunks["done"],
        files_changed=files[State.CHANGED],
        files_missing=files[State.MISSING],
        files_unreadable=files[State.UNREADABLE],
    )
