from datetime import datetime
from enum import StrEnum
from typing import ClassVar, override

from pydantic import TypeAdapter
from sqlalchemy import REAL, Dialect, Integer, Text, TypeDecorator
from sqlalchemy.orm import DeclarativeBase
from typing_extensions import TypeForm


class JSONSQLAdapter[T](TypeDecorator[T]):
    impl = Text
    cache_ok = True

    def __init__(self, py_type: TypeForm[T]) -> None:
        super().__init__()
        self.py_type = py_type
        self.adapter: TypeAdapter[T] = TypeAdapter(py_type)

    @override
    def process_bind_param(self, value: T | None, dialect: Dialect) -> str | None:
        if value is None:
            return None
        return self.adapter.dump_json(value, warnings="error").decode()

    @override
    def process_result_value(self, value: str | None, dialect: Dialect) -> T | None:
        if value is None:
            return None
        return self.adapter.validate_json(value)


class EnumSQLAdapter[T: StrEnum](TypeDecorator[T]):
    impl = Text
    cache_ok = True

    def __init__(self, py_type: type[T]) -> None:
        super().__init__()
        self.py_type = py_type

    @override
    def process_bind_param(self, value: T | None, dialect: Dialect) -> str | None:
        return None if value is None else self.py_type(value).value

    @override
    def process_result_value(self, value: str | None, dialect: Dialect) -> T | None:
        return None if value is None else self.py_type(value)


class TimeSQLAdapter(TypeDecorator[datetime]):
    impl = Text
    cache_ok = True

    @override
    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> str | None:
        return None if value is None else value.isoformat()

    @override
    def process_result_value(self, value: str | None, dialect: Dialect) -> datetime | None:
        return None if value is None else datetime.fromisoformat(value)


class FlagSQLAdapter(TypeDecorator[bool]):
    impl = Integer
    cache_ok = True

    @override
    def process_bind_param(self, value: bool | None, dialect: Dialect) -> int | None:
        return None if value is None else int(value)

    @override
    def process_result_value(self, value: int | None, dialect: Dialect) -> bool | None:
        return None if value is None else bool(value)


class Base(DeclarativeBase):
    __table_args__: ClassVar = {"sqlite_strict": True}
    type_annotation_map: ClassVar = {str: Text, float: REAL, datetime: TimeSQLAdapter, bool: FlagSQLAdapter}


class SearchBase(DeclarativeBase):
    type_annotation_map: ClassVar = {str: Text, float: REAL}
