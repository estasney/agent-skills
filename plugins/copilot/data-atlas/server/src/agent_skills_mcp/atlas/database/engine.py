import sqlite3
import time
from collections.abc import Mapping, Sequence
from functools import cache, partial
from pathlib import Path
from typing import Literal
from urllib.parse import SplitResult, urlsplit

from sqlalchemy import URL, Connection, Delete, Engine, Insert, NullPool, Row, Update, create_engine, event
from sqlalchemy.engine.interfaces import DBAPIConnection, ExceptionContext
from sqlalchemy.exc import DBAPIError, StatementError
from sqlalchemy.pool import ConnectionPoolEntry
from sqlalchemy.sql.dml import ReturningInsert

from agent_skills_mcp.atlas.errors.database import DatabaseFailure


def set_pragmas(dbapi_connection: DBAPIConnection, record: ConnectionPoolEntry) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA synchronous=FULL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def unwrap_failure(database: Path, context: ExceptionContext) -> None:
    match context.sqlalchemy_exception:
        case DBAPIError(orig=BaseException() as reason):
            raise DatabaseFailure(database, reason)
        case StatementError(orig=Exception() as reason):
            raise reason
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
    event.listen(engine, "handle_error", partial(unwrap_failure, path))
    return engine


def execute_each(
    connection: Connection, statement: Insert | Update | Delete, rows: Sequence[Mapping[str, object]]
) -> None:
    if rows:
        connection.execute(statement, rows)


def return_each[*Found](
    connection: Connection, statement: ReturningInsert[*Found], rows: Sequence[Mapping[str, object]]
) -> Sequence[Row[*Found]]:
    return connection.execute(statement, rows).all() if rows else []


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
