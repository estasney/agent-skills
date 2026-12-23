from datetime import datetime
from pathlib import Path
from stat import S_ISDIR, S_ISREG

from pydantic import Field, PositiveFloat, PositiveInt, ValidationError, field_validator
from pydantic_core import ErrorDetails, PydanticCustomError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import Engine

from agent_skills_mcp.atlas.db import build_engine
from agent_skills_mcp.atlas.opening import read_mode, require_database, update_database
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
    start_timeout_seconds: PositiveFloat = 5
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
        try:
            match read_mode(path):
                case int(mode) if S_ISDIR(mode):
                    raise ValueError(f"{path} is a folder")
                case int(mode) if S_ISREG(mode) and not is_database_file(path):
                    raise ValueError(f"{path} is not a SQLite database file")
                case _:
                    pass
        except OSError as error:
            raise ValueError(f"{path} cannot be opened. {error.strerror}") from error
        return path

    def get_engine(self) -> Engine:
        require_database(self.database)
        engine = build_engine(self.database, "rw", self.busy_timeout_seconds)
        update_database(engine, self.database, self.write_ahead_timeout_seconds, self.write_ahead_retry_seconds)
        return engine


class RangeSettings(RuntimeSettings):
    range_max: PositiveInt
    lease_seconds: PositiveFloat

    def compute_lease_end(self, now: datetime) -> float:
        return now.timestamp() + self.lease_seconds


class SearchSettings(RuntimeSettings):
    trigram_threshold: float = Field(gt=0, le=1)
    candidate_limit: PositiveInt = 10


class RangeSearchSettings(DatabaseSettings, RangeSettings, SearchSettings):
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
