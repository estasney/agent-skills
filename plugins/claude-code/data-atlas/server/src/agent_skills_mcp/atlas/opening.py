import uuid
from pathlib import Path
from stat import S_ISDIR, S_ISREG

from sqlalchemy import Connection, Engine, insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import (
    build_engine,
    check_foreign_keys,
    create_tables,
    enable_write_ahead,
    migration_lock,
    open_migration,
    read_revision,
    read_scripts,
    upgrade_tables,
)
from agent_skills_mcp.atlas.ownership import Owner, get_default_base, require_owner, write_stamp


class NoDatabase(FileNotFoundError):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.path = path


class NoFolder(FileNotFoundError):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.path = path


class UnknownRevision(LookupError):
    def __init__(self, path: Path, revision: str | None) -> None:
        super().__init__(path, revision)
        self.path = path
        self.revision = revision


def read_mode(path: Path) -> int | None:
    try:
        return path.stat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None


def require_database(path: Path) -> None:
    mode = read_mode(path)
    if mode is None or not S_ISREG(mode):
        raise NoDatabase(path)


def require_folder(path: Path) -> None:
    mode = read_mode(path)
    if mode is None or not S_ISDIR(mode):
        raise NoFolder(path)


def require_contents(connection: Connection, path: Path) -> None:
    if require_owner(path, connection) is Owner.EMPTY:
        raise NoDatabase(path)


def require_known_revision(connection: Connection, path: Path) -> str:
    revision = read_revision(connection)
    if revision is None or revision not in {each.revision for each in read_scripts().walk_revisions()}:
        raise UnknownRevision(path, revision)
    return revision


def is_current(connection: Connection, path: Path) -> bool:
    return require_known_revision(connection, path) == read_scripts().get_current_head()


def update_database(engine: Engine, path: Path) -> None:
    with engine.execution_options(begin="BEGIN").begin() as connection:
        require_contents(connection, path)
        if is_current(connection, path):
            return
    with migration_lock, open_migration(engine) as connection:
        require_contents(connection, path)
        if not is_current(connection, path):
            upgrade_tables(connection)
            check_foreign_keys(connection)


def create_database(path: Path, timeout_seconds: float, retry_seconds: float) -> bool:
    require_folder(path.parent)
    engine = build_engine(path, "rwc", timeout_seconds)
    with engine.execution_options(begin="BEGIN").begin() as connection:
        if require_owner(path, connection) is not Owner.EMPTY:
            return False
    with migration_lock:
        enable_write_ahead(engine, timeout_seconds, retry_seconds)
        with engine.begin() as connection:
            if require_owner(path, connection) is not Owner.EMPTY:
                return False
            write_stamp(connection)
            create_tables(connection)
            connection.execute(insert(orm.Setting).values(name="base", value=f"{get_default_base()}{uuid.uuid4()}:"))
    return True
