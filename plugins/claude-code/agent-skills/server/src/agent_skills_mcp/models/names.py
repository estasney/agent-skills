import re
from typing import Any, ClassVar, Self

from pydantic import GetCoreSchemaHandler, GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, core_schema


class ValidatedName(str):
    """A str that can only be created from a value that matches `pattern`."""

    pattern: ClassVar[str]
    rule: ClassVar[str]

    def __new__(cls, value: str) -> Self:
        if not cls.matches(value):
            raise ValueError(f"{value!r} must be {cls.rule}")
        return super().__new__(cls, value)

    @classmethod
    def matches(cls, value: str) -> bool:
        return re.fullmatch(cls.pattern, value) is not None

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())

    @classmethod
    def __get_pydantic_json_schema__(cls, schema: CoreSchema, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
        return {**handler(schema), "pattern": cls.pattern}


class ProjectName(ValidatedName):
    pattern = r"(?!\.\.?$)[^/\\]+"
    rule = "a single directory name"


class Slug(ValidatedName):
    pattern = r"[a-z0-9]+(-[a-z0-9]+)*"
    rule = "lowercase letters and digits joined by single hyphens"


class HandoffName(ValidatedName):
    pattern = r"\d{8}T\d{6}-[a-z0-9]+(-[a-z0-9]+)*"
    rule = "a handoff name such as 20261201T093000-fix-the-build"
