from collections import Counter
from datetime import datetime
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import StringConstraints
from sqlalchemy import (
    ColumnElement,
    Connection,
    Select,
    Text,
    bindparam,
    case,
    exists,
    func,
    insert,
    literal,
    select,
    update,
)

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each, read_next_number
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.reading import find_line_number
from agent_skills_mcp.atlas.records import Closed, EntityId

RangeId = Annotated[str, StringConstraints(pattern=r"^R[1-9][0-9]*$")]


class Stage(StrEnum):
    MARK = "mark"
    RESOLVE = "resolve"
    DONE = "done"


type OpenStage = Literal[Stage.MARK, Stage.RESOLVE]


class Chunk(Closed):
    id: int
    file: EntityId
    version: str
    start: int
    stop: int


class Lease(Closed):
    number: int
    chunk: Chunk
    until: float


class Passage(Closed):
    chunk: Chunk
    path: Path
    text: str
    line: int


class Held(Closed):
    lease: int
    passage: Passage


class UnknownRange(LookupError):
    def __init__(self, leased: str) -> None:
        super().__init__(leased)
        self.leased = leased


class LeaseEnded(LookupError):
    def __init__(self, leased: str, seconds: float) -> None:
        super().__init__(leased, seconds)
        self.leased = leased
        self.seconds = seconds


class FileChanged(ValueError):
    def __init__(self, path: Path | None, leased: str) -> None:
        super().__init__(path, leased)
        self.path = path
        self.leased = leased


class FileMissing(LookupError):
    def __init__(self, path: Path | None, leased: str) -> None:
        super().__init__(path, leased)
        self.path = path
        self.leased = leased


class FileUnreadable(LookupError):
    def __init__(self, path: Path | None, leased: str) -> None:
        super().__init__(path, leased)
        self.path = path
        self.leased = leased


class RangeDone(ValueError):
    def __init__(self, leased: str, stages: tuple[Stage, ...]) -> None:
        super().__init__(leased, stages)
        self.leased = leased
        self.stages = stages


def build_passage(chunk: Chunk, path: Path, whole: str) -> Passage:
    return Passage(
        chunk=chunk,
        path=path,
        text=whole[chunk.start : chunk.stop],
        line=find_line_number(whole, chunk.start),
    )


def split_text(whole: str, size: int) -> list[tuple[int, int]]:
    found: list[tuple[int, int]] = []
    at = 0
    while at < len(whole):
        stop = at + size
        if stop >= len(whole):
            stop = len(whole)
        elif (line := whole.rfind("\n", at, stop)) >= 0:
            stop = line + 1
        found.append((at, stop))
        at = stop
    return found


def add_chunks(connection: Connection, file: EntityId, version: str, spans: list[tuple[int, int]]) -> list[Chunk]:
    chunks = [
        Chunk(id=number, file=file, version=version, start=start, stop=stop)
        for number, (start, stop) in enumerate(spans, read_next_number(connection, orm.Chunk.id))
    ]
    execute_each(connection, insert(orm.Chunk), [each.model_dump() for each in chunks])
    return chunks


def build_held_condition() -> ColumnElement[bool]:
    return exists().where(orm.Lease.chunk == orm.Chunk.id, orm.Lease.held_until > bindparam("now"))


def build_committed_condition(stage: OpenStage) -> ColumnElement[bool]:
    return exists().where(orm.StageCommit.chunk == orm.Chunk.id, orm.StageCommit.stage == stage.value)


def list_chunks(connection: Connection, stage: OpenStage, now: datetime) -> list[Chunk]:
    marked = build_committed_condition(Stage.MARK)
    return [
        Chunk(id=number, file=file, version=version, start=start, stop=stop)
        for number, file, version, start, stop in connection.execute(
            select(orm.Chunk.id, orm.Chunk.file, orm.Chunk.version, orm.Chunk.start, orm.Chunk.stop)
            .where(
                ~build_committed_condition(Stage.RESOLVE),
                marked if stage == Stage.RESOLVE else ~marked,
                ~build_held_condition(),
            )
            .order_by(build_number_order(orm.Chunk.file), orm.Chunk.start),
            {"now": now.timestamp()},
        )
    ]


def list_cut_versions(connection: Connection) -> set[tuple[EntityId, str]]:
    return set(connection.execute(select(orm.Chunk.file, orm.Chunk.version).distinct()))


@cache
def build_states_select() -> Select[str, str, str, int]:
    state = case(
        (build_committed_condition(Stage.RESOLVE), "done"),
        (build_held_condition(), "held"),
        (build_committed_condition(Stage.MARK), "waiting_for_resolve"),
        else_="not_leased",
    ).label("state")
    return select(orm.Chunk.file, orm.Chunk.version, state, func.count()).group_by(
        orm.Chunk.file, orm.Chunk.version, state
    )


def count_chunks(connection: Connection, now: datetime) -> dict[tuple[EntityId, str], Counter[str]]:
    counted: dict[tuple[EntityId, str], Counter[str]] = {}
    for file, version, state, count in connection.execute(build_states_select(), {"now": now.timestamp()}):
        counted.setdefault((file, version), Counter())[state] = count
    return counted


def add_lease(connection: Connection, chunk: Chunk, until: float) -> int:
    return connection.execute(
        insert(orm.Lease).returning(orm.Lease.id), {"chunk": chunk.id, "held_until": until}
    ).scalar_one()


def read_lease(connection: Connection, leased: str) -> Lease:
    match connection.execute(
        select(
            orm.Lease.id,
            orm.Lease.held_until,
            orm.Chunk.id,
            orm.Chunk.file,
            orm.Chunk.version,
            orm.Chunk.start,
            orm.Chunk.stop,
        )
        .join(orm.Chunk, orm.Chunk.id == orm.Lease.chunk)
        .where(orm.Lease.id == literal(leased.removeprefix("R"), Text))
    ).one_or_none():
        case None:
            raise UnknownRange(leased)
        case (number, until, chunk, file, version, start, stop):
            return Lease(
                number=number, chunk=Chunk(id=chunk, file=file, version=version, start=start, stop=stop), until=until
            )


def renew_lease(connection: Connection, number: int, until: float) -> None:
    connection.execute(update(orm.Lease).where(orm.Lease.id == number).values(held_until=until))


def read_stage(connection: Connection, chunk: Chunk) -> Stage:
    committed = set(connection.scalars(select(orm.StageCommit.stage).where(orm.StageCommit.chunk == chunk.id)))
    return next((stage for stage in (Stage.MARK, Stage.RESOLVE) if stage not in committed), Stage.DONE)


def commit_stage(connection: Connection, held: Held, stage: OpenStage) -> None:
    connection.execute(
        insert(orm.StageCommit), {"chunk": held.passage.chunk.id, "stage": stage.value, "lease": held.lease}
    )
