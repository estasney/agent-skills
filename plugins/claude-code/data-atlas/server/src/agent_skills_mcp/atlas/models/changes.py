from typing import Annotated, Literal

from pydantic import Field

from agent_skills_mcp.atlas.models.base import ClosedModel, NonEmptyText
from agent_skills_mcp.atlas.models.ids import EntityId


class LabelChange(ClosedModel):
    kind: Literal["relabel"]
    label: NonEmptyText = Field(description="the new label.\nThe old label becomes an alias.")


class DescriptionChange(ClosedModel):
    kind: Literal["describe"]
    description: NonEmptyText = Field(description="the new description")


class NewAliasesChange(ClosedModel):
    kind: Literal["add_aliases"]
    aliases: list[NonEmptyText] = Field(min_length=1, description="aliases to add.\nThe entity keeps the ones it has.")


class NewFileLinksChange(ClosedModel):
    kind: Literal["link_files"]
    files: list[NonEmptyText] = Field(
        min_length=1,
        description="absolute paths of files in the inventory to link to the entity.\n"
        "A file has one entity. A file that another entity has is refused.",
    )


class RemovedFileLinksChange(ClosedModel):
    kind: Literal["unlink_files"]
    files: list[NonEmptyText] = Field(min_length=1, description="absolute paths of files to unlink from the entity")


type Change = Annotated[
    LabelChange | DescriptionChange | NewAliasesChange | NewFileLinksChange | RemovedFileLinksChange,
    Field(discriminator="kind"),
]
SentChange = Annotated[
    Change, Field(description="a new label, a new description, aliases to add, files to link, or files to unlink")
]
SentEntity = Annotated[EntityId, Field(description="the Q id of the entity to edit")]
