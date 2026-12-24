from enum import Enum
from typing import Annotated

from pydantic import Field, GetCoreSchemaHandler, PlainSerializer
from pydantic_core import CoreSchema, core_schema


class Letter(Enum):
    ENTITY = "Q"
    ITEM = "M"
    RANGE = "R"

    def format_id(self, number: int) -> str:
        return f"{self.value}{number}"

    def parse_id(self, sent: str) -> int:
        number = int(sent.removeprefix(self.value))
        if number.bit_length() > 63:
            raise ValueError(f"{sent} is larger than any id can be")
        return number

    def __get_pydantic_core_schema__(self, source: object, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(
            self.parse_id, core_schema.str_schema(pattern=f"^{self.value}[1-9][0-9]*$")
        )


SentEntity = Annotated[int, Letter.ENTITY]
SentItem = Annotated[int, Letter.ITEM]
SentRange = Annotated[int, Letter.RANGE, Field(description="an R id that lease_range returned")]
SentEntities = Annotated[list[SentEntity], Field(description="ids of entities in the database, such as Q12")]

EntityId = Annotated[int, PlainSerializer(Letter.ENTITY.format_id)]
ItemId = Annotated[int, PlainSerializer(Letter.ITEM.format_id)]
RangeId = Annotated[int, PlainSerializer(Letter.RANGE.format_id)]
RedirectedFrom = Annotated[EntityId | None, Field(exclude_if=lambda entity: entity is None)]
