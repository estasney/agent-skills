from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class Discriminator(BaseModel):
    """`mapping` has the `$ref` of the node of each tag."""

    model_config = ConfigDict(frozen=True)

    property_name: str = Field(alias="propertyName")
    mapping: dict[str, str]


class ArgumentSchema(BaseModel):
    """The keys of a node of a JSON schema that a plain line reads."""

    model_config = ConfigDict(frozen=True)

    description: str | None = None
    properties: dict[str, "ArgumentSchema"] = {}
    items: "ArgumentSchema | None" = None
    discriminator: Discriminator | None = None
    const: JsonValue = None
    ref: str | None = Field(default=None, alias="$ref")
    definitions: dict[str, "ArgumentSchema"] = Field(default={}, alias="$defs")

    def below(self, part: str | int) -> "ArgumentSchema":
        """The node of one item or of one property. A place that the schema does not describe has an empty node."""
        match part:
            case int():
                return ArgumentSchema() if self.items is None else self.items
            case str():
                return self.properties[part] if part in self.properties else ArgumentSchema()

    def follow(self, by_ref: Mapping[str, "ArgumentSchema"]) -> "ArgumentSchema":
        match self.ref:
            case None:
                return self
            case ref:
                target = by_ref[ref].follow(by_ref)
                return target.model_copy(update={"description": self.description or target.description})
