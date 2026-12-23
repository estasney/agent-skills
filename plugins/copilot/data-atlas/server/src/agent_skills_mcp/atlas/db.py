import sqlite3
import threading
import time
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from functools import cache, partial
from pathlib import Path
from typing import Literal
from urllib.parse import SplitResult, urlsplit

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, Connection, Delete, Engine, Insert, NullPool, Update, create_engine, event, func, select
from sqlalchemy.engine.interfaces import DBAPIConnection, ExceptionContext
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.pool import ConnectionPoolEntry

from agent_skills_mcp.atlas.orm import Base

migration_lock = threading.Lock()


class BrokenKey(RuntimeError):
    def __init__(self, table: str, row: int | None) -> None:
        super().__init__(f"Row {row} of the table {table} points at a row that is not there")
        self.table = table
        self.row = row


class MissingRow(RuntimeError):
    def __init__(self, table: str, entity: str) -> None:
        super().__init__(f"The table {table} has no row for {entity}")
        self.table = table
        self.entity = entity


class DatabaseFailure(Exception):
    def __init__(self, database: str, reason: BaseException) -> None:
        super().__init__(f"{database} cannot be used. {reason}")
        self.reason = reason


def set_pragmas(dbapi_connection: DBAPIConnection, record: ConnectionPoolEntry) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA synchronous=FULL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def name_database(database: str, context: ExceptionContext) -> None:
    match context.sqlalchemy_exception:
        case DBAPIError(orig=BaseException() as reason):
            raise DatabaseFailure(database, reason)
        case _:
            pass


def begin_transaction(connection: Connection) -> None:
    match connection.get_execution_options()["begin"]:
        case str(statement):
            connection.exec_driver_sql(statement)
        case _:
            pass


def adapt_uri(uri: str) -> str:
    match urlsplit(uri):
        case SplitResult(netloc=""):
            return uri
        case shared:
            return f"file:////{shared.netloc}{shared.path}"


@cache
def build_engine(path: Path, mode: Literal["rw", "rwc"], busy_timeout_seconds: float) -> Engine:
    engine = create_engine(
        URL.create("sqlite", database=adapt_uri(path.as_uri()), query={"mode": mode, "uri": "true"}),
        poolclass=NullPool,
        connect_args={"timeout": busy_timeout_seconds, "isolation_level": None, "check_same_thread": False},
        execution_options={"begin": "BEGIN IMMEDIATE"},
    )
    event.listen(engine, "connect", set_pragmas)
    event.listen(engine, "begin", begin_transaction)
    event.listen(engine, "handle_error", partial(name_database, str(path)))
    return engine


def require_value[T](value: T | None, table: str, entity: str) -> T:
    if value is None:
        raise MissingRow(table, entity)
    return value


def execute_each(
    connection: Connection, statement: Insert | Update | Delete, rows: Sequence[Mapping[str, object]]
) -> None:
    if rows:
        connection.execute(statement, rows)


def read_next_number(connection: Connection, column: InstrumentedAttribute[int]) -> int:
    return connection.execute(select(func.coalesce(func.max(column), 0) + 1)).scalar_one()


def enable_write_ahead(engine: Engine, timeout_seconds: float, retry_seconds: float) -> None:
    deadline = time.monotonic() + timeout_seconds
    with engine.connect().execution_options(begin=None) as connection:
        while True:
            try:
                connection.exec_driver_sql("PRAGMA journal_mode=WAL")
            except DatabaseFailure as error:
                match error.reason:
                    case sqlite3.OperationalError() if time.monotonic() <= deadline:
                        time.sleep(retry_seconds)
                    case _:
                        raise
            else:
                return


def build_migration_config() -> Config:
    config = Config()
    config.set_main_option("script_location", "agent_skills_mcp.atlas:migrations")
    return config


@cache
def read_scripts() -> ScriptDirectory:
    return ScriptDirectory.from_config(build_migration_config())


def upgrade_tables(connection: Connection) -> None:
    config = build_migration_config()
    config.attributes["connection"] = connection
    command.upgrade(config, "head")


def create_tables(connection: Connection) -> None:
    Base.metadata.create_all(connection)
    config = build_migration_config()
    config.attributes["connection"] = connection
    command.stamp(config, "head")


def read_revision(connection: Connection) -> str | None:
    return MigrationContext.configure(connection).get_current_revision()


def check_foreign_keys(connection: Connection) -> None:
    for table, row, *_ in connection.exec_driver_sql("PRAGMA foreign_key_check"):
        raise BrokenKey(table, row)


@contextmanager
def open_migration(engine: Engine) -> Generator[Connection]:
    with engine.connect().execution_options(begin="BEGIN IMMEDIATE") as connection:
        connection.connection.cursor().execute("PRAGMA foreign_keys=OFF")
        with connection.begin():
            yield connection
