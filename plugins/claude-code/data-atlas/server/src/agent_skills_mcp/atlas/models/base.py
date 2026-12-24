from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Results[Each](Closed):
    result: list[Each]


def refuse_blank(text: str) -> str:
    if not text.strip():
        raise ValueError("It must have a character that is not white space")
    return text


Text = Annotated[str, AfterValidator(refuse_blank)]
