"""The `.work/atlas.sqlite` database. Safe for concurrent processes."""

# For driver-only settings that SQLAlchemy does not cover.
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
    """Tables and views in the database."""
    at_head: bool
    """At the newest migration."""


@dataclass(frozen=True)
class AtlasDatabase:
    """`writer`: immediate transactions. `reader`: snapshot reads limited to the index tables and view."""

    writer: Engine
    reader: Engine


def create_in_wal_mode(path: Path) -> None:
    """
    Create in WAL mode under a draft name, then hard-link into place. SQLite does not wait for the WAL switch lock.
    """
    if path.exists():
        return
    draft = path.with_name(f"{path.name}.{uuid4().hex}")
    engine = create_engine(URL.create("sqlite", database=str(draft)), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            connection.execute(text("PRAGMA journal_mode=WAL"))
    except OperationalError:
        # Another process won and removed this draft.
        if not path.exists():
            raise
        return
    try:
        path.hardlink_to(draft)
    except FileExistsError:
        # Another process won.
        pass
    except FileNotFoundError:
        # Another process won and removed this draft.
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
    """Remove leftover drafts and journals. The database file must exist."""
    if not path.exists():
        raise FileNotFoundError(f"{path} must exist before its drafts are removed")
    draft = re.compile(rf"{re.escape(path.name)}\.[0-9a-f]{{32}}(-wal|-shm|-journal)?")
    for leftover in path.parent.iterdir():
        if draft.fullmatch(leftover.name) is not None:
            leftover.unlink(missing_ok=True)


def begin_immediate(connection: Connection) -> None:
    """Immediate BEGIN, after the connection pragmas run once."""
    if "pragmas" not in connection.info:
        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.execute(text("PRAGMA synchronous=NORMAL"))
        connection.info["pragmas"] = True
    connection.execute(text("BEGIN IMMEDIATE"))


def begin_deferred(connection: Connection) -> None:
    """Snapshot read, no writer lock."""
    connection.execute(text("BEGIN"))


def writer_engine(path: Path) -> Engine:
    """Immediate transactions. Writers wait up to five minutes."""
    engine = create_engine(
        URL.create("sqlite", database=str(path)), connect_args={"isolation_level": None, "timeout": 300}
    )
    event.listen(engine, "begin", begin_immediate)
    return engine


def driver_connection_of(connection: object) -> sqlite3.Connection:
    """The sqlite3 connection under SQLAlchemy."""
    match connection:
        case sqlite3.Connection():
            return connection
        case _:
            raise TypeError(f"expected a connection of the sqlite3 driver, got {type(connection).__name__}")


def build_read_authorizer(unreadable: frozenset[str]) -> Authorizer:
    """Deny-list tables. SQLite names no database for CTE or count(*)."""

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


def build_reader_engine(path: Path, unreadable: frozenset[str]) -> Engine:
    """Read-only, one connection per use, length-limited, text only through bound parameters."""
    max_value_bytes = 10_000_000
    engine = create_engine(read_only_url(path), poolclass=NullPool, connect_args={"isolation_level": None})

    def set_reader_limits(dbapi_connection: DBAPIConnection, connection_record: ConnectionPoolEntry) -> None:
        driver = driver_connection_of(dbapi_connection)
        driver.set_authorizer(build_read_authorizer(unreadable))
        driver.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, max_value_bytes)
        driver.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)  # noqa: FBT003 - the parameter is positional-only

    event.listen(engine, "connect", set_reader_limits)
    event.listen(engine, "begin", begin_deferred)
    return engine


@contextmanager
def time_bound(connection: Connection, bound: timedelta) -> Generator[None]:
    """Interrupt a statement after the bound. Raises `TimeoutError`."""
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
    """Read-only, lock-free schema read."""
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
    """Migrate in one immediate transaction."""
    config = migration_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def work_directory(root: Path) -> Path:
    """`.work/` of an existing atlas directory, ignored by git."""
    work = root / ".work"
    work.mkdir(exist_ok=True)
    ignore = work / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    return work


class AtlasDatabases:
    """Databases of one server process. The first `open` migrates."""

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
        """Create `.work/` and the database if missing, then migrate if behind."""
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
                self.opened[key] = AtlasDatabase(writer=writer, reader=build_reader_engine(path, unreadable))
            return self.opened[key]
