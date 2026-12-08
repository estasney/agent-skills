"""
The type definitions of Apache Atlas, as `intg/src/main/java/org/apache/atlas/model/typedef/` of tag
`release-2.5.0` writes them in JSON, and the model files of that release that the export validates against.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from importlib.resources import files
from typing import Self

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class AtlasJson(BaseModel):
    """A value as Atlas writes it in JSON: camel-case names, no null members."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
        frozen=True,
        extra="ignore",
    )


class Cardinality(StrEnum):
    """`AtlasStructDef.AtlasAttributeDef.Cardinality`."""

    single = "SINGLE"
    list_of = "LIST"
    set_of = "SET"


class RelationshipCategory(StrEnum):
    association = "ASSOCIATION"
    aggregation = "AGGREGATION"
    composition = "COMPOSITION"


class PropagateTags(StrEnum):
    none = "NONE"
    one_to_two = "ONE_TO_TWO"
    two_to_one = "TWO_TO_ONE"
    both = "BOTH"


class AttributeDef(AtlasJson):
    """
    One attribute of a struct, classification, entity or relationship type. A count of -1 is not set, as in
    `AtlasAttributeDef.COUNT_NOT_SET`.
    """

    name: str
    type_name: str
    is_optional: bool = False
    cardinality: Cardinality = Cardinality.single
    values_min_count: int = -1
    values_max_count: int = -1
    is_unique: bool = False
    is_indexable: bool = False
    description: str | None = None


class EnumElementDef(AtlasJson):
    value: str
    ordinal: int | None = None
    description: str | None = None


class TypeDef(AtlasJson):
    name: str
    description: str | None = None
    service_type: str | None = None
    type_version: str | None = None
    options: dict[str, str] | None = None


class EnumDef(TypeDef):
    element_defs: tuple[EnumElementDef, ...]
    default_value: str | None = None


class StructDef(TypeDef):
    attribute_defs: tuple[AttributeDef, ...] = ()


class ClassificationDef(StructDef):
    super_types: tuple[str, ...] = ()
    entity_types: tuple[str, ...] = ()


class EntityDef(StructDef):
    super_types: tuple[str, ...] = ()


class RelationshipEndDef(AtlasJson):
    """
    One end of a relationship type. `name` is the attribute that an entity of `type_name` at this end gets, and
    `cardinality` is how many relationships of the type it can hold there.
    """

    type_name: str = Field(validation_alias="type", serialization_alias="type")
    name: str
    is_container: bool = False
    cardinality: Cardinality = Cardinality.single
    is_legacy_attribute: bool = False
    description: str | None = None


class RelationshipDef(StructDef):
    relationship_category: RelationshipCategory
    propagate_tags: PropagateTags = PropagateTags.none
    end_def1: RelationshipEndDef
    end_def2: RelationshipEndDef
    relationship_label: str | None = None


class Primitive(StrEnum):
    """The primitive types of `AtlasBaseTypeDef`."""

    boolean = "boolean"
    byte = "byte"
    short = "short"
    int = "int"
    long = "long"
    float = "float"
    double = "double"
    biginteger = "biginteger"
    bigdecimal = "bigdecimal"
    string = "string"
    date = "date"


@dataclass(frozen=True)
class EnumType:
    name: str
    values: frozenset[str]


@dataclass(frozen=True)
class ArrayType:
    element: "AtlasType"


@dataclass(frozen=True)
class MapType:
    key: "AtlasType"
    value: "AtlasType"


@dataclass(frozen=True)
class Unchecked:
    """A struct or an entity reference: the validator does not check its value."""

    name: str


type AtlasType = Primitive | EnumType | ArrayType | MapType | Unchecked
"""What the type name of an attribute denotes, parsed once with the type definitions."""


class TypesDef(AtlasJson):
    """`AtlasTypesDef`: the content of a model file and of the type definition file of an export archive."""

    enum_defs: tuple[EnumDef, ...] = ()
    struct_defs: tuple[StructDef, ...] = ()
    classification_defs: tuple[ClassificationDef, ...] = ()
    entity_defs: tuple[EntityDef, ...] = ()
    relationship_defs: tuple[RelationshipDef, ...] = ()


def parse_type(name: str, enums: Mapping[str, EnumDef], referenced: frozenset[str]) -> AtlasType:
    """
    Parse an attribute's type name: `array<element>`, `map<key,value>`, a primitive, an enum, or a struct or
    entity type of the definitions. Refuses any other name.
    """
    if name.startswith("array<") and name.endswith(">"):
        return ArrayType(parse_type(name.removeprefix("array<").removesuffix(">"), enums, referenced))
    if name.startswith("map<") and name.endswith(">"):
        key, _, value = name.removeprefix("map<").removesuffix(">").partition(",")
        return MapType(parse_type(key, enums, referenced), parse_type(value, enums, referenced))
    if name in Primitive:
        return Primitive(name)
    if name in enums:
        return EnumType(name, frozenset(element.value for element in enums[name].element_defs))
    if name in referenced:
        return Unchecked(name)
    raise ValueError(f"an attribute uses the type {name}, which no definition defines")


@dataclass(frozen=True)
class TypeRegistry:
    """Each type definition by name, as Atlas resolves the names of one set of model files."""

    enums: Mapping[str, EnumDef]
    structs: Mapping[str, StructDef]
    classifications: Mapping[str, ClassificationDef]
    entities: Mapping[str, EntityDef]
    relationships: Mapping[str, RelationshipDef]
    attribute_types: Mapping[str, AtlasType]
    """The parsed type of each type name that an attribute of a definition uses."""

    @classmethod
    def of(cls, typesdefs: Iterable[TypesDef]) -> Self:
        """Refuses two definitions of one name."""
        listed = list(typesdefs)
        names = [
            definition.name
            for typesdef in listed
            for definition in (
                *typesdef.enum_defs,
                *typesdef.struct_defs,
                *typesdef.classification_defs,
                *typesdef.entity_defs,
                *typesdef.relationship_defs,
            )
        ]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise ValueError(f"types defined twice: {', '.join(repeated)}")
        enums = {definition.name: definition for typesdef in listed for definition in typesdef.enum_defs}
        referenced = frozenset(names) - frozenset(enums)
        used = {
            attribute.type_name
            for typesdef in listed
            for definition in (
                *typesdef.struct_defs,
                *typesdef.classification_defs,
                *typesdef.entity_defs,
                *typesdef.relationship_defs,
            )
            for attribute in definition.attribute_defs
        }
        return cls(
            enums=enums,
            structs={definition.name: definition for typesdef in listed for definition in typesdef.struct_defs},
            classifications={
                definition.name: definition for typesdef in listed for definition in typesdef.classification_defs
            },
            entities={definition.name: definition for typesdef in listed for definition in typesdef.entity_defs},
            relationships={
                definition.name: definition for typesdef in listed for definition in typesdef.relationship_defs
            },
            attribute_types={name: parse_type(name, enums, referenced) for name in sorted(used)},
        )

    def entity_lineage(self, type_name: str) -> tuple[str, ...]:
        """The entity type and each of its super types, nearest first, each once."""
        lineage: list[str] = []
        waiting = [type_name]
        while waiting:
            name = waiting.pop(0)
            if name in lineage or name not in self.entities:
                continue
            lineage.append(name)
            waiting.extend(self.entities[name].super_types)
        return tuple(lineage)

    def entity_attributes(self, type_name: str) -> dict[str, AttributeDef]:
        """The attributes of the entity type, its own and those of its super types."""
        return {
            attribute.name: attribute
            for name in reversed(self.entity_lineage(type_name))
            for attribute in self.entities[name].attribute_defs
        }


@dataclass(frozen=True)
class AtlasRelease:
    """
    The Apache Atlas release that the export targets. Its model files are copied unchanged from
    `addons/models/` of the release tag into the `models` folder beside this module, with the license and notice
    of Apache Atlas.
    """

    version: str = "2.5.0"
    tag: str = "release-2.5.0"
    model_files: tuple[str, ...] = (
        "0000-Area0/0010-base_model.json",
        "0000-Area0/0011-glossary_model.json",
        "2000-RDBMS/2010-rdbms_model.json",
    )

    def standard_types(self) -> tuple[TypesDef, ...]:
        """Read and parse the packaged model files."""
        folder = files("agent_skills_mcp.atlas.apache").joinpath("models")
        return tuple(
            TypesDef.model_validate_json(folder.joinpath(*path.split("/")).read_text(encoding="utf-8"))
            for path in self.model_files
        )
