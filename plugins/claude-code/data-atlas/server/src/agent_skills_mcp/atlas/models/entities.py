from pydantic import Field

from agent_skills_mcp.atlas.models.base import ClosedModel, NonEmptyText
from agent_skills_mcp.atlas.models.ids import EntityId, ItemId


class LinkedFile(ClosedModel):
    path: str


class FoundEntity(ClosedModel):
    id: EntityId
    label: str
    description: str
    aliases: list[str]
    files: list[LinkedFile]


class RedirectedEntity(ClosedModel):
    """The entity that a merged id leads to. `redirected_from` is the merged id that the agent sent."""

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
    match: str


class EntityMention(ClosedModel):
    entity: EntityId
    item: ItemId
    file: str
    line: int
    quote: str


class RelabelChange(ClosedModel):
    label: NonEmptyText = Field(description="the new label.\nThe old label becomes an alias.")


class DescribeChange(ClosedModel):
    description: NonEmptyText = Field(description="the new description")


class AliasChange(ClosedModel):
    aliases: list[NonEmptyText] = Field(min_length=1, description="aliases to add.\nThe entity keeps the ones it has.")


class LinkFilesChange(ClosedModel):
    files: list[NonEmptyText] = Field(
        min_length=1,
        description="absolute paths of files in the inventory to link to the entity.\n"
        "A file has one entity. A file that another entity has is refused.",
    )


class UnlinkFilesChange(ClosedModel):
    unlink_files: list[NonEmptyText] = Field(
        min_length=1, description="absolute paths of files to unlink from the entity"
    )


type Change = RelabelChange | DescribeChange | AliasChange | LinkFilesChange | UnlinkFilesChange
