from dataclasses import dataclass
from typing import Annotated

from pydantic import Field, GetCoreSchemaHandler, GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, core_schema


@dataclass(frozen=True)
class StartsWithLetter:
    """
    Text that is one letter and a positive whole number, such as Q12. An agent reads and sends an id in this form.
    The schema says the form in words. A description on a field replaces those words.
    """

    letter: str

    def __get_pydantic_core_schema__(self, source: object, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.str_schema(pattern=f"^{self.letter}[1-9][0-9]*$")

    def __get_pydantic_json_schema__(self, schema: CoreSchema, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
        described = f"the letter {self.letter} and a positive whole number, such as {self.letter}12"
        return {"description": described, **handler(schema)}


starts_with_q = StartsWithLetter("Q")
starts_with_m = StartsWithLetter("M")
starts_with_r = StartsWithLetter("R")

EntityId = Annotated[str, starts_with_q]
MentionId = Annotated[str, starts_with_m]
RangeId = Annotated[str, starts_with_r]
ListedRangeId = Annotated[RangeId, Field(description="an R id that list_ranges listed")]
