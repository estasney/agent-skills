from dataclasses import dataclass
from typing import Annotated

from pydantic import GetCoreSchemaHandler, ValidatorFunctionWrapHandler
from pydantic_core import CoreSchema, core_schema


@dataclass(frozen=True)
class Letter:
    letter: str

    def parse_id(self, sent: object, check_pattern: ValidatorFunctionWrapHandler) -> int:
        match sent:
            case int() if not isinstance(sent, bool):
                return sent
            case _:
                return int(check_pattern(sent).removeprefix(self.letter))

    def format_id(self, number: int) -> str:
        return f"{self.letter}{number}"

    def __get_pydantic_core_schema__(self, source: object, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_wrap_validator_function(
            self.parse_id,
            core_schema.str_schema(pattern=f"^{self.letter}[1-9][0-9]*$"),
            serialization=core_schema.plain_serializer_function_ser_schema(
                self.format_id, return_schema=core_schema.str_schema()
            ),
        )


EntityId = Annotated[int, Letter("Q")]
ItemId = Annotated[int, Letter("M")]
RangeId = Annotated[int, Letter("R")]
