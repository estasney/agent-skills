import inspect
import re
from dataclasses import dataclass
from enum import Enum
from typing import Annotated, ClassVar, NewType, Self

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    JsonValue,
    StringConstraints,
    ValidationError,
    ValidatorFunctionWrapHandler,
)
from pydantic_core import CoreSchema, core_schema

from agent_skills_mcp.models.base import Model

# Also used in tool schema patterns, so it must be valid JSON Schema.
BARE_NAME_PATTERN = "[a-z0-9]+(-[a-z0-9]+)*"

BareName = NewType("BareName", str)
ClaimId = NewType("ClaimId", str)


def parse_bare_name(value: str) -> BareName:
    if re.fullmatch(BARE_NAME_PATTERN, value) is None:
        raise ValueError("must be a bare name of lowercase words joined by '-', without a prefix such as 'system:'")
    return BareName(value)


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Names = Annotated[tuple[Text, ...], Field(min_length=1)]
ParsedBareName = Annotated[BareName, AfterValidator(parse_bare_name)]
ParsedClaimId = Annotated[ClaimId, StringConstraints(pattern=r"^c-[0-9a-f]{16}$")]


def terse_schema(schema: dict[str, JsonValue]) -> None:
    """Drop what the schema already says: `default: null` beside `required`, `type` and `title` beside `const`."""
    match schema.get("properties"):
        case dict() as properties:
            props = [prop for prop in properties.values() if isinstance(prop, dict)]
            for prop in props:
                if "default" in prop and prop["default"] is None:
                    del prop["default"]
                if "const" in prop:
                    _ = prop.pop("type", None), prop.pop("title", None)
        case _:
            pass


@dataclass(frozen=True)
class OtherName:
    """
    A name of an open list that no known name of the list fits, kept as written. An input gives it as lowercase
    letters and digits, in words joined by `_` or `-`, of at most `longest` characters. A stored name keeps the form
    it was stored in.
    """

    value: str

    longest: ClassVar[int] = 60
    form: ClassVar[str] = "[a-z0-9]+([_-][a-z0-9]+)*"
    problem: ClassVar[str] = (
        f"must be a known name, or another name of lowercase words joined by '_' or '-', at most {longest} characters"
    )

    @classmethod
    def parse(cls, value: object) -> Self:
        """An input: another name as written, or the name itself when code passes one."""
        match value:
            case OtherName():
                return cls(value.value)
            case str() if len(value) <= cls.longest and re.fullmatch(cls.form, value) is not None:
                return cls(value)
            case _:
                raise ValueError(cls.problem)

    @classmethod
    def __get_pydantic_core_schema__(cls, source: type, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_plain_validator_function(
            cls.parse,
            json_schema_input_schema=core_schema.str_schema(max_length=cls.longest),
            serialization=core_schema.plain_serializer_function_ser_schema(lambda name: name.value),
        )


def one_open_list_problem(value: object, handler: ValidatorFunctionWrapHandler) -> object:
    """A value of an open list that is neither a known name nor another name has one problem, not one per form."""
    try:
        return handler(value)
    except ValidationError as error:
        raise ValueError(OtherName.problem) from error


def open_list_schema(known: type[Enum]) -> dict[str, JsonValue]:
    """
    The tool schema of an open list: text, with a description that lists the known names from the docstring of
    their enum and says that another name is valid when none fits.
    """
    if known.__doc__ is None:
        raise ValueError(f"the known names of {known.__name__} need a docstring that describes them")
    return {
        "type": "string",
        "maxLength": OtherName.longest,
        "description": f"{inspect.cleandoc(known.__doc__)}\nElse your own name, lowercase words joined by _. "
        "Never a known name that does not fit.",
    }


def known_or_other[K: Enum](known: type[K], stored: str) -> K | OtherName:
    """A stored name of an open list: the known name that it spells, else another name as written."""
    return next((member for member in known if member.value == stored), OtherName(stored))


class AtlasRecord(Model):
    model_config = ConfigDict(extra="forbid", frozen=True, json_schema_extra=terse_schema)
