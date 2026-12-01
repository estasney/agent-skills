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


def parse_handoff_name(name: str) -> str:
    if Path(name).name != name or not name.endswith(".md"):
        raise ValueError("must be a handoff filename from list_handoffs")
    return name


def parse_slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
    if not slug:
        raise ValueError("must hold at least one letter or digit")
    return slug


ProjectDir = Annotated[
    str, AfterValidator(parse_project_name), Field(description="Absolute path of the project's working directory.")
]

HandoffName = Annotated[str, AfterValidator(parse_handoff_name), Field(description="A handoff filename from list_handoffs.")]

HandoffTitle = Annotated[
    str, AfterValidator(parse_slug), Field(description="Session name or a three-word slug for the filename.")
]
