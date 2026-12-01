import re
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field, WithJsonSchema

from agent_skills_mcp.models.names import HandoffName, ProjectName, Slug


class Model(BaseModel):
    pass


def get_directory_name(project_dir: str) -> str:
    return Path(project_dir).name


def get_slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")


ProjectDir = Annotated[
    ProjectName,
    BeforeValidator(get_directory_name),
    WithJsonSchema({"type": "string", "description": "Absolute path of the project's working directory."}),
]

HandoffSlug = Annotated[
    Slug,
    BeforeValidator(get_slug),
    WithJsonSchema({"type": "string", "description": "Becomes the slug at the end of the handoff name."}),
]

HandoffNameParam = Annotated[HandoffName, Field(description="Name of a saved handoff.")]
