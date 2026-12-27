from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field


class ArgumentSchema(BaseModel):
    """
    One node of the JSON schema of the arguments of a tool, with the keys that a plain line reads.
    A node with no keys is the empty schema. It describes nothing.
    """

    model_config = ConfigDict(frozen=True)

    description: str | None = None
    properties: dict[str, "ArgumentSchema"] = {}
    items: "ArgumentSchema | None" = None
    any_of: list["ArgumentSchema"] = Field(default=[], alias="anyOf")
    ref: str | None = Field(default=None, alias="$ref")
    definitions: dict[str, "ArgumentSchema"] = Field(default={}, alias="$defs")

    def follow(self, definitions: Mapping[str, "ArgumentSchema"]) -> "ArgumentSchema":
        """The node that the `$ref` of this node leads to. A description beside the `$ref` replaces that of the node."""
        match self.ref:
            case None:
                return self
            case ref:
                target = definitions[ref.removeprefix("#/$defs/")].follow(definitions)
                return target.model_copy(update={"description": self.description or target.description})
