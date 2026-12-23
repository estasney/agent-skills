import re
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field

from agent_skills_mcp.models.names import HandoffName, ProjectName, Slug


class Model(BaseModel):
    pass


def is_handoff_name(value: str) -> bool:
    return re.fullmatch(r"\d{8}T\d{6}-[a-z0-9]+(-[a-z0-9]+)*", value) is not None


def parse_project_name(project_dir: str) -> ProjectName:
    name = Path(project_dir).name
    if not name or name in {".", ".."}:
        raise ValueError("It must be a path that ends in a directory name")
    return ProjectName(name)


def parse_absolute_path(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError("It must be an absolute path")
    return path


class UnknownHome(ValueError):
    def __init__(self, path: Path) -> None:
        super().__init__(f"The home folder in {path} is not known")


def expand_home(path: Path) -> Path:
    try:
        return path.expanduser()
    except RuntimeError as error:
        raise UnknownHome(path) from error


def parse_slug(text: str) -> Slug:
    slug = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")
    if not slug:
        raise ValueError("It must have at least one letter or digit")
    return Slug(slug)


def parse_handoff_name(value: str) -> HandoffName:
    if not is_handoff_name(value):
        raise ValueError("It must be a handoff name such as 20261201T093000-fix-the-build")
    return HandoffName(value)


ProjectDir = Annotated[
    ProjectName,
    AfterValidator(parse_project_name),
    Field(description="Absolute path of the project's working directory."),
]

HandoffSlug = Annotated[
    Slug, AfterValidator(parse_slug), Field(description="Becomes the slug at the end of the handoff name.")
]

SavedHandoffName = Annotated[HandoffName, AfterValidator(parse_handoff_name)]


AbsolutePath = Annotated[Path, AfterValidator(parse_absolute_path)]
