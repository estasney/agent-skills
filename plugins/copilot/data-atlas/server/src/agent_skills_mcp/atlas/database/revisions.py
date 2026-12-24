import threading
from collections.abc import Generator
from contextlib import contextmanager
from functools import cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine

from agent_skills_mcp.atlas.errors.database import BrokenKey
from agent_skills_mcp.atlas.orm import Base

migration_lock = threading.Lock()


def build_migration_config() -> Config:
    config = Config()
    config.set_main_option("script_location", "agent_skills_mcp.atlas.database:migrations")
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


def check_foreign_keys(connection: Connection, path: Path) -> None:
    for table, row, *_ in connection.exec_driver_sql("PRAGMA foreign_key_check"):
        raise BrokenKey(path, table, row)


@contextmanager
def open_migration(engine: Engine) -> Generator[Connection]:
    with engine.connect().execution_options(begin="BEGIN IMMEDIATE") as connection:
        connection.connection.cursor().execute("PRAGMA foreign_keys=OFF")
        with connection.begin():
            yield connection
