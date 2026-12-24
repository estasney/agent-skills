from typing import ClassVar, override

from pydantic import TypeAdapter
from sqlalchemy import REAL, Dialect, Text, TypeDecorator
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


class Base(DeclarativeBase):
    __table_args__: ClassVar = {"sqlite_strict": True}
    type_annotation_map: ClassVar = {str: Text, float: REAL}


class SearchBase(DeclarativeBase):
    type_annotation_map: ClassVar = {str: Text, float: REAL}
