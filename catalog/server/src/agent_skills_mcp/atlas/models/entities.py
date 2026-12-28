from typing import Annotated, Literal

from pydantic import Field

from agent_skills_mcp.atlas.models.base import ClosedModel, NonEmptyText
from agent_skills_mcp.atlas.models.ids import EntityId, MentionId


class LinkedFile(ClosedModel):
    path: str


class FoundEntity(ClosedModel):
    id: EntityId
    label: str
    description: str
    aliases: list[str]
    files: list[LinkedFile]


class RedirectedEntity(ClosedModel):
    """The entity that a merged id redirects to. `redirected_from` is the merged id that the agent sent."""

    id: EntityId
    redirected_from: EntityId
    label: str
    description: str
    aliases: list[str]
    files: list[LinkedFile]


class SearchHit(ClosedModel):
    id: EntityId
    label: str
    description: str
    name: str


class EntityMention(ClosedModel):
    entity: EntityId
    mention: MentionId
    file: str
    line: int
    quote: str


class RelabelChange(ClosedModel):
    kind: Literal["relabel"]
    label: NonEmptyText = Field(description="the new label.\nThe old label becomes an alias.")


class DescribeChange(ClosedModel):
    kind: Literal["describe"]
    description: NonEmptyText = Field(description="the new description")


class AddAliasesChange(ClosedModel):
    kind: Literal["add_aliases"]
    aliases: list[NonEmptyText] = Field(min_length=1, description="aliases to add.\nThe entity keeps the ones it has.")


class LinkFilesChange(ClosedModel):
    kind: Literal["link_files"]
    files: list[NonEmptyText] = Field(
        min_length=1,
        description="absolute paths of files in the inventory to link to the entity.\n"
        "A file has one entity. A file that another entity has is refused.",
    )


class UnlinkFilesChange(ClosedModel):
    kind: Literal["unlink_files"]
    files: list[NonEmptyText] = Field(min_length=1, description="absolute paths of files to unlink from the entity")


type Change = Annotated[
    RelabelChange | DescribeChange | AddAliasesChange | LinkFilesChange | UnlinkFilesChange,
    Field(discriminator="kind"),
]
