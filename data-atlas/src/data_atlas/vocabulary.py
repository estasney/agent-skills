from enum import StrEnum
from typing import Literal


class Start(StrEnum):
    INSTANCE_OF = "P1"
    SUBCLASS_OF = "P2"
    PART_OF = "P3"
    PATH = "P4"
    CONTENT_HASH = "P5"
    LOCATION = "P6"
    INVENTORY_REASON = "P7"
    FILE = "Q1"
    DIRECTORY = "Q2"


def list_start_terms() -> list[tuple[Start, str]]:
    return [
        (Start.INSTANCE_OF, "instance of"),
        (Start.SUBCLASS_OF, "subclass of"),
        (Start.PART_OF, "part of"),
        (Start.PATH, "path"),
        (Start.CONTENT_HASH, "content hash"),
        (Start.LOCATION, "location"),
        (Start.INVENTORY_REASON, "inventory reason"),
        (Start.FILE, "file"),
        (Start.DIRECTORY, "directory"),
    ]


def get_prefix(start: Start) -> Literal["P", "Q"]:
    match start.value[0]:
        case "P":
            return "P"
        case _:
            return "Q"


def is_built_in(entity: str) -> bool:
    return entity in {start.value for start in Start}


def is_in_scope(entity: str) -> bool:
    return entity.startswith("Q") and not is_built_in(entity)
