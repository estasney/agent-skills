from enum import StrEnum
from pathlib import Path

from sqlalchemy import Connection, Text, column, select, table

from agent_skills_mcp.atlas.models.base import Closed


def get_application_id() -> int:
    return int.from_bytes(b"DATL")


def get_default_base() -> str:
    return "urn:data-atlas:"


class Owner(StrEnum):
    ATLAS = "atlas"
    EMPTY = "empty"
    OTHER = "other"


class DatabaseSigns(Closed):
    stamp: int
    names: frozenset[str]

    def identify_owner(self) -> Owner:
        match self.stamp:
            case stamp if stamp in (0, get_application_id()) and not self.names:
                return Owner.EMPTY
            case stamp if stamp == get_application_id():
                return Owner.ATLAS
            case _:
                return Owner.OTHER


class ForeignDatabase(LookupError):
    def __init__(self, path: Path, found: DatabaseSigns) -> None:
        super().__init__(path, found)
        self.path = path
        self.found = found


def inspect_database(connection: Connection) -> DatabaseSigns:
    return DatabaseSigns(
        stamp=connection.exec_driver_sql("PRAGMA application_id").scalar_one(),
        names=frozenset(connection.scalars(select(column("name", Text)).select_from(table("sqlite_master")))),
    )


def require_owner(path: Path, connection: Connection) -> Owner:
    signs = inspect_database(connection)
    match signs.identify_owner():
        case Owner.OTHER:
            raise ForeignDatabase(path, signs)
        case owner:
            return owner


def write_stamp(connection: Connection) -> None:
    connection.exec_driver_sql(f"PRAGMA application_id = {get_application_id()}")
