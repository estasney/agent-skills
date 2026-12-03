from datetime import date
from pathlib import PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, NonNegativeInt, PositiveInt, StringConstraints, model_validator

from agent_skills_mcp.atlas.names import AtlasModel, Name, ObjectId, SystemCode, Text

type ContentHash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
"""SHA-256 of normalized content, in hex."""


class CodeCitation(AtlasModel):
    """A span of a source file at a commit. The unit hash anchors it when lines move."""

    kind: Literal["code"] = "code"
    repository: Name
    commit: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{7,64}$")]
    path: PurePosixPath
    start_line: PositiveInt
    end_line: PositiveInt
    unit_hash: ContentHash = Field(description="Hash of the normalized text of the cited extraction unit")
    symbol: Name | None = Field(default=None, description="Dotted path of the enclosing symbol, where there is one")

    @model_validator(mode="after")
    def check_line_order(self) -> Self:
        if self.end_line < self.start_line:
            raise ValueError(f"end_line {self.end_line} is before start_line {self.start_line}")
        return self


class CatalogCitation(AtlasModel):
    kind: Literal["catalog"] = "catalog"
    snapshot: ContentHash = Field(description="Fingerprint of the catalog snapshot that shows the object")
    object: ObjectId


class NoteSource(AtlasModel):
    kind: Literal["note"] = "note"
    path: PurePosixPath
    content_hash: ContentHash


class SessionSource(AtlasModel):
    kind: Literal["session"] = "session"
    session: Name


class TestimonyCitation(AtlasModel):
    """What a person said or wrote. It shows that the statement was made, not that it is true."""

    kind: Literal["testimony"] = "testimony"
    source: Annotated[NoteSource | SessionSource, Field(discriminator="kind")]
    quote: Text
    speaker: Text | None = None
    stated_on: date | None = None
    replaces: Text | None = Field(default=None, description="What the statement says it replaces, if it says so")


class ProfileCitation(AtlasModel):
    """One aggregate query run against a database, with its result."""

    kind: Literal["profile"] = "profile"
    system: SystemCode
    environment: Name
    query: Text
    run_at: AwareDatetime
    rows_scanned: NonNegativeInt
    result: dict[Name, int | float | str | bool | None]


type Evidence = Annotated[
    CodeCitation | CatalogCitation | TestimonyCitation | ProfileCitation, Field(discriminator="kind")
]
