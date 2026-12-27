from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field


class Discriminator(BaseModel):
    """
    The `discriminator` of a tagged union. `property_name` is the key that holds the tag of an object.
    `mapping` has the `$ref` of the node of each accepted tag.
    """

    model_config = ConfigDict(frozen=True)

    property_name: str = Field(alias="propertyName")
    mapping: dict[str, str]


class ArgumentSchema(BaseModel):
    """
    One node of the JSON schema of the arguments of a tool, with the keys that a plain line reads.
    A node with no keys is the empty schema. It describes nothing.
    """

    model_config = ConfigDict(frozen=True)

    description: str | None = None
    properties: dict[str, "ArgumentSchema"] = {}
    items: "ArgumentSchema | None" = None
    discriminator: Discriminator | None = None
    ref: str | None = Field(default=None, alias="$ref")
    definitions: dict[str, "ArgumentSchema"] = Field(default={}, alias="$defs")

    def follow(self, by_ref: Mapping[str, "ArgumentSchema"]) -> "ArgumentSchema":
        """
        The node that the `$ref` of this node leads to. `by_ref` has each node of `$defs` under its `$ref`.
        A description beside the `$ref` replaces that of the node.
        """
        match self.ref:
            case None:
                return self
            case ref:
                target = by_ref[ref].follow(by_ref)
                return target.model_copy(update={"description": self.description or target.description})
