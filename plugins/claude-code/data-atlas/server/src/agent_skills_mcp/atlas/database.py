import sqlite3
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from agent_skills_mcp.atlas.ownership import DatabaseSigns, Owner, inspect_database
from agent_skills_mcp.atlas.settings import DatabaseSettings


class ForeignDatabase(LookupError):
    def __init__(self, path: Path, found: DatabaseSigns) -> None:
        super().__init__(path, found)
        self.path = path
        self.found = found


class NoDatabase(FileNotFoundError):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.path = path


def enable_write_ahead(connection: sqlite3.Connection, settings: DatabaseSettings) -> None:
    deadline = time.monotonic() + settings.write_ahead_timeout_seconds
    while True:
        try:
            connection.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            if time.monotonic() > deadline:
                raise
            time.sleep(settings.write_ahead_retry_seconds)
        else:
            return


def require_owner(path: Path, connection: sqlite3.Connection) -> Owner:
    signs = inspect_database(connection)
    match signs.identify_owner():
        case Owner.OTHER:
            raise ForeignDatabase(path, signs)
        case owner:
            return owner


class Database:
    def __init__(self, path: Path, connection: sqlite3.Connection) -> None:
        self.path = path
        self.connection = connection

    def close(self) -> None:
        self.connection.close()

    @contextmanager
    def open_transaction(self) -> Generator[None]:
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.connection.execute("ROLLBACK")
            raise
        self.connection.execute("COMMIT")

    @contextmanager
    def open_snapshot(self) -> Generator[None]:
        self.connection.execute("BEGIN")
        try:
            yield
        finally:
            self.connection.execute("ROLLBACK")

    @contextmanager
    def open_savepoint(self) -> Generator[None]:
        self.connection.execute("SAVEPOINT step")
        try:
            yield
        except BaseException:
            if self.connection.in_transaction:
                self.connection.execute("ROLLBACK TO step")
                self.connection.execute("RELEASE step")
            raise
        self.connection.execute("RELEASE step")


def open_database(settings: DatabaseSettings) -> Database:
    settings.database.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(
        settings.database, timeout=settings.busy_timeout_seconds, isolation_level=None, check_same_thread=False
    )
    try:
        require_owner(settings.database, connection)
        enable_write_ahead(connection, settings)
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA foreign_keys=ON")
    except BaseException:
        connection.close()
        raise
    return Database(settings.database, connection)
