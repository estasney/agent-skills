from pydantic import BaseModel, JsonValue, RootModel


class ArgumentError(BaseModel):
    """
    One entry of the errors of a Pydantic validation error, as its JSON form has it.
    `loc` leads from a node of the schema to the place of the error. `input` is what Pydantic read there.
    """

    type: str
    loc: tuple[str | int, ...]
    msg: str
    input: JsonValue


class ArgumentErrors(RootModel[list[ArgumentError]]):
    """The errors of one Pydantic validation error, in the order of Pydantic."""
