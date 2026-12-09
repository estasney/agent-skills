import errno
import re
import sqlite3
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, astuple, dataclass
from datetime import timedelta
from pathlib import Path
from time import monotonic
from urllib.parse import quote
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, Connection, Engine, create_engine, delete, event, insert, inspect, select, text
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import ConnectionPoolEntry, NullPool

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.index import index_tables

type Authorizer = Callable[[int, str | None, str | None, str | None, str | None], int]


@dataclass(frozen=True)
class StoredSchema:
    names: frozenset[str]
    """Tables and views in the database."""
    at_head: bool
    """At the newest migration."""


def create_in_wal_mode(path: Path) -> None:
    """WAL via draft and hard link."""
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
                    f"The data directory needs a file system with hard links: the database is made as {draft.name} "
                    f"and then linked to {path.name}, and the file system refused the link ({error.strerror})",
                    str(path.parent),
                ) from error
            case _:
                raise
    finally:
        draft.unlink(missing_ok=True)


def remove_leftover_drafts(path: Path) -> None:
    """Remove leftover drafts."""
    if not path.exists():
        raise FileNotFoundError(f"{path} must exist before its drafts are removed")
    draft = re.compile(rf"{re.escape(path.name)}\.[0-9a-f]{{32}}(-wal|-shm|-journal)?")
    for leftover in path.parent.iterdir():
        if draft.fullmatch(leftover.name) is not None:
            leftover.unlink(missing_ok=True)


def begin_immediate(connection: Connection) -> None:
    """Pragmas, then BEGIN IMMEDIATE."""
    if "pragmas" not in connection.info:
        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.execute(text("PRAGMA synchronous=NORMAL"))
        connection.info["pragmas"] = True
    connection.execute(text("BEGIN IMMEDIATE"))


def begin_deferred(connection: Connection) -> None:
    connection.execute(text("BEGIN"))


def writer_engine(path: Path) -> Engine:
    """
    Immediate transactions. Writers wait five minutes for the lock.
    https://docs.sqlalchemy.org/en/20/dialects/sqlite.html#enabling-non-legacy-sqlite-transactional-modes-with-the-sqlite3-or-aiosqlite-driver
    """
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
    """Raise TimeoutError past bound."""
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
    """Read-only. No writer wait."""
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


def describe_schema_in_store(path: Path, writer: Engine) -> None:
    """
    Write the description of `orm.py` into a store at the head when its stored words differ. Compares through a
    read-only connection, so a store with equal words is not written and no writer is waited for.
    """
    lines = orm.describe_schema()
    engine = create_engine(read_only_url(path), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            stored = sorted(tuple(row) for row in connection.execute(select(orm.SchemaDescription)))
    finally:
        engine.dispose()
    if stored == sorted(astuple(line) for line in lines):
        return
    with writer.begin() as connection:
        connection.execute(delete(orm.SchemaDescription))
        connection.execute(insert(orm.SchemaDescription), [asdict(line) for line in lines])


def upgrade(engine: Engine) -> None:
    """Migrate once."""
    config = migration_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


@contextmanager
def open_engines(path: Path) -> Generator[tuple[Engine, Engine]]:
    """Writer and reader. Create if missing. Migrate if behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    create_in_wal_mode(path)
    remove_leftover_drafts(path)
    with ExitStack() as stack:
        writer = writer_engine(path)
        stack.callback(writer.dispose)
        stored = stored_schema(path)
        if not stored.at_head:
            upgrade(writer)
            stored = stored_schema(path)
        describe_schema_in_store(path, writer)
        reader = build_reader_engine(path, stored.names - {table.name for table in index_tables()})
        stack.callback(reader.dispose)
        yield writer, reader
