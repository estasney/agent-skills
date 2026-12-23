from pathlib import Path

from pydantic import Field, PositiveFloat, PositiveInt, ValidationError, field_validator
from pydantic_core import ErrorDetails, PydanticCustomError
from pydantic_settings import BaseSettings, SettingsConfigDict


class AtlasSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DATA_ATLAS_", env_ignore_empty=True, extra="forbid", frozen=True)


class DatabaseSettings(AtlasSettings):
    database: Path = Field(description="the path of a Data Atlas database file, or of one that does not exist yet")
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
        path = chosen.expanduser().resolve()
        if path.is_dir():
            raise ValueError(f"{get_variable_name('database')} names {path}, which is a folder")
        if path.is_file() and not is_database_file(path):
            raise ValueError(f"{get_variable_name('database')} names {path}, which is not a SQLite database file")
        return path


class RangeSettings(AtlasSettings):
    range_max: PositiveInt
    lease_seconds: PositiveFloat


class SearchSettings(AtlasSettings):
    trigram_threshold: float = Field(gt=0, le=1)
    candidate_limit: PositiveInt = 10


class StoredRangeSettings(DatabaseSettings, RangeSettings):
    pass


class StoredSearchSettings(DatabaseSettings, SearchSettings):
    pass


class RangeSearchSettings(StoredRangeSettings, StoredSearchSettings):
    pass


class BadSettings(ValueError):
    def __init__(self, kind: type[AtlasSettings], errors: list[ErrorDetails]) -> None:
        super().__init__(kind, errors)
        self.kind = kind
        self.errors = errors


def is_database_file(path: Path) -> bool:
    header = b"SQLite format 3\x00"
    with path.open("rb") as file:
        found = file.read(len(header))
    return found in (b"", header)


def get_variable_name(field: str) -> str:
    return f"{AtlasSettings.model_config.get('env_prefix', '')}{field}".upper()


def load_settings[Kind: AtlasSettings](kind: type[Kind]) -> Kind:
    try:
        return kind()
    except ValidationError as error:
        raise BadSettings(kind, error.errors()) from error
