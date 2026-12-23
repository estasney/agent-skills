from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from sqlalchemy import Connection, Engine

from agent_skills_mcp.atlas.db import (
    check_foreign_keys,
    enable_write_ahead,
    migration_lock,
    open_migration,
    read_revision,
    read_scripts,
    upgrade_tables,
)
from agent_skills_mcp.atlas.ownership import require_owner, write_stamp
from agent_skills_mcp.atlas.setting_store import read_setting
from agent_skills_mcp.atlas.settings import DatabaseSettings
from agent_skills_mcp.atlas.upgrading import get_projection_version, write_contents


class NoDatabase(FileNotFoundError):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.path = path


class UnknownRevision(LookupError):
    def __init__(self, path: Path, revision: str) -> None:
        super().__init__(path, revision)
        self.path = path
        self.revision = revision


def require_database(path: Path) -> None:
    if not path.is_file():
        raise NoDatabase(path)


def read_known_revision(connection: Connection, path: Path) -> str | None:
    require_owner(path, connection)
    revision = read_revision(connection)
    if revision is not None and revision not in {each.revision for each in read_scripts().walk_revisions()}:
        raise UnknownRevision(path, revision)
    return revision


def is_prepared(engine: Engine, path: Path) -> bool:
    if not path.is_file():
        return False
    with engine.execution_options(begin="BEGIN").begin() as connection:
        return (
            read_known_revision(connection, path) == read_scripts().get_current_head()
            and read_setting(connection, "projection") == get_projection_version()
        )


def fill_database(connection: Connection, path: Path, base: str | None, now: datetime) -> None:
    read_known_revision(connection, path)
    write_stamp(connection)
    upgrade_tables(connection)
    write_contents(connection, base, now)
    check_foreign_keys(connection)


def prepare_database(
    engine: Engine, settings: DatabaseSettings, read_time: Callable[[], datetime], base: str | None = None
) -> None:
    if is_prepared(engine, settings.database):
        return
    with migration_lock:
        settings.database.parent.mkdir(parents=True, exist_ok=True)
        enable_write_ahead(engine, settings)
        with open_migration(engine) as connection:
            fill_database(connection, settings.database, base, read_time())


@contextmanager
def open_prepared(
    engine: Engine, settings: DatabaseSettings, read_time: Callable[[], datetime]
) -> Generator[Connection]:
    prepare_database(engine, settings, read_time)
    with engine.begin() as connection:
        yield connection


@contextmanager
def open_existing(
    engine: Engine, settings: DatabaseSettings, read_time: Callable[[], datetime]
) -> Generator[Connection]:
    require_database(settings.database)
    with open_prepared(engine, settings, read_time) as connection:
        yield connection
