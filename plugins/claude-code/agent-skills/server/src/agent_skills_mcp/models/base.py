import re
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field


class Model(BaseModel):
    pass


def parse_project_name(project_dir: str) -> str:
    name = Path(project_dir).name
    if not name or name in {".", ".."}:
        raise ValueError("must be a path that ends in a directory name")
    return name


def parse_slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
    if not slug:
        raise ValueError("must hold at least one letter or digit")
    return slug


ProjectDir = Annotated[
    str, AfterValidator(parse_project_name), Field(description="Absolute path of the project's working directory.")
]

HandoffName = Annotated[
    str,
    Field(
        pattern=r"^\d{8}T\d{6}-[a-z0-9]+(-[a-z0-9]+)*$",
        description="Name of a saved handoff, such as 20261201T093000-fix-the-build.",
    ),
]

HandoffTitle = Annotated[
    str, AfterValidator(parse_slug), Field(description="Session name or three words that the handoff name ends with.")
]
