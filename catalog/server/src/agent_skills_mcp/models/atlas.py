from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, Field


def parse_atlas_dir(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError("must be an absolute path")
    return path


AtlasDir = Annotated[
    Path,
    AfterValidator(parse_atlas_dir),
    Field(description="Absolute path of the atlas directory. It is a git repository of its own."),
]
