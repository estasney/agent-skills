from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import Connection, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.inventory.disk import read_version
from agent_skills_mcp.atlas.models.extraction import Committed, Stage
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.models.inventory import State
from agent_skills_mcp.atlas.settings import Settings


@dataclass(frozen=True)
class HeldRange:
    lease: int
    chunk: int
    stage: Stage
    text: str
    start: int
    line: int


def commit_stage(connection: Connection, settings: Settings, leased: int, now: datetime) -> Committed:
    held = read_held_range(connection, leased, now)
    match held.stage:
        case Stage.DONE:
            raise Refusal(
                "range",
                f"{Letter.RANGE.format_id(leased)} is done. Its {Stage.MARK} and {Stage.RESOLVE} stages are committed",
                "a range that is not done. Call lease_range for new work",
            )
        case Stage.MARK:
            connection.execute(
                update(orm.Item)
                .where(orm.Item.chunk == held.chunk, orm.Item.lease == held.lease)
                .values(committed=True)
            )
            reached = Stage.RESOLVE
        case Stage.RESOLVE:
            if undecided := list_undecided(connection, held):
                raise Refusal(
                    "range",
                    f"This lease has no decision for {', '.join(map(Letter.ITEM.format_id, undecided))} "
                    f"of {Letter.RANGE.format_id(leased)}",
                    "commit again after every item of the range has a decision",
                )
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
        .where(orm.Lease.id == leased)
    ).one_or_none()
    if row is None:
        raise Refusal(
            "range",
            f"{Letter.RANGE.format_id(leased)} is not a range that lease_range returned",
            "an R id that lease_range returned",
        )
    if row.held_until <= now.timestamp():
        raise Refusal(
            "range",
            f"The lease on {Letter.RANGE.format_id(leased)} ended {now.timestamp() - row.held_until:.0f} seconds ago",
            "the R id of a lease that has not ended. Call lease_range for new work",
        )
    path = Path(row.path)
    match read_version(path, row.hash):
        case State.MISSING:
            raise Refusal(
                "range",
                f"{path} is gone since {Letter.RANGE.format_id(leased)} was leased",
                "a range whose file on disk has the bytes that were read",
            )
        case State.UNREADABLE:
            raise Refusal(
                "range",
                f"{path} is there, but this server cannot read it",
                "it again after this server can read the file",
            )
        case State.CHANGED:
            raise Refusal(
                "range",
                f"The bytes of {path} changed since {Letter.RANGE.format_id(leased)} was leased",
                "a range whose file on disk has the bytes that were read",
            )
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


def renew_lease(connection: Connection, settings: Settings, held: HeldRange, now: datetime) -> None:
    connection.execute(
        update(orm.Lease).where(orm.Lease.id == held.lease).values(held_until=settings.compute_lease_end(now))
    )
