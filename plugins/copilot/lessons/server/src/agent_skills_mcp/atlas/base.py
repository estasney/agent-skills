import inspect
import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
from typing import Annotated, ClassVar, NewType

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    GetJsonSchemaHandler,
    JsonValue,
    StringConstraints,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, core_schema

from agent_skills_mcp.models.base import Model

BareName = NewType("BareName", str)
ClaimId = NewType("ClaimId", str)


def bare_name_form(text: str) -> str:
    """
    The key form of a name that a key holds whole, such as the name of a system, a rule or a concept: the one form
    of a name, with ':' taken as a blank and `-` in place of `_`. Letters, digits and other characters of any script
    stay. A key form holds no ':', so no name in it reads as the prefix of a kind.
    """
    return name_form(text.replace(":", " ")).replace("_", "-")


def parse_bare_name(value: str) -> BareName:
    """A name that is already in its key form."""
    if not value or bare_name_form(value) != value:
        raise ValueError("must be a name in its key form: case folded, with '-' between its words")
    return BareName(value)


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Names = Annotated[tuple[Text, ...], Field(min_length=1)]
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
class StoredRecord:
    """
    The validation context of a record that this or another version stored. A name of an open list in it is read
    as written.
    """


@dataclass(frozen=True)
class OtherName:
    """A name of an open list that no known name of the list fits."""

    value: str


def name_form(text: str) -> str:
    """
    The one form of a name: NFC, case folded, and each run of blanks, `-` and `_` one `_`, with none at the ends.
    Letters and digits of any script stay.
    """
    folded = unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).casefold())
    return "_".join(part for part in re.split(r"[\s_-]+", folded) if part)


@dataclass(frozen=True)
class OpenList[K: Enum]:
    """
    The type of a value of an open list with the known names of `known`. An input is any text with a character
    that is not blank, of at most `longest` characters. It is put in its form, and it is the known name whose form
    it equals, else another name in that form. A stored value is read as written: the known name that it spells,
    else another name of any length and characters.
    """

    known: type[K]

    longest: ClassVar[int] = 120
    problem: ClassVar[str] = f"must be a known name or another name in plain words, at most {longest} characters"

    def parse(self, value: object, info: core_schema.ValidationInfo) -> K | OtherName:
        match value:
            case OtherName():
                return value
            case Enum() if isinstance(value, self.known):
                return value
            case str() if isinstance(info.context, StoredRecord):
                return known_or_other(self.known, value)
            case str() if len(value) <= self.longest and name_form(value):
                form = name_form(value)
                return next((member for member in self.known if name_form(member.value) == form), OtherName(form))
            case _:
                raise ValueError(self.problem)

    def __get_pydantic_core_schema__(self, source: type, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.with_info_plain_validator_function(
            self.parse,
            json_schema_input_schema=core_schema.str_schema(max_length=self.longest),
            serialization=core_schema.plain_serializer_function_ser_schema(lambda name: name.value),
        )

    def __get_pydantic_json_schema__(self, schema: CoreSchema, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
        """Text, with a description that lists the known names from the docstring of their enum."""
        if self.known.__doc__ is None:
            raise ValueError(f"the known names of {self.known.__name__} need a docstring that describes them")
        return {
            "type": "string",
            "maxLength": self.longest,
            "description": f"{inspect.cleandoc(self.known.__doc__)}\nElse your own name in plain words. "
            "Never a known name that does not fit.",
        }


def open_name_form(value: str, info: core_schema.ValidationInfo) -> str:
    """
    A name that the agent or the user chooses for an open form, such as a kind name or a field name: an input is
    put in its form, and a stored name is read as written. Only a name without a character that is not blank is
    refused.
    """
    if isinstance(info.context, StoredRecord):
        return value
    form = name_form(value)
    if not form:
        raise ValueError("must hold a character that is not blank")
    return form


type OpenName = Annotated[str, AfterValidator(open_name_form)]


def known_or_other[K: Enum](known: type[K], stored: str) -> K | OtherName:
    """A stored name of an open list: the known name that it spells, else another name as written."""
    return next((member for member in known if member.value == stored), OtherName(stored))


class AtlasRecord(Model):
    model_config = ConfigDict(extra="forbid", frozen=True, json_schema_extra=terse_schema)
