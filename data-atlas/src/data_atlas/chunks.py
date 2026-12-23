import sqlite3
import time
from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import StringConstraints

from data_atlas.places import Places
from data_atlas.reading import FileReader, State, line_at
from data_atlas.records import Closed, EntityId
from data_atlas.rows import rows, text

RangeId = Annotated[str, StringConstraints(pattern=r"^R[1-9][0-9]*$")]


class Stage(StrEnum):
    MARK = "mark"
    RESOLVE = "resolve"
    DONE = "done"


class Chunk(Closed):
    id: int
    file: EntityId
    version: str
    start: int
    stop: int


class Held(Closed):
    lease: int
    chunk: Chunk
    path: Path
    text: str
    line: int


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


class RangeDone(ValueError):
    def __init__(self, leased: str, stages: tuple[Stage, ...]) -> None:
        super().__init__(leased, stages)
        self.leased = leased
        self.stages = stages


def moment() -> float:
    return time.time()


def chunks(whole: str, size: int) -> list[tuple[int, int]]:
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


def chunk_of(found: tuple[str | int | None, ...]) -> Chunk:
    match found:
        case (int(number), str(file), str(version), int(start), int(stop)):
            return Chunk(id=number, file=file, version=version, start=start, stop=stop)
        case _:
            raise TypeError(found)


def number_of(leased: str) -> int:
    return int(leased.removeprefix("R"))


class ChunkStore:
    def __init__(self, connection: sqlite3.Connection, places: Places, reader: FileReader) -> None:
        self.connection = connection
        self.places = places
        self.reader = reader

    def prepare(self) -> None:
        for table in (
            "CREATE TABLE IF NOT EXISTS chunk (id INTEGER PRIMARY KEY, file TEXT NOT NULL, version TEXT NOT NULL, "
            "start INTEGER NOT NULL, stop INTEGER NOT NULL, UNIQUE (file, version, start)) STRICT",
            "CREATE TABLE IF NOT EXISTS lease (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "chunk INTEGER NOT NULL REFERENCES chunk (id), held_until REAL NOT NULL) STRICT",
            "CREATE INDEX IF NOT EXISTS lease_chunk ON lease (chunk, held_until)",
            "CREATE TABLE IF NOT EXISTS stage_commit (chunk INTEGER NOT NULL REFERENCES chunk (id), "
            "stage TEXT NOT NULL CHECK (stage IN ('mark', 'resolve')), lease INTEGER NOT NULL REFERENCES lease (id), "
            "PRIMARY KEY (chunk, stage)) STRICT",
        ):
            self.connection.execute(table)

    def read_clock(self) -> float:
        return moment()

    def add_lease(self, chunk: Chunk, held_until: float) -> int:
        return (
            self.connection.execute(
                "INSERT INTO lease (chunk, held_until) VALUES (?, ?)", (chunk.id, held_until)
            ).lastrowid
            or 0
        )

    def commit_stage(self, held: Held, stage: Stage) -> None:
        self.connection.execute("INSERT INTO stage_commit VALUES (?, ?, ?)", (held.chunk.id, stage, held.lease))

    def resolve_chunks(self, now: float) -> list[Chunk]:
        return [
            chunk_of(found)
            for found in rows(
                self.connection,
                "SELECT c.id, c.file, c.version, c.start, c.stop FROM chunk c "
                "WHERE EXISTS (SELECT 1 FROM stage_commit s WHERE s.chunk = c.id AND s.stage = 'mark') "
                "AND NOT EXISTS (SELECT 1 FROM stage_commit s WHERE s.chunk = c.id AND s.stage = 'resolve') "
                "AND NOT EXISTS (SELECT 1 FROM lease l WHERE l.chunk = c.id AND l.held_until > ?) "
                "ORDER BY CAST(substr(c.file, 2) AS INTEGER), c.start",
                str(now),
            )
        ]

    def open_chunks(self, now: float) -> list[Chunk]:
        return [
            chunk_of(found)
            for found in rows(
                self.connection,
                "SELECT c.id, c.file, c.version, c.start, c.stop FROM chunk c "
                "WHERE NOT EXISTS (SELECT 1 FROM stage_commit s WHERE s.chunk = c.id AND s.stage = 'mark') "
                "AND NOT EXISTS (SELECT 1 FROM lease l WHERE l.chunk = c.id AND l.held_until > ?) "
                "ORDER BY CAST(substr(c.file, 2) AS INTEGER), c.start",
                str(now),
            )
        ]

    def chunked(self) -> set[tuple[str, str]]:
        return {
            (text(file), text(version))
            for file, version in rows(self.connection, "SELECT DISTINCT file, version FROM chunk")
        }

    def first_held(self, found: list[Chunk]) -> Held | None:
        versions = dict(self.places.inventory_files())
        seen: dict[str, tuple[Path | None, str | State]] = {}
        for each in found:
            if versions.get(each.file) != each.version:
                continue
            if each.file not in seen:
                seen[each.file] = self.reader.current(each.file, each.version)
            match seen[each.file]:
                case (Path() as path, str(whole)):
                    return Held(
                        lease=0,
                        chunk=each,
                        path=path,
                        text=whole[each.start : each.stop],
                        line=line_at(whole, each.start),
                    )
                case _:
                    continue
        return None

    def reopened(self, now: float) -> Held | None:
        return self.first_held(self.open_chunks(now))

    def first_new(self, size: int) -> Held | None:
        done = self.chunked()
        for file, version in self.places.inventory_files():
            if (file, version) in done:
                continue
            match self.reader.current(file, version):
                case (Path() as path, str(whole)) if whole:
                    made = [
                        Chunk(
                            id=self.connection.execute(
                                "INSERT INTO chunk (file, version, start, stop) VALUES (?, ?, ?, ?)",
                                (file, version, start, stop),
                            ).lastrowid
                            or 0,
                            file=file,
                            version=version,
                            start=start,
                            stop=stop,
                        )
                        for start, stop in chunks(whole, size)
                    ]
                    return Held(
                        lease=0,
                        chunk=made[0],
                        path=path,
                        text=whole[made[0].start : made[0].stop],
                        line=line_at(whole, made[0].start),
                    )
                case _:
                    continue
        return None

    def held(self, leased: str, now: float) -> Held:
        found: list[tuple[object, ...]] = self.connection.execute(
            "SELECT l.held_until, c.id, c.file, c.version, c.start, c.stop FROM lease l JOIN chunk c ON c.id = l.chunk "
            "WHERE l.id = ?",
            (number_of(leased),),
        ).fetchall()
        match found:
            case [(float(until), int(number), str(file), str(version), int(start), int(stop))]:
                chunk = Chunk(id=number, file=file, version=version, start=start, stop=stop)
            case _:
                raise UnknownRange(leased)
        if until <= now:
            raise LeaseEnded(leased, now - until)
        match self.reader.current(chunk.file, chunk.version):
            case (Path() as path, str(whole)):
                return Held(
                    lease=number_of(leased),
                    chunk=chunk,
                    path=path,
                    text=whole[chunk.start : chunk.stop],
                    line=line_at(whole, chunk.start),
                )
            case (path, State.MISSING):
                raise FileMissing(path, leased)
            case (path, _):
                raise FileChanged(path, leased)

    def renewed(self, lease: int, now: float, seconds: float) -> None:
        self.connection.execute("UPDATE lease SET held_until = ? WHERE id = ?", (now + seconds, lease))

    def mark_committed(self, chunk: Chunk) -> bool:
        return bool(rows(self.connection, "SELECT 1 FROM stage_commit WHERE chunk = ? AND stage = 'mark'", chunk.id))

    def resolve_committed(self, chunk: Chunk) -> bool:
        return bool(rows(self.connection, "SELECT 1 FROM stage_commit WHERE chunk = ? AND stage = 'resolve'", chunk.id))
