from typing import Literal

from pydantic import ConfigDict, Field, PositiveInt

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
    atlas_database: str = Field(
        default="data-atlas.sqlite3",
        title="Atlas database",
        description="Data Atlas database file. A relative path is relative to the data directory. "
        "The folder must exist. Takes effect on restart.",
    )
    atlas_range_max: PositiveInt = Field(
        default=20_000,
        title="Atlas range size",
        description="Most code points of file text in one Data Atlas range. A file already cut into ranges keeps them. "
        "Takes effect on restart.",
    )
    atlas_lease_seconds: PositiveInt = Field(
        default=600,
        title="Atlas lease time",
        description="Seconds that a Data Atlas range stays held after each successful call on it. "
        "Takes effect on restart.",
    )
    atlas_trigram_threshold: float = Field(
        default=0.3,
        gt=0,
        le=1,
        title="Atlas trigram threshold",
        description="Lowest trigram similarity, above 0 and at most 1, at which Data Atlas search gives a similar "
        "name. A higher value gives fewer names. Takes effect on restart.",
    )


class VexiconPaths(Model):
    requirement: str | None = Field(description="Pinned vexicon release, for `uvx --from` or `uv run --with`.")
    chroma: str
    index_db: str


class SettingsReport(Model):
    settings_file: str | None = Field(
        description="Edit this YAML file to change a setting. Missing keys use the defaults. None: the harness "
        "stores the settings."
    )
    data_dir: str
    settings: UserSettings
    vexicon: VexiconPaths
    atlas_database: str = Field(
        description="Data Atlas database file of the settings. The server opens it when it starts."
    )
