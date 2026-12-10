"""The store file as a whole: where it may be, its checkpoint and its copy."""

import sqlite3
from collections.abc import Generator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import Connection, create_engine
from sqlalchemy.pool import NullPool

from agent_skills_mcp.atlas.db import read_only_url
from agent_skills_mcp.atlas.tracking import SourcePath, read_source_paths


@dataclass(frozen=True)
class StoreCopy:
    path: Path
    size: int
    """Bytes."""
    claims: int
    """Claims in the copy."""


def inside_source_text(location: Path, source: str) -> str:
    """The one refusal of a store, copy or export path inside a source, and of a source that holds the store."""
    return (
        f"{location} is inside the source {source}. The store, its copies and its exports stay outside every "
        "tracked source, so that no build reads them as part of a source. Choose a path outside it."
    )


def refuse_inside_source(location: Path, sources: Sequence[SourcePath]) -> str | None:
    """
    The refusal of a location that a source's directory or file is or holds, after links are resolved, naming the
    first such source. None: the location is outside every source.
    """
    resolved = location.resolve()
    for source in sources:
        if resolved.is_relative_to(source.path.resolve()):
            return inside_source_text(location, f"{source.key} at {source.path}")
    return None


@contextmanager
def lockless_connection(store: Path) -> Generator[Connection]:
    """
    A read-only connection to the store that reads every table and holds no write lock: no wait for a writer. For
    the tables that the reader engine does not read.
    """
    engine = create_engine(read_only_url(store), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            yield connection
    finally:
        engine.dispose()


def read_tracked_paths(store: Path) -> list[SourcePath]:
    """The tracked source paths of every project, read without a lock: no wait for a writer."""
    with lockless_connection(store) as connection:
        return read_source_paths(connection)


def checkpoint(store: Path) -> bool:
    """
    A truncating checkpoint of the write-ahead log. Waits one second at most for other connections. False: a reader
    or a writer still held the log, so it is not truncated. Nothing is lost: the log holds the rest.
    """
    with closing(sqlite3.connect(store, timeout=1, isolation_level=None)) as connection:
        busy = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
    return busy == 0


def unfinished_checkpoint_line(store: Path) -> str:
    return (
        f"The write-ahead log of {store} is not truncated: another connection held it. The store lost nothing; the "
        "next end of a run or export truncates it."
    )


def copy_store(store: Path, target: Path) -> StoreCopy:
    """
    The whole store as one file, by `VACUUM INTO` in one read transaction: consistent while other connections
    write. SQLite refuses a target that exists and is not empty.
    """
    with closing(sqlite3.connect(f"file:{quote(str(store))}?mode=ro", uri=True, isolation_level=None)) as source:
        source.execute("VACUUM INTO ?", (str(target),))
    with closing(sqlite3.connect(f"file:{quote(str(target))}?mode=ro", uri=True, isolation_level=None)) as copy:
        claims = copy.execute("SELECT count(*) FROM claim").fetchone()[0]
    return StoreCopy(path=target, size=target.stat().st_size, claims=claims)
