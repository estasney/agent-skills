from typing import Literal

from pydantic import ConfigDict, Field, PositiveInt, field_validator

from agent_skills_mcp.models.base import Model


class VexiconSettings(Model):
    lessons_space: str = Field(
        default="lessons", title="Lessons space", description="Vexicon space where the learn skill stores lessons."
    )
    embedding_repo_id: str = Field(
        default="sentence-transformers/multi-qa-MiniLM-L6-cos-v1",
        title="Embedding model",
        description="Model a skill uses when it creates a space. "
        "With a GPU, sentence-transformers/multi-qa-mpnet-base-cos-v1 is better. "
        "A space keeps the model it was created with.",
    )
    device: Literal["auto", "cpu", "cuda"] = Field(
        default="auto",
        title="Device",
        description="Device that runs the embedding model. Auto uses a GPU when one is present.",
    )
    vexicon: bool = Field(
        default=True, title="Vexicon", description="Mount the vexicon knowledge store. Takes effect on restart."
    )


def describe_atlas_database() -> str:
    return (
        "the path of a Data Atlas database file. Restart the server to make a new one at a path with no file. "
        "The folder must exist and be writable"
    )


class AtlasSettings(Model):
    atlas_database: str = Field(
        default="data-atlas.sqlite3",
        title="Atlas database",
        description="Data Atlas database file. A relative path is relative to the data directory.",
    )
    atlas_range_max: PositiveInt = Field(
        default=20_000,
        title="Atlas range size",
        description="Most code points of file text in one Data Atlas range. A file already cut into ranges keeps them.",
    )
    atlas_lease_seconds: PositiveInt = Field(
        default=600,
        title="Atlas lease time",
        description="Seconds that a Data Atlas range stays held after each successful call on it.",
    )
    atlas_trigram_threshold: float = Field(
        default=0.3,
        gt=0,
        le=1,
        title="Atlas trigram threshold",
        description="Lowest trigram similarity, above 0 and at most 1, at which Data Atlas search gives a similar "
        "name. A higher value gives fewer names.",
    )

    @field_validator("atlas_database", mode="before")
    @classmethod
    def replace_null(cls, sent: object) -> object:
        return cls.model_fields["atlas_database"].default if sent is None else sent


class UserSettings(AtlasSettings, VexiconSettings):
    model_config = ConfigDict(extra="forbid", frozen=True)
