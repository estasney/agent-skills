from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import Connection, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.errors import (
    FileChanged,
    FileMissing,
    FileUnreadable,
    LeaseEnded,
    RangeDone,
    Undecided,
    UnknownRange,
)
from agent_skills_mcp.atlas.inventory.disk import read_version
from agent_skills_mcp.atlas.models.extraction import Committed, Stage
from agent_skills_mcp.atlas.models.inventory import State
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.settings import RangeSettings


@dataclass(frozen=True)
class HeldRange:
    lease: int
    chunk: int
    stage: Stage
    text: str
    start: int
    line: int


def commit_stage(connection: Connection, settings: RangeSettings, leased: int, now: datetime) -> Committed:
    held = read_held_range(connection, leased, now)
    match held.stage:
        case Stage.DONE:
            raise RangeDone(leased)
        case Stage.MARK:
            connection.execute(
                update(orm.Item)
                .where(orm.Item.chunk == held.chunk, orm.Item.lease == held.lease)
                .values(committed=True)
            )
            reached = Stage.RESOLVE
        case Stage.RESOLVE:
            if undecided := list_undecided(connection, held):
                raise Undecided(leased, undecided)
            reached = Stage.DONE
    connection.execute(update(orm.Chunk).where(orm.Chunk.id == held.chunk).values(stage=reached))
    renew_lease(connection, settings, held, now)
    return Committed(range=leased, stage=reached)


def read_held_range(connection: Connection, leased: int, now: datetime) -> HeldRange:
    row = connection.execute(
        select(
            orm.Lease.id,
            orm.Lease.held_until,
            orm.Lease.chunk,
            orm.Chunk.stage,
            orm.Chunk.start,
            orm.Chunk.stop,
            orm.Version.hash,
            orm.File.path,
        )
        .join(orm.Chunk, orm.Chunk.id == orm.Lease.chunk)
        .join(orm.Version, orm.Version.id == orm.Chunk.version)
        .join(orm.File, orm.File.entity == orm.Version.file)
        .where(orm.Lease.id.in_(build_set("leases", list[int]))),
        {"leases": [leased]},
    ).one_or_none()
    if row is None:
        raise UnknownRange(leased)
    if row.held_until <= now.timestamp():
        raise LeaseEnded(leased, now.timestamp() - row.held_until)
    path = Path(row.path)
    match read_version(path, row.hash):
        case State.MISSING:
            raise FileMissing(path, leased)
        case State.UNREADABLE:
            raise FileUnreadable(path)
        case State.CHANGED:
            raise FileChanged(path, leased)
        case whole:
            return HeldRange(
                lease=row.id,
                chunk=row.chunk,
                stage=row.stage,
                text=whole[row.start : row.stop],
                start=row.start,
                line=whole.count("\n", 0, row.start) + 1,
            )


def list_undecided(connection: Connection, held: HeldRange) -> list[int]:
    return list(
        connection.scalars(
            select(orm.Item.id)
            .where(
                orm.Item.chunk == held.chunk,
                orm.Item.committed.is_(True),
                orm.Item.decided_in.is_distinct_from(held.lease),
            )
            .order_by(orm.Item.id)
        )
    )


def renew_lease(connection: Connection, settings: RangeSettings, held: HeldRange, now: datetime) -> None:
    connection.execute(
        update(orm.Lease).where(orm.Lease.id == held.lease).values(held_until=settings.compute_lease_end(now))
    )
