import json
import sqlite3
from pathlib import Path

from pydantic import TypeAdapter

from agent_skills_mcp.atlas import git
from agent_skills_mcp.atlas.rows import fetch_rows, require_text
from agent_skills_mcp.models.base import expand_home


class NoLocation(FileNotFoundError):
    def __init__(self, location: Path) -> None:
        super().__init__(location)
        self.location = location


class DatabaseLocation(ValueError):
    def __init__(self, location: Path) -> None:
        super().__init__(location)
        self.location = location


def resolve_location(location: Path) -> Path:
    return expand_home(location).resolve()


def list_database_files(database: Path) -> frozenset[Path]:
    return frozenset(
        {database, *(database.with_name(database.name + suffix) for suffix in ("-wal", "-shm", "-journal"))}
    )


def list_entries(root: Path, database: Path) -> list[str]:
    own = list_database_files(database)
    match root.is_dir():
        case True:
            return [entry for entry in git.list_files(root) if root / entry not in own]
        case False if root in own:
            raise DatabaseLocation(root)
        case False if root.is_file():
            return ["."]
        case _:
            raise NoLocation(root)


class ListingStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def prepare_tables(self) -> None:
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS latest_listing (location TEXT PRIMARY KEY, entries TEXT NOT NULL) STRICT"
        )

    def record_listing(self, root: Path, listed: list[str]) -> None:
        self.prepare_tables()
        self.connection.execute(
            "INSERT OR REPLACE INTO latest_listing VALUES (?, ?)",
            (root.as_uri(), json.dumps(listed, ensure_ascii=False)),
        )

    def read_latest_listing(self, root: Path) -> set[str] | None:
        self.prepare_tables()
        match fetch_rows(self.connection, "SELECT entries FROM latest_listing WHERE location = ?", root.as_uri()):
            case [(found,)]:
                return set(TypeAdapter(list[str]).validate_json(require_text(found)))
            case _:
                return None
