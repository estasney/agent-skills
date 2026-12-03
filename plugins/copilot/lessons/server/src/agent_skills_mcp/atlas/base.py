import re
from typing import Annotated, NewType

from pydantic import AfterValidator, ConfigDict, Field, StringConstraints

from agent_skills_mcp.models.base import Model

Slug = NewType("Slug", str)
ClaimId = NewType("ClaimId", str)
WriterName = NewType("WriterName", str)


class AtlasRecord(Model):
    model_config = ConfigDict(extra="forbid", frozen=True)


def parse_slug(value: str) -> Slug:
    if re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", value) is None:
        raise ValueError("must be a bare name of lowercase words joined by '-', without a prefix such as 'system:'")
    return Slug(value)


def parse_claim_id(value: str) -> ClaimId:
    if re.fullmatch(r"c-[0-9a-f]{16}", value) is None:
        raise ValueError("must be 'c-' and 16 hexadecimal digits")
    return ClaimId(value)


def parse_writer_name(value: str) -> WriterName:
    return WriterName(parse_slug(value))


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Names = Annotated[tuple[Text, ...], Field(min_length=1)]
ParsedSlug = Annotated[Slug, AfterValidator(parse_slug)]
ParsedClaimId = Annotated[ClaimId, AfterValidator(parse_claim_id)]
ParsedWriterName = Annotated[WriterName, AfterValidator(parse_writer_name)]
