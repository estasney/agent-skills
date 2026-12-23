from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

EntityId = Annotated[str, StringConstraints(pattern=r"^[PQ][1-9][0-9]*$")]

ItemId = Annotated[str, StringConstraints(pattern=r"^Q[1-9][0-9]*$")]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Agent(Closed):
    kind: Literal["Person", "SoftwareAgent"]
    name: Annotated[str, StringConstraints(min_length=1)]


def build_server_agent() -> Agent:
    return Agent(kind="SoftwareAgent", name="data-atlas")


def build_worker_agent() -> Agent:
    return Agent(kind="SoftwareAgent", name="model")


class EntityValue(Closed):
    type: Literal["entity"] = "entity"
    id: EntityId


class StringValue(Closed):
    type: Literal["string"] = "string"
    value: str


class DecimalValue(Closed):
    type: Literal["decimal"] = "decimal"
    value: Annotated[Decimal, Field(allow_inf_nan=False)]


class DateTimeValue(Closed):
    type: Literal["dateTime"] = "dateTime"
    value: AwareDatetime


Value = Annotated[EntityValue | StringValue | DecimalValue | DateTimeValue, Field(discriminator="type")]


class Claim(Closed):
    property: EntityId
    value: Value
    references: Annotated[frozenset[str], Field(min_length=1)]


class Statement(Closed):
    id: str
    subject: EntityId
    property: EntityId
    value: Value
    references: frozenset[str]


class Body(Closed):
    label: str | None = None
    set_label: bool = False
    description: str | None = None
    set_description: bool = False
    aliases_added: list[str] = []
    aliases_removed: list[str] = []
    redirect: EntityId | None = None
    added: list[Statement] = []
    removed: list[str] = []
    mentions_added: list[int] = []
    mentions_removed: list[int] = []


class Change(Closed):
    number: int
    entity: EntityId
    seq: int
    agent: Agent
    at: AwareDatetime
    body: Body
