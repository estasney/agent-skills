"""
The database of an atlas directory: `.work/atlas.sqlite`, with the derived index, the load offsets and the task
ledger. Several server processes can open it at the same time.
"""

# Not for SQL: the authorizer, the progress handler, the length limit and the reading of double-quoted words belong
# to the driver's connection, and SQLAlchemy has no construct for them. This module takes the driver connection
# from SQLAlchemy and needs the driver's constants.
import errno
import re
import sqlite3
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Self
from urllib.parse import quote
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, Connection, Engine, create_engine, event, inspect, text
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import ConnectionPoolEntry, NullPool

from agent_skills_mcp.atlas.index import index_tables

type Authorizer = Callable[[int, str | None, str | None, str | None, str | None], int]


@dataclass(frozen=True)
class StoredSchema:
    names: frozenset[str]
    """The tables and views that the database holds."""
    at_head: bool
    """The database stands at the newest migration."""


@dataclass(frozen=True)
class AtlasDatabase:
    """
    `writer` serves the code that writes: each of its transactions is an immediate transaction, which serializes
    writers. `reader` serves reads of the index, the lookups and SQL from an agent: each of its transactions reads
    one snapshot without a write lock, and the database refuses on it every write and every read outside the
    index tables and the view.
    """

    writer: Engine
    reader: Engine


def create_in_wal_mode(path: Path) -> None:
    """
    SQLite does not wait for a lock when it switches a database to WAL. Processes that open a new atlas at the same
    time would fail with `database is locked`. So the file is made in WAL mode under a name of its own, a draft,
    and then gets its name by a hard link, which fails if another process made the file first. WAL mode stays with
    the file. A file system without hard links cannot hold an atlas, and the error says so.
    """
    if path.exists():
        return
    draft = path.with_name(f"{path.name}.{uuid4().hex}")
    engine = create_engine(URL.create("sqlite", database=str(draft)), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            connection.execute(text("PRAGMA journal_mode=WAL"))
    except OperationalError:
        # Another process made the file first and removed this draft as a leftover while SQLite wrote it.
        if not path.exists():
            raise
        return
    try:
        path.hardlink_to(draft)
    except FileExistsError:
        # Another process made the file first.
        pass
    except FileNotFoundError:
        # Another process made the file first and removed this draft as a leftover (`remove_leftover_drafts`).
        if not path.exists():
            raise
    except OSError as error:
        match error.errno:
            case errno.EPERM | errno.EOPNOTSUPP | errno.ENOTSUP:
                raise OSError(
                    error.errno,
                    f"The atlas directory needs a file system with hard links: the database is made as {draft.name} "
                    f"and then linked to {path.name}, and the file system refused the link ({error.strerror})",
                    str(path.parent),
                ) from error
            case _:
                raise
    finally:
        draft.unlink(missing_ok=True)


def remove_leftover_drafts(path: Path) -> None:
    """
    Removes the drafts of `create_in_wal_mode` that a crash left beside the database, with their journal files. A
    draft is needed only until the database file exists: a process whose draft is removed later finds the file
    and uses it. So once the database file exists, each draft is a leftover. The caller ensures that it exists.
    """
    if not path.exists():
        raise FileNotFoundError(f"{path} must exist before its drafts are removed")
    draft = re.compile(rf"{re.escape(path.name)}\.[0-9a-f]{{32}}(-wal|-shm|-journal)?")
    for leftover in path.parent.iterdir():
        if draft.fullmatch(leftover.name) is not None:
            leftover.unlink(missing_ok=True)


def begin_immediate(connection: Connection) -> None:
    """
    SQLite takes the write lock of an immediate transaction at its start, so writers that run at the same time
    wait for each other instead of failing when a read transaction tries to become a write transaction.

    Foreign keys are off in SQLite until a connection turns them on, and that pragma does nothing inside a
    transaction. So the pragmas run before the first BEGIN of each driver connection: the driver runs outside a
    transaction until this BEGIN, and `connection.info` lives as long as the driver connection.
    """
    if "pragmas" not in connection.info:
        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.execute(text("PRAGMA synchronous=NORMAL"))
        connection.info["pragmas"] = True
    connection.execute(text("BEGIN IMMEDIATE"))


def begin_deferred(connection: Connection) -> None:
    """A deferred transaction reads one snapshot of a WAL database and takes no lock that blocks a writer."""
    connection.execute(text("BEGIN"))


def writer_engine(path: Path) -> Engine:
    """
    Every transaction of this engine is an immediate transaction. Following the SQLAlchemy documentation for
    SQLite transactions, the driver's own transaction control is off and the `begin` event emits the BEGIN.

    A full rebuild of a large atlas can hold the write lock for minutes, so a writer waits up to five minutes. The
    driver's `timeout` sets this wait when it opens the file, before any statement runs.
    """
    engine = create_engine(
        URL.create("sqlite", database=str(path)), connect_args={"isolation_level": None, "timeout": 300}
    )
    event.listen(engine, "begin", begin_immediate)
    return engine


def driver_connection_of(connection: object) -> sqlite3.Connection:
    """The connection of the SQLite driver, for what only the driver offers."""
    match connection:
        case sqlite3.Connection():
            return connection
        case _:
            raise TypeError(f"expected a connection of the sqlite3 driver, got {type(connection).__name__}")


def read_authorizer(unreadable: frozenset[str]) -> Authorizer:
    """
    SQLite asks before it compiles each part of a statement. Only a select, a function call, a recursive common
    table expression, a transaction and a read pass. So the database refuses a write, an `ATTACH`, the attach that
    a `VACUUM INTO` makes, and a pragma. A read passes unless it names a table of `unreadable` or one of SQLite's
    own tables, whose names start with `sqlite_`. The names are refused and not the others allowed, because SQLite
    names no database for a common table expression and for a table read without its columns, as in `count(*)`.
    """

    def authorize(action: int, table: str | None, column: str | None, database: str | None, view: str | None) -> int:
        match action:
            case (
                sqlite3.SQLITE_SELECT | sqlite3.SQLITE_FUNCTION | sqlite3.SQLITE_RECURSIVE | sqlite3.SQLITE_TRANSACTION
            ):
                return sqlite3.SQLITE_OK
            case sqlite3.SQLITE_READ if (
                table is not None and table not in unreadable and not table.startswith("sqlite_")
            ):
                return sqlite3.SQLITE_OK
            case _:
                return sqlite3.SQLITE_DENY

    return authorize


def read_only_url(path: Path) -> URL:
    return URL.create("sqlite", database=f"file:{quote(str(path))}", query={"mode": "ro", "uri": "true"})


def reader_engine(path: Path, unreadable: frozenset[str]) -> Engine:
    """
    Each connection is new, because a statement from an agent could otherwise change the connection for the next
    one. `mode=ro` keeps the database file read-only, and the authorizer limits what a statement may do.

    The time bound stops a statement only between two of its steps, and one call of a function such as `replace`
    on a long text is one step. So no string or blob may be longer than ten million bytes, far more than any value
    or row of the index, and a function call cannot build a value of gigabytes.

    SQLite reads a double-quoted word that names no column as a string. The reader turns that off, so a statement
    can carry text only through a bound parameter: a double-quoted word is a name, and SQL from an agent holds no
    single quote (`query_read_only`). DDL is refused anyway, so its setting stays.
    """
    engine = create_engine(read_only_url(path), poolclass=NullPool, connect_args={"isolation_level": None})

    def set_reader_limits(dbapi_connection: DBAPIConnection, connection_record: ConnectionPoolEntry) -> None:
        driver = driver_connection_of(dbapi_connection)
        driver.set_authorizer(read_authorizer(unreadable))
        driver.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 10_000_000)
        double_quoted_strings = False
        driver.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, double_quoted_strings)

    event.listen(engine, "connect", set_reader_limits)
    event.listen(engine, "begin", begin_deferred)
    return engine


@contextmanager
def time_bound(connection: Connection, bound: timedelta) -> Generator[None]:
    """
    SQLite calls the progress handler every thousand steps of a statement, and interrupts the statement once the
    bound has passed. An interrupted statement raises `TimeoutError`.
    """
    driver = driver_connection_of(connection.connection.driver_connection)
    deadline = monotonic() + bound.total_seconds()
    driver.set_progress_handler(lambda: monotonic() > deadline, 1000)
    try:
        yield
    except OperationalError as error:
        match error.orig:
            case sqlite3.OperationalError(sqlite_errorcode=sqlite3.SQLITE_INTERRUPT):
                raise TimeoutError(f"the statement ran longer than {bound}") from error
            case _:
                raise
    finally:
        driver.set_progress_handler(None, 0)


def migration_config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    return config


def stored_schema(path: Path) -> StoredSchema:
    """
    Read on a connection of its own in read-only mode, which takes no lock that blocks a writer. A process that
    opens an atlas at the newest migration therefore does not wait while another process writes.
    """
    engine = create_engine(read_only_url(path), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            stored = inspect(connection)
            names = frozenset({*stored.get_table_names(), *stored.get_view_names()})
            current = set(MigrationContext.configure(connection).get_current_heads())
    finally:
        engine.dispose()
    return StoredSchema(
        names=names, at_head=current == set(ScriptDirectory.from_config(migration_config()).get_heads())
    )


def upgrade(engine: Engine) -> None:
    """
    Brings the database to the newest schema inside one immediate transaction, so that processes that open a new
    atlas at the same time migrate it once.
    """
    config = migration_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def work_directory(root: Path) -> Path:
    """
    The local state of an atlas: derived or private to this machine, so git ignores it. The atlas directory must
    exist, so that a wrong path does not become a new atlas.
    """
    work = root / ".work"
    work.mkdir(exist_ok=True)
    ignore = work / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    return work


class AtlasDatabases:
    """
    The databases of the atlas directories that one server process serves. The first `open` of a directory
    migrates its database. Leaving the `with` block disposes every engine.
    """

    def __init__(self) -> None:
        self.lock = Lock()
        self.opened: dict[Path, AtlasDatabase] = {}

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        with self.lock:
            for database in self.opened.values():
                database.writer.dispose()
                database.reader.dispose()
            self.opened.clear()

    def open(self, atlas_dir: Path) -> AtlasDatabase:
        """
        Creates `.work/` with its ignore file and the database file when they are missing. The atlas directory
        must exist. Only a database behind the newest migration is migrated, under the write lock. An engine whose
        migration failed is disposed, and the next `open` migrates again.
        """
        key = atlas_dir.resolve()
        with self.lock:
            if key not in self.opened:
                path = work_directory(key) / "atlas.sqlite"
                create_in_wal_mode(path)
                remove_leftover_drafts(path)
                writer = writer_engine(path)
                with ExitStack() as on_failure:
                    on_failure.callback(writer.dispose)
                    stored = stored_schema(path)
                    if not stored.at_head:
                        upgrade(writer)
                        stored = stored_schema(path)
                    on_failure.pop_all()
                unreadable = stored.names - {table.name for table in index_tables()}
                self.opened[key] = AtlasDatabase(writer=writer, reader=reader_engine(path, unreadable))
            return self.opened[key]
