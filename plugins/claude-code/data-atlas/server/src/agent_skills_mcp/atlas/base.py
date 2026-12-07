import re
from typing import Annotated, NewType

from pydantic import AfterValidator, ConfigDict, Field, JsonValue, StringConstraints

from agent_skills_mcp.models.base import Model

# Also used in tool schema patterns, so it must be valid JSON Schema.
BARE_NAME_PATTERN = "[a-z0-9]+(-[a-z0-9]+)*"

BareName = NewType("BareName", str)
ClaimId = NewType("ClaimId", str)


def parse_bare_name(value: str) -> BareName:
    if re.fullmatch(BARE_NAME_PATTERN, value) is None:
        raise ValueError("must be a bare name of lowercase words joined by '-', without a prefix such as 'system:'")
    return BareName(value)


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Names = Annotated[tuple[Text, ...], Field(min_length=1)]
ParsedBareName = Annotated[BareName, AfterValidator(parse_bare_name)]
ParsedClaimId = Annotated[ClaimId, StringConstraints(pattern=r"^c-[0-9a-f]{16}$")]


def terse_schema(schema: dict[str, JsonValue]) -> None:
    """Drop what the schema already says: `default: null` beside `required`, `type` and `title` beside `const`."""
    match schema.get("properties"):
        case dict() as properties:
            props = [prop for prop in properties.values() if isinstance(prop, dict)]
            for prop in props:
                if "default" in prop and prop["default"] is None:
                    del prop["default"]
                if "const" in prop:
                    _ = prop.pop("type", None), prop.pop("title", None)
        case _:
            pass


class AtlasRecord(Model):
    model_config = ConfigDict(extra="forbid", frozen=True, json_schema_extra=terse_schema)
