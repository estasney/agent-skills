import re
from typing import Annotated, NewType

from pydantic import AfterValidator, ConfigDict, Field, StringConstraints

from agent_skills_mcp.models.base import Model

# Also part of the key patterns that a tool's schema shows, so it must be valid in JSON Schema too.
BARE_NAME_PATTERN = "[a-z0-9]+(-[a-z0-9]+)*"

BareName = NewType("BareName", str)
ClaimId = NewType("ClaimId", str)
WriterName = NewType("WriterName", str)


def parse_bare_name(value: str) -> BareName:
    if re.fullmatch(BARE_NAME_PATTERN, value) is None:
        raise ValueError("must be a bare name of lowercase words joined by '-', without a prefix such as 'system:'")
    return BareName(value)


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Names = Annotated[tuple[Text, ...], Field(min_length=1)]
ParsedBareName = Annotated[BareName, AfterValidator(parse_bare_name)]
ParsedClaimId = Annotated[ClaimId, StringConstraints(pattern=r"^c-[0-9a-f]{16}$")]


class AtlasRecord(Model):
    model_config = ConfigDict(extra="forbid", frozen=True)
