from typing import override

from pydantic import TypeAdapter
from sqlalchemy import Dialect, Text, TypeDecorator


class JSONSQLAdapter[T](TypeDecorator[T]):
    impl = Text
    cache_ok = True

    def __init__(self, py_type: type[T]) -> None:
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
