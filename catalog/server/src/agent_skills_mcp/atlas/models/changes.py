from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from agent_skills_mcp.atlas.models.base import Closed
from agent_skills_mcp.atlas.models.inventory import Kind, Reason


class Agent(Closed):
    kind: Literal["Person", "SoftwareAgent"]
    name: Annotated[str, StringConstraints(min_length=1)]


def build_server_agent() -> Agent:
    return Agent(kind="SoftwareAgent", name="data-atlas")


def build_worker_agent() -> Agent:
    return Agent(kind="SoftwareAgent", name="model")


class Created(Closed):
    type: Literal["created"] = "created"
    label: str
    description: str


class Relabeled(Closed):
    type: Literal["relabeled"] = "relabeled"
    before: str
    after: str


class Described(Closed):
    type: Literal["described"] = "described"
    before: str
    after: str


class Named(Closed):
    type: Literal["named"] = "named"
    names: list[str]


class Decided(Closed):
    type: Literal["decided"] = "decided"
    item: int
    before: int | None
    after: int


class Absorbed(Closed):
    type: Literal["absorbed"] = "absorbed"
    entity: int
    names: list[str]
    items: list[int]


class Tagged(Closed):
    type: Literal["tagged"] = "tagged"
    reason: Reason


class Rehashed(Closed):
    type: Literal["rehashed"] = "rehashed"
    before: str
    after: str


class KindChanged(Closed):
    type: Literal["kind_changed"] = "kind_changed"
    before: Kind
    after: Kind
    reason: Reason | None


type Body = Annotated[
    Created | Relabeled | Described | Named | Decided | Absorbed | Tagged | Rehashed | KindChanged,
    Field(discriminator="type"),
]
