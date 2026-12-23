from enum import StrEnum
from pathlib import Path

from sqlalchemy import Connection, Text, column, func, select, table

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.records import Closed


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


class ForeignDatabase(LookupError):
    def __init__(self, path: Path, found: DatabaseSigns) -> None:
        super().__init__(path, found)
        self.path = path
        self.found = found


def has_atlas_base(connection: Connection) -> bool:
    prefix = get_default_base()
    found = connection.scalar(
        select(orm.Setting.name).where(
            orm.Setting.name == "base", func.substr(orm.Setting.value, 1, len(prefix)) == prefix
        )
    )
    return found is not None


def inspect_database(connection: Connection) -> DatabaseSigns:
    names = frozenset(connection.scalars(select(column("name", Text)).select_from(table("sqlite_master"))))
    return DatabaseSigns(
        stamp=connection.exec_driver_sql("PRAGMA application_id").scalar_one(),
        names=names,
        atlas_base="setting" in names and has_atlas_base(connection),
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
