import sqlite3
from enum import StrEnum

from data_atlas.records import Closed
from data_atlas.rows import number, rows, text


def application_id() -> int:
    return int.from_bytes(b"DATL")


def default_base() -> str:
    return "urn:data-atlas:"


class Owner(StrEnum):
    ATLAS = "atlas"
    UNSTAMPED = "unstamped"
    EMPTY = "empty"
    OTHER = "other"


class Found(Closed):
    stamp: int
    names: frozenset[str]
    atlas_base: bool

    @property
    def owner(self) -> Owner:
        match self.stamp:
            case stamp if stamp == application_id() and "setting" in self.names:
                return Owner.ATLAS
            case stamp if stamp in (0, application_id()) and not self.names:
                return Owner.EMPTY
            case 0 if self.atlas_base:
                return Owner.UNSTAMPED
            case _:
                return Owner.OTHER


def found(connection: sqlite3.Connection) -> Found:
    began = not connection.in_transaction
    if began:
        connection.execute("BEGIN")
    try:
        names = frozenset(text(name) for (name,) in rows(connection, "SELECT name FROM sqlite_master"))
        return Found(
            stamp=number(rows(connection, "PRAGMA application_id")[0][0]),
            names=names,
            atlas_base="setting" in names
            and bool(
                rows(
                    connection,
                    "SELECT 1 FROM setting WHERE name = 'base' AND substr(value, 1, length(?)) = ?",
                    default_base(),
                    default_base(),
                )
            ),
        )
    finally:
        if began:
            connection.execute("COMMIT")
