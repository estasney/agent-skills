from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Results[Each](ClosedModel):
    result: list[Each]


NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
