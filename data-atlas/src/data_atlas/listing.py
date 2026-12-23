import json
import sqlite3
from pathlib import Path

from pydantic import TypeAdapter

from data_atlas import git
from data_atlas.rows import rows, text


class NoLocation(FileNotFoundError):
    def __init__(self, location: Path) -> None:
        super().__init__(location)
        self.location = location


class DatabaseLocation(ValueError):
    def __init__(self, location: Path) -> None:
        super().__init__(location)
        self.location = location


def resolved(location: Path) -> Path:
    return location.expanduser().resolve()


def database_files(database: Path) -> frozenset[Path]:
    return frozenset(
        {database, *(database.with_name(database.name + suffix) for suffix in ("-wal", "-shm", "-journal"))}
    )


def entries(root: Path, database: Path) -> list[str]:
    own = database_files(database)
    match root.is_dir():
        case True:
            return [entry for entry in git.listing(root) if root / entry not in own]
        case False if root in own:
            raise DatabaseLocation(root)
        case False if root.is_file():
            return ["."]
        case _:
            raise NoLocation(root)


class ListingStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def prepare(self) -> None:
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS latest_listing (location TEXT PRIMARY KEY, entries TEXT NOT NULL) STRICT"
        )

    def record_listing(self, root: Path, listed: list[str]) -> None:
        self.prepare()
        self.connection.execute(
            "INSERT OR REPLACE INTO latest_listing VALUES (?, ?)",
            (root.as_uri(), json.dumps(listed, ensure_ascii=False)),
        )

    def latest_listing(self, root: Path) -> set[str] | None:
        self.prepare()
        match rows(self.connection, "SELECT entries FROM latest_listing WHERE location = ?", root.as_uri()):
            case [(found,)]:
                return set(TypeAdapter(list[str]).validate_json(text(found)))
            case _:
                return None
