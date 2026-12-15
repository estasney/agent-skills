from typing import Literal

from pydantic import ConfigDict, Field

from agent_skills_mcp.models.base import Model


class UserSettings(Model):
    """`settings.yaml` in the data directory. Every harness reads the same file."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    lessons_space: str = Field(
        default="lessons", title="Lessons space", description="Vexicon space where the learn skill stores lessons."
    )
    embedding_repo_id: str = Field(
        default="sentence-transformers/multi-qa-MiniLM-L6-cos-v1",
        title="Embedding model",
        description="Model a skill uses when it creates a space. "
        "With a GPU, sentence-transformers/multi-qa-mpnet-base-cos-v1 is better.",
    )
    device: Literal["auto", "cpu", "cuda"] = Field(
        default="auto",
        title="Device",
        description="Device that runs the embedding model. Auto uses a GPU when one is present.",
    )
    vexicon: bool = Field(
        default=True, title="Vexicon", description="Mount the vexicon knowledge store. Takes effect on restart."
    )


class VexiconPaths(Model):
    requirement: str | None = Field(description="Pinned vexicon release, for `uvx --from` or `uv run --with`.")
    chroma: str
    index_db: str


class SettingsReport(Model):
    settings_file: str | None = Field(
        description="YAML file that holds the settings. Missing keys use the defaults. None when the harness stores "
        "the settings in its own plugin configuration."
    )
    data_dir: str
    settings: UserSettings
    vexicon: VexiconPaths
