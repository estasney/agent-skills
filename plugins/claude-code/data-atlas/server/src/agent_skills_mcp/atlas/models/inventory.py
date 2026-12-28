import os
from pathlib import Path
from typing import Annotated, NewType

from pydantic import AfterValidator, Field

from agent_skills_mcp.atlas.models.base import ClosedModel

RootFolder = Annotated[
    Path,
    AfterValidator(lambda path: path.expanduser().resolve(strict=True)),
    Field(description="the path of an existing folder"),
]

FolderPrefix = NewType("FolderPrefix", str)


def get_folder_prefix(root_folder: Path) -> FolderPrefix:
    """The start of the path of each file below a root folder."""
    return FolderPrefix(f"{root_folder}{os.sep}")


class LocationIngested(ClosedModel):
    files: int
    new_ranges: int
