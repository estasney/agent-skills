"""User settings that every harness shares, read from `settings.yaml` in the data directory."""

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    lessons_space: str = Field(default="lessons", description="Vexicon space where the learn skill stores lessons")
    embedding_repo_id: str = Field(
        default="sentence-transformers/multi-qa-MiniLM-L6-cos-v1",
        description="Model a skill uses when it creates a space. "
        "With a GPU, sentence-transformers/multi-qa-mpnet-base-cos-v1 is better.",
    )
    device: Literal["auto", "cpu", "cuda"] = Field(
        default="auto", description="Device that runs the embedding model. Auto uses a GPU when one is present."
    )
    vexicon: bool = Field(default=True, description="Mount the vexicon knowledge store. Takes effect on restart.")


class VexiconPaths(BaseModel):
    project: str = Field(description="Locked environment to pass to `uv run --project`")
    chroma: str
    index_db: str


class SettingsReport(BaseModel):
    settings_file: str = Field(description="Edit this YAML file to change a setting. Missing keys use the defaults.")
    data_dir: str
    settings: Settings
    vexicon: VexiconPaths


def load_settings(path: Path) -> Settings:
    """Read the settings file, or return the defaults when it does not exist or is empty."""
    match path.is_file() and yaml.safe_load(path.read_text()):
        case dict(values):
            return Settings.model_validate(values)
        case None | False:
            return Settings()
        case other:
            raise ValueError(f"{path} must hold a mapping, not {type(other).__name__}")
