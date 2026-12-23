from pathlib import Path

from pydantic import Field, PositiveFloat, PositiveInt, ValidationError, field_validator
from pydantic_core import ErrorDetails, PydanticCustomError
from pydantic_settings import BaseSettings, SettingsConfigDict

from agent_skills_mcp.models.base import expand_home
from agent_skills_mcp.models.settings import AtlasSettings, describe_atlas_database


def get_variable_prefix() -> str:
    return "DATA_ATLAS_"


class RuntimeSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix=get_variable_prefix(), env_ignore_empty=True, extra="forbid", frozen=True
    )


class DatabaseSettings(RuntimeSettings):
    database: Path = Field(description=describe_atlas_database())
    busy_timeout_seconds: PositiveFloat = 60
    write_ahead_timeout_seconds: PositiveFloat = 60
    write_ahead_retry_seconds: PositiveFloat = 0.01

    @field_validator("database", mode="before")
    @classmethod
    def refuse_blank(cls, sent: object) -> object:
        match sent:
            case str() if not sent.strip():
                raise PydanticCustomError("missing", "Field required")
            case _:
                return sent

    @field_validator("database")
    @classmethod
    def check_database(cls, chosen: Path) -> Path:
        path = expand_home(chosen).resolve()
        if path.is_dir():
            raise ValueError(f"{path} is a folder")
        if path.is_file() and not is_database_file(path):
            raise ValueError(f"{path} is not a SQLite database file")
        return path


class RangeSettings(RuntimeSettings):
    range_max: PositiveInt
    lease_seconds: PositiveFloat

    def compute_lease_end(self, now: float) -> float:
        return now + self.lease_seconds


class SearchSettings(RuntimeSettings):
    trigram_threshold: float = Field(gt=0, le=1)
    candidate_limit: PositiveInt = 10


class StoredRangeSettings(DatabaseSettings, RangeSettings):
    pass


class StoredSearchSettings(DatabaseSettings, SearchSettings):
    pass


class RangeSearchSettings(StoredRangeSettings, StoredSearchSettings):
    pass


class BadRuntimeSettings(ValueError):
    def __init__(self, kind: type[RuntimeSettings], errors: list[ErrorDetails]) -> None:
        super().__init__(kind, errors)
        self.kind = kind
        self.errors = errors


def is_database_file(path: Path) -> bool:
    header = b"SQLite format 3\x00"
    with path.open("rb") as file:
        found = file.read(len(header))
    return found in (b"", header)


def get_variable_name(field: str) -> str:
    return f"{get_variable_prefix()}{field}".upper()


def get_setting_name(field: str) -> str:
    name = f"atlas_{field}"
    return name if name in AtlasSettings.model_fields else get_variable_name(field)


def load_settings[Kind: RuntimeSettings](kind: type[Kind], **chosen: object) -> Kind:
    try:
        return kind.model_validate(chosen)
    except ValidationError as error:
        raise BadRuntimeSettings(kind, error.errors()) from error
