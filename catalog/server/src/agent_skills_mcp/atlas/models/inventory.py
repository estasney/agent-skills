from enum import Enum, StrEnum

from pydantic import Field

from agent_skills_mcp.atlas.models.base import Closed


class Kind(StrEnum):
    FILE = "file"
    DIRECTORY = "directory"


class State(Enum):
    LISTED = "listed"
    UNLISTED = "unlisted"
    CHANGED = "changed"
    UNREADABLE = "unreadable"
    MISSING = "missing"


class Reason(StrEnum):
    SOURCE = "source"
    DOC = "doc"
    CONFIG = "config"
    DATA = "data"
    GENERATED = "generated"
    VENDORED = "vendored"
    TEST_DATA = "test-data"
    UNKNOWN = "unknown"


class Row(Closed):
    entry: str


class Survey(Closed):
    result: list[Row]
    unopened: list[str]


class Tag(Closed):
    entry: str = Field(description="an entry that list_inventory listed")
    reason: Reason = Field(description="what the entry is")


class Checked(Closed):
    done: bool
    missing: list[str]
    extra: list[str]
    repeated: list[str]
    unopened: list[str]
