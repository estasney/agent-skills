from pydantic import BaseModel, JsonValue, RootModel


class ArgumentError(BaseModel):
    """One entry of the errors of a Pydantic validation error, as its JSON form has it."""

    type: str
    loc: tuple[str | int, ...]
    msg: str
    input: JsonValue


class ArgumentErrors(RootModel[list[ArgumentError]]):
    """The errors of one Pydantic validation error, in the order of Pydantic."""
