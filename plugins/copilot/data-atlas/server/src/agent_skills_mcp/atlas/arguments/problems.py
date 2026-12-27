from pydantic import BaseModel, JsonValue, RootModel


class ArgumentProblem(BaseModel):
    """
    One entry of the errors of a Pydantic validation error, as its JSON form has it.
    `loc` leads from a node of the schema to the place of the problem. `input` is what Pydantic read there.
    """

    type: str
    loc: tuple[str | int, ...]
    msg: str
    input: JsonValue


class ArgumentProblems(RootModel[list[ArgumentProblem]]):
    """The errors of one Pydantic validation error, in the order of Pydantic."""
