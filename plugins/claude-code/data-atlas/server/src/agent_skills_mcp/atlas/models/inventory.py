from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, Field

from agent_skills_mcp.atlas.models.base import ClosedModel

FolderLocation = Annotated[
    Path,
    AfterValidator(lambda path: path.expanduser().resolve(strict=True)),
    Field(description="the path of an existing folder"),
]


class InventorySurvey(ClosedModel):
    unopened: list[str]
