"""Catalog configuration models. `skillbuild` writes their JSON schemas to `catalog/schemas/`."""

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Author(Strict):
    name: str
    email: str


class Plugin(Strict):
    """`catalog/plugin.yaml`: identity shared by every harness."""

    name: str = Field(description="Plugin name in every manifest and marketplace")
    marketplace: str = Field(description="Marketplace name in every marketplace file")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    description: str
    homepage: str
    author: Author


class Variables(Strict):
    """Template variables. Every harness must set every one."""

    skill_dir: str = Field(description="How a SKILL.md names its own directory in a script path")
    skill_dir_note: str = Field(description="Sentence that explains `skill_dir`, or empty when the harness expands it")


class Harness(Strict):
    """`catalog/harnesses/<name>.yaml`: what one harness gets and where its files go."""

    name: str = Field(description="Value of the `harness` template variable")
    plugin_dir: Path = Field(description="Plugin output directory, relative to the repository root")
    manifest: Path = Field(description="Manifest path, relative to `plugin_dir`")
    marketplace: Path = Field(description="Marketplace file path, relative to the repository root")
    skills: list[str] = Field(min_length=1, description="Skill directory names under `catalog/skills/`")
    manifest_fields: dict[str, Any] = Field(default_factory=dict, description="Extra fields for this harness's manifest")
    variables: Variables


def load_yaml[T: BaseModel](model: type[T], path: Path) -> T:
    return model.model_validate(yaml.safe_load(path.read_text()))


def schemas() -> dict[str, dict[str, Any]]:
    """JSON schemas by file name, for editors and for `--check`."""
    return {
        "plugin.schema.json": Plugin.model_json_schema(),
        "harness.schema.json": Harness.model_json_schema(),
    }
