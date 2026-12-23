import sqlite3
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from agent_skills_mcp.atlas.ownership import DatabaseSigns, Owner, get_application_id, inspect_database
from agent_skills_mcp.atlas.rows import fetch_rows, require_text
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


class Database:
    def __init__(self, settings: DatabaseSettings) -> None:
        self.path = settings.database
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(
            self.path, timeout=settings.busy_timeout_seconds, isolation_level=None, check_same_thread=False
        )
        try:
            self.check_owner()
        except ForeignDatabase:
            self.close()
            raise
        enable_write_ahead(self.connection, settings)
        self.connection.execute("PRAGMA synchronous=FULL")
        self.connection.execute("PRAGMA foreign_keys=ON")

    def check_owner(self) -> Owner:
        seen = inspect_database(self.connection)
        if seen.identify_owner() == Owner.OTHER:
            raise ForeignDatabase(self.path, seen)
        return seen.identify_owner()

    def close(self) -> None:
        self.connection.close()

    def read_setting(self, name: str) -> str | None:
        found = fetch_rows(self.connection, "SELECT value FROM setting WHERE name = ?", name)
        return require_text(found[0][0]) if found else None

    def read_base(self) -> str:
        return require_text(fetch_rows(self.connection, "SELECT value FROM setting WHERE name = 'base'")[0][0])

    def write_stamp(self) -> None:
        self.connection.execute(f"PRAGMA application_id = {get_application_id()}")

    def save_setting(self, name: str, value: str) -> None:
        self.connection.execute("INSERT OR REPLACE INTO setting VALUES (?, ?)", (name, value))

    def get_schema(self) -> str:
        return """
    CREATE TABLE IF NOT EXISTS setting (name TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT;
    """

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
