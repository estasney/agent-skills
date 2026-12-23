import sqlite3
from enum import StrEnum

from agent_skills_mcp.atlas.records import Closed
from agent_skills_mcp.atlas.rows import fetch_rows, require_number, require_text


def get_application_id() -> int:
    return int.from_bytes(b"DATL")


def get_default_base() -> str:
    return "urn:data-atlas:"


class Owner(StrEnum):
    ATLAS = "atlas"
    UNSTAMPED = "unstamped"
    EMPTY = "empty"
    OTHER = "other"


class DatabaseSigns(Closed):
    stamp: int
    names: frozenset[str]
    atlas_base: bool

    def identify_owner(self) -> Owner:
        match self.stamp:
            case stamp if stamp == get_application_id() and "setting" in self.names:
                return Owner.ATLAS
            case stamp if stamp in (0, get_application_id()) and not self.names:
                return Owner.EMPTY
            case 0 if self.atlas_base:
                return Owner.UNSTAMPED
            case _:
                return Owner.OTHER


def inspect_database(connection: sqlite3.Connection) -> DatabaseSigns:
    began = not connection.in_transaction
    if began:
        connection.execute("BEGIN")
    try:
        names = frozenset(require_text(name) for (name,) in fetch_rows(connection, "SELECT name FROM sqlite_master"))
        return DatabaseSigns(
            stamp=require_number(fetch_rows(connection, "PRAGMA application_id")[0][0]),
            names=names,
            atlas_base="setting" in names
            and bool(
                fetch_rows(
                    connection,
                    "SELECT 1 FROM setting WHERE name = 'base' AND substr(value, 1, length(?)) = ?",
                    get_default_base(),
                    get_default_base(),
                )
            ),
        )
    finally:
        if began:
            connection.execute("COMMIT")


def write_stamp(connection: sqlite3.Connection) -> None:
    connection.execute(f"PRAGMA application_id = {get_application_id()}")
