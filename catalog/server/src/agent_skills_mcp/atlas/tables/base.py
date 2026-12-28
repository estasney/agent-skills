from typing import Annotated, override

from pydantic import TypeAdapter
from sqlalchemy import Dialect, Integer, TypeDecorator
from sqlalchemy.orm import DeclarativeBase

from agent_skills_mcp.atlas.models.ids import StartsWithLetter, starts_with_m, starts_with_q, starts_with_r


class Base(DeclarativeBase):
    pass


class LetteredIdColumn(TypeDecorator[str]):
    """
    An integer column. Its value outside the database has the letter before the number, such as Q12.
    Each value is checked on its way in and on its way out.
    """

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


entity_id_column = LetteredIdColumn(starts_with_q)
mention_id_column = LetteredIdColumn(starts_with_m)
range_id_column = LetteredIdColumn(starts_with_r)
