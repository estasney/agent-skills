from enum import StrEnum

from agent_skills_mcp.atlas.records import Claim, Closed, EntityValue, StringValue
from agent_skills_mcp.atlas.vocabulary import Start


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
    reason: Reason | None = None


def build_claim(prop: Start, value: EntityValue | StringValue, reference: str) -> Claim:
    return Claim(property=prop.value, value=value, references=frozenset({reference}))
