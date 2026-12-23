import threading
import time
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from functools import cache

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, Connection, Delete, Engine, Insert, NullPool, Update, create_engine, event
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import ConnectionPoolEntry

from agent_skills_mcp.atlas.settings import DatabaseSettings

migration_lock = threading.Lock()


class BrokenKey(RuntimeError):
    def __init__(self, table: str, row: int | None) -> None:
        super().__init__(f"Row {row} of the table {table} points at a row that is not there")
        self.table = table
        self.row = row


def set_pragmas(dbapi_connection: DBAPIConnection, record: ConnectionPoolEntry) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA synchronous=FULL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def begin_transaction(connection: Connection) -> None:
    match connection.get_execution_options()["begin"]:
        case str(statement):
            connection.exec_driver_sql(statement)
        case _:
            pass


@cache
def build_engine(database: str, busy_timeout_seconds: float) -> Engine:
    engine = create_engine(
        URL.create("sqlite", database=database),
        poolclass=NullPool,
        connect_args={"timeout": busy_timeout_seconds, "isolation_level": None, "check_same_thread": False},
        execution_options={"begin": "BEGIN IMMEDIATE"},
    )
    event.listen(engine, "connect", set_pragmas)
    event.listen(engine, "begin", begin_transaction)
    return engine


def get_atlas_engine(settings: DatabaseSettings) -> Engine:
    return build_engine(str(settings.database), settings.busy_timeout_seconds)


def execute_each(
    connection: Connection, statement: Insert | Update | Delete, rows: Sequence[Mapping[str, object]]
) -> None:
    if rows:
        connection.execute(statement, rows)


def enable_write_ahead(engine: Engine, settings: DatabaseSettings) -> None:
    deadline = time.monotonic() + settings.write_ahead_timeout_seconds
    with engine.connect().execution_options(begin=None) as connection:
        while True:
            try:
                connection.exec_driver_sql("PRAGMA journal_mode=WAL")
            except OperationalError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(settings.write_ahead_retry_seconds)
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
