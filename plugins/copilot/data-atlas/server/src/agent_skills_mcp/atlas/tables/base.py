from typing import Annotated, ClassVar, override

from pydantic import TypeAdapter
from sqlalchemy import JSON, Dialect, Integer, String, TypeDecorator
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeEngine

from agent_skills_mcp.atlas.models.ids import StartsWithLetter, starts_with_m, starts_with_q, starts_with_r
from agent_skills_mcp.atlas.names import NormalizedName


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[object, type[TypeEngine[str]]]] = {NormalizedName: String}


class LetteredIdColumn(TypeDecorator[str]):
    """An integer column whose value outside the database has the letter before the number, such as Q12."""

    impl = Integer
    cache_ok = True

    def __init__(self, starts_with: StartsWithLetter) -> None:
        super().__init__()
        self.starts_with = starts_with
        self.adapter = TypeAdapter[str](Annotated[str, starts_with])

    @override
    def process_bind_param(self, value: object, dialect: Dialect) -> int | None:
        match value:
            case None:
                return None
            case _:
                return int(self.adapter.validate_python(value).removeprefix(self.starts_with.letter))

    @override
    def process_result_value(self, value: object, dialect: Dialect) -> str | None:
        match value:
            case None:
                return None
            case _:
                return self.adapter.validate_python(f"{self.starts_with.letter}{value}")


class TextsFromJson(TypeDecorator[list[str]]):
    """The type of an SQL expression that builds a JSON array of texts. Outside the database it is a list."""

    impl = JSON
    cache_ok = True


entity_id_column = LetteredIdColumn(starts_with_q)
mention_id_column = LetteredIdColumn(starts_with_m)
range_id_column = LetteredIdColumn(starts_with_r)
