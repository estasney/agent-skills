import sqlite3
import time
from collections import Counter
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

from pydantic import StringConstraints

from agent_skills_mcp.atlas.reading import find_line_number
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.rows import fetch_rows, require_number, require_text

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


def read_time() -> float:
    return time.time()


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


def parse_chunk(found: tuple[str | int | None, ...]) -> Chunk:
    match found:
        case (int(number), str(file), str(version), int(start), int(stop)):
            return Chunk(id=number, file=file, version=version, start=start, stop=stop)
        case _:
            raise TypeError(found)


class ChunkStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def get_schema(self) -> str:
        return """
    CREATE TABLE IF NOT EXISTS chunk (
        id INTEGER PRIMARY KEY,
        file TEXT NOT NULL,
        version TEXT NOT NULL,
        start INTEGER NOT NULL,
        stop INTEGER NOT NULL,
        UNIQUE (file, version, start)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS lease (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chunk INTEGER NOT NULL REFERENCES chunk (id),
        held_until REAL NOT NULL
    ) STRICT;
    CREATE INDEX IF NOT EXISTS lease_chunk ON lease (chunk, held_until);
    CREATE TABLE IF NOT EXISTS stage_commit (
        chunk INTEGER NOT NULL REFERENCES chunk (id),
        stage TEXT NOT NULL CHECK (stage IN ('mark', 'resolve')),
        lease INTEGER NOT NULL REFERENCES lease (id),
        PRIMARY KEY (chunk, stage)
    ) STRICT;
    """

    def read_clock(self) -> float:
        return read_time()

    def add_chunks(self, file: EntityId, version: str, spans: list[tuple[int, int]]) -> list[Chunk]:
        return [
            Chunk(
                id=require_number(
                    self.connection.execute(
                        "INSERT INTO chunk (file, version, start, stop) VALUES (?, ?, ?, ?)",
                        (file, version, start, stop),
                    ).lastrowid
                ),
                file=file,
                version=version,
                start=start,
                stop=stop,
            )
            for start, stop in spans
        ]

    def list_chunks(self, stage: OpenStage, now: float) -> list[Chunk]:
        return [
            parse_chunk(found)
            for found in fetch_rows(
                self.connection,
                "SELECT c.id, c.file, c.version, c.start, c.stop FROM chunk c "
                "LEFT JOIN stage_commit m ON m.chunk = c.id AND m.stage = 'mark' "
                "LEFT JOIN stage_commit r ON r.chunk = c.id AND r.stage = 'resolve' "
                "WHERE r.chunk IS NULL AND ? = CASE WHEN m.chunk IS NULL THEN 'mark' ELSE 'resolve' END "
                "AND NOT EXISTS (SELECT 1 FROM lease l WHERE l.chunk = c.id AND l.held_until > ?) "
                "ORDER BY CAST(substr(c.file, 2) AS INTEGER), c.start",
                stage,
                now,
            )
        ]

    def list_cut_versions(self) -> set[tuple[EntityId, str]]:
        return {
            (require_text(file), require_text(version))
            for file, version in fetch_rows(self.connection, "SELECT DISTINCT file, version FROM chunk")
        }

    def count_chunks(self, file: EntityId, version: str, now: float) -> Counter[str]:
        return Counter(
            {
                require_text(state): require_number(count)
                for state, count in fetch_rows(
                    self.connection,
                    "SELECT CASE "
                    "WHEN EXISTS (SELECT 1 FROM stage_commit s WHERE s.chunk = c.id AND s.stage = 'resolve') THEN 'done' "
                    "WHEN EXISTS (SELECT 1 FROM lease l WHERE l.chunk = c.id AND l.held_until > ?) THEN 'held' "
                    "WHEN EXISTS (SELECT 1 FROM stage_commit s WHERE s.chunk = c.id AND s.stage = 'mark') "
                    "THEN 'waiting_for_resolve' ELSE 'not_leased' END AS state, count(*) "
                    "FROM chunk c WHERE c.file = ? AND c.version = ? GROUP BY state",
                    now,
                    file,
                    version,
                )
            }
        )

    def add_lease(self, chunk: Chunk, until: float) -> int:
        return require_number(
            self.connection.execute("INSERT INTO lease (chunk, held_until) VALUES (?, ?)", (chunk.id, until)).lastrowid
        )

    def read_lease(self, leased: str) -> Lease:
        found: list[tuple[object, ...]] = self.connection.execute(
            "SELECT l.id, l.held_until, c.id, c.file, c.version, c.start, c.stop FROM lease l "
            "JOIN chunk c ON c.id = l.chunk WHERE l.id = ?",
            (leased.removeprefix("R"),),
        ).fetchall()
        match found:
            case [(int(number), float(until), int(chunk), str(file), str(version), int(start), int(stop))]:
                return Lease(
                    number=number,
                    chunk=Chunk(id=chunk, file=file, version=version, start=start, stop=stop),
                    until=until,
                )
            case _:
                raise UnknownRange(leased)

    def renew_lease(self, number: int, until: float) -> None:
        self.connection.execute("UPDATE lease SET held_until = ? WHERE id = ?", (until, number))

    def read_stage(self, chunk: Chunk) -> Stage:
        committed = {
            stage
            for (stage,) in fetch_rows(self.connection, "SELECT stage FROM stage_commit WHERE chunk = ?", chunk.id)
        }
        return next((stage for stage in (Stage.MARK, Stage.RESOLVE) if stage not in committed), Stage.DONE)

    def commit_stage(self, held: Held, stage: OpenStage) -> None:
        self.connection.execute("INSERT INTO stage_commit VALUES (?, ?, ?)", (held.passage.chunk.id, stage, held.lease))
