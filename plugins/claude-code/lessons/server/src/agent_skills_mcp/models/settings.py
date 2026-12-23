from typing import Annotated, Literal

from pydantic import (
    ConfigDict,
    Field,
    PositiveInt,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
)

from agent_skills_mcp.models.base import Model

Device = Literal["auto", "cpu", "cuda"]
TrigramThreshold = Annotated[float, Field(gt=0, le=1)]


class VexiconSettings(Model):
    lessons_space: str = Field(
        default="lessons", title="Lessons space", description="Vexicon space where the learn skill stores lessons."
    )
    embedding_repo_id: str = Field(
        default="sentence-transformers/multi-qa-MiniLM-L6-cos-v1",
        title="Embedding model",
        description="Model a skill uses when it creates a space. "
        "With a GPU, sentence-transformers/multi-qa-mpnet-base-cos-v1 is better.",
    )
    device: Device = Field(
        default="auto",
        title="Device",
        description="Device that runs the embedding model. Auto uses a GPU when one is present.",
    )
    vexicon: bool = Field(
        default=True, title="Vexicon", description="Mount the vexicon knowledge store. Takes effect on restart."
    )


class AtlasSettings(Model):
    atlas_database: str = Field(
        default="data-atlas.sqlite3",
        title="Atlas database",
        description="Data Atlas database file. A relative path is relative to the data directory. "
        "Takes effect on restart.",
    )
    atlas_range_max: PositiveInt = Field(
        default=20_000,
        title="Atlas range size",
        description="Most code points of file text in one Data Atlas range. "
        "A file already cut into ranges keeps them. Takes effect on restart.",
    )
    atlas_lease_seconds: PositiveInt = Field(
        default=600,
        title="Atlas lease time",
        description="Seconds that a Data Atlas range stays held after each successful call on it. "
        "Takes effect on restart.",
    )
    atlas_trigram_threshold: TrigramThreshold = Field(
        default=0.3,
        title="Atlas trigram threshold",
        description="Lowest trigram similarity, above 0 and at most 1, at which Data Atlas search gives a similar "
        "name. A higher value gives fewer names. Takes effect on restart.",
    )

    @field_validator("atlas_database", mode="before")
    @classmethod
    def replace_null(cls, sent: object) -> object:
        return cls.model_fields["atlas_database"].default if sent is None else sent


class UserSettings(AtlasSettings, VexiconSettings):
    """`settings.yaml` in the data directory. Every harness reads the same file."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class UsedSettings(UserSettings):
    @model_serializer(mode="wrap")
    def dump_given(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        dumped: dict[str, object] = handler(self)
        return {name: value for name, value in dumped.items() if name in self.model_fields_set}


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
    settings: UsedSettings = Field(
        description="The user's settings that this server uses: those of the tool groups it serves, and on a harness "
        "that stores the settings, only those the harness passes."
    )
    vexicon: VexiconPaths
    atlas_database: str | None = Field(
        description="Data Atlas database file in use. None: this server does not serve Data Atlas."
    )
