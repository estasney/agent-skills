import hashlib
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from agent_skills_mcp.atlas.names import AtlasModel, Name, ObjectId, SystemCode


class SystemAddress(AtlasModel):
    kind: Literal["system"] = "system"
    system: SystemCode


class SchemaAddress(AtlasModel):
    kind: Literal["schema"] = "schema"
    system: SystemCode
    database: Name | None = Field(default=None, description="Absent on engines with one database per connection")
    schema_name: Name


class RelationAddress(AtlasModel):
    """A table, view, materialized view or external table."""

    kind: Literal["relation"] = "relation"
    system: SystemCode
    database: Name | None = None
    schema_name: Name
    relation: Name


class ColumnAddress(AtlasModel):
    kind: Literal["column"] = "column"
    system: SystemCode
    database: Name | None = None
    schema_name: Name
    relation: Name
    column: Name


class RoutineAddress(AtlasModel):
    kind: Literal["routine"] = "routine"
    system: SystemCode
    database: Name | None = None
    schema_name: Name
    routine: Name
    signature: Name | None = Field(default=None, description="Argument types, to tell overloads apart")


class TriggerAddress(AtlasModel):
    kind: Literal["trigger"] = "trigger"
    system: SystemCode
    database: Name | None = None
    schema_name: Name
    relation: Name
    trigger: Name


class JobAddress(AtlasModel):
    """A job in a database scheduler."""

    kind: Literal["job"] = "job"
    system: SystemCode
    database: Name | None = None
    schema_name: Name | None = None
    job: Name


type Address = Annotated[
    SystemAddress | SchemaAddress | RelationAddress | ColumnAddress | RoutineAddress | TriggerAddress | JobAddress,
    Field(discriminator="kind"),
]


def id_from_first_address(address: Address) -> ObjectId:
    """The id an object gets from its address when the atlas first records it. A later rename keeps this id."""
    return "o-" + hashlib.sha256(address.model_dump_json().encode()).hexdigest()[:16]


class AddressChange(AtlasModel):
    address: Address = Field(description="An address the object had before")
    until: AwareDatetime = Field(description="When the snapshot first showed the next address")


class PhysicalObject(AtlasModel):
    """One entry of the object registry: the stable id, the current address and the earlier ones."""

    id: ObjectId
    address: Address
    parent: ObjectId | None = Field(
        default=None, description="The object this one belongs to, such as a column's relation. Absent for a system"
    )
    history: tuple[AddressChange, ...] = ()
