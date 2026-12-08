"""
The pure validation of an export against the parsed Atlas type definitions, standard and custom. It needs no
Atlas server and no network.
"""

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from agent_skills_mcp.atlas.apache.instances import AttributeValue, Entity, ObjectId, Relationship
from agent_skills_mcp.atlas.apache.typedefs import AttributeDef, Cardinality, TypeRegistry


class FailureKind(StrEnum):
    unknown_type = "unknown type"
    unknown_attribute = "unknown attribute"
    missing_required = "missing required attribute"
    wrong_value = "wrong value"
    too_many_values = "too many values"
    duplicate_name = "qualified name used twice"
    duplicate_guid = "guid used twice"
    wrong_end = "wrong end"
    custom_attribute = "custom attribute beyond the limits of Atlas"


@dataclass(frozen=True, order=True)
class Failure:
    """One validation failure: the element by its qualified name, or a relationship by its type and ends."""

    element: str
    attribute: str
    kind: FailureKind
    detail: str


@dataclass(frozen=True)
class CustomAttributeLimits:
    """
    The checks of `EntityGraphMapper.validateCustomAttributes` with the defaults of `AtlasConfiguration` at tag
    `release-2.5.0`: `atlas.custom.attribute.key.max.length` 50, `atlas.custom.attribute.value.max.length` 500,
    and the key pattern of `CUSTOM_ATTRIBUTE_KEY_REGEX`. Java counts the length of a string in UTF-16 code units.
    """

    key_length: int = 50
    value_length: int = 500
    key_pattern: str = "[⺀-⿕㆐-㆟㐀-䶿一-鿌豈-節a-zA-Z0-9_-]*"

    def problems(self, key: str, value: str) -> list[str]:
        utf16_length = len(value.encode("utf-16-le")) // 2
        return [
            *(
                [f"key longer than {self.key_length} characters"]
                if len(key.encode("utf-16-le")) // 2 > self.key_length
                else []
            ),
            *(
                ["key holds a character other than a letter, a digit, '_' or '-'"]
                if re.fullmatch(self.key_pattern, key) is None
                else []
            ),
            *(
                [f"value of {utf16_length} characters, longer than {self.value_length}"]
                if utf16_length > self.value_length
                else []
            ),
        ]


def fits(type_name: str, value: AttributeValue, registry: TypeRegistry) -> bool:
    """The value is of the Atlas type: a primitive, an enum of the registry, an array or a map of them."""
    if type_name.startswith("array<") and type_name.endswith(">"):
        return isinstance(value, list) and all(fits(type_name[6:-1], item, registry) for item in value)
    if type_name.startswith("map<") and type_name.endswith(">"):
        key_type, _, value_type = type_name[4:-1].partition(",")
        return isinstance(value, dict) and all(
            fits(key_type, key, registry) and fits(value_type, item, registry) for key, item in value.items()
        )
    match type_name:
        case "string":
            return isinstance(value, str)
        case "boolean":
            return isinstance(value, bool)
        case "byte" | "short" | "int" | "long" | "biginteger" | "date":
            return isinstance(value, int) and not isinstance(value, bool)
        case "float" | "double" | "bigdecimal":
            return isinstance(value, int | float) and not isinstance(value, bool)
        case enum if enum in registry.enums:
            return isinstance(value, str) and value in {element.value for element in registry.enums[enum].element_defs}
        case _:
            return False


def attribute_failures(
    element: str, definitions: Mapping[str, AttributeDef], values: Mapping[str, AttributeValue], registry: TypeRegistry
) -> list[Failure]:
    """Required attributes, attributes the type does not define, values of another type, and too many values."""
    failures: list[Failure] = []
    for name, definition in sorted(definitions.items()):
        value = values.get(name)
        if not definition.is_optional and (value is None or value in ("", [], {})):
            failures.append(Failure(element, name, FailureKind.missing_required, f"{definition.type_name} required"))
    for name, value in sorted(values.items()):
        definition = definitions.get(name)
        if definition is None:
            failures.append(Failure(element, name, FailureKind.unknown_attribute, "the type has no such attribute"))
            continue
        if not fits(definition.type_name, value, registry):
            failures.append(Failure(element, name, FailureKind.wrong_value, f"not a {definition.type_name}"))
        if (
            definition.cardinality is not Cardinality.single
            and isinstance(value, list)
            and 0 < definition.values_max_count < len(value)
        ):
            failures.append(
                Failure(
                    element,
                    name,
                    FailureKind.too_many_values,
                    f"{len(value)} values, at most {definition.values_max_count}",
                )
            )
    return failures


def entity_failures(entity: Entity, registry: TypeRegistry, limits: CustomAttributeLimits) -> list[Failure]:
    element = str(entity.attributes.get("qualifiedName", entity.guid))
    if entity.type_name not in registry.entities:
        return [Failure(element, "typeName", FailureKind.unknown_type, entity.type_name)]
    lineage = registry.entity_lineage(entity.type_name)
    classification_failures = [
        Failure(element, "classifications", FailureKind.unknown_type, classification.type_name)
        for classification in entity.classifications
        if classification.type_name not in registry.classifications
        or (
            registry.classifications[classification.type_name].entity_types
            and not set(registry.classifications[classification.type_name].entity_types) & set(lineage)
        )
    ]
    return [
        *attribute_failures(element, registry.entity_attributes(entity.type_name), entity.attributes, registry),
        *(
            Failure(element, f"customAttributes.{key}", FailureKind.custom_attribute, problem)
            for key, value in sorted(entity.custom_attributes.items())
            for problem in limits.problems(key, value)
        ),
        *classification_failures,
    ]


def relationship_failures(
    relationship: Relationship, by_guid: Mapping[str, Entity], registry: TypeRegistry
) -> list[Failure]:
    element = (
        f"{relationship.type_name} {relationship.end1.unique_attributes.get('qualifiedName', relationship.end1.guid)}"
        f" - {relationship.end2.unique_attributes.get('qualifiedName', relationship.end2.guid)}"
    )
    definition = registry.relationships.get(relationship.type_name)
    if definition is None:
        return [Failure(element, "typeName", FailureKind.unknown_type, relationship.type_name)]

    def end_failures(end: ObjectId, attribute: str, wanted: str) -> list[Failure]:
        entity = by_guid.get(end.guid)
        if entity is None:
            return [Failure(element, attribute, FailureKind.wrong_end, f"no entity {end.guid} in the export")]
        if entity.type_name != end.type_name or not registry.is_entity_of(entity.type_name, wanted):
            return [Failure(element, attribute, FailureKind.wrong_end, f"{entity.type_name} is not a {wanted}")]
        return []

    attributes = {attribute.name: attribute for attribute in definition.attribute_defs}
    return [
        *end_failures(relationship.end1, "end1", definition.end_def1.type_name),
        *end_failures(relationship.end2, "end2", definition.end_def2.type_name),
        *attribute_failures(element, attributes, relationship.attributes, registry),
    ]


def single_end_failures(
    relationships: Iterable[Relationship], by_guid: Mapping[str, Entity], registry: TypeRegistry
) -> list[Failure]:
    """An entity holds at most one relationship of a type at an end of cardinality one."""
    held: Counter[tuple[str, str, str]] = Counter()
    for relationship in relationships:
        definition = registry.relationships.get(relationship.type_name)
        if definition is None:
            continue
        for end, end_def in ((relationship.end1, definition.end_def1), (relationship.end2, definition.end_def2)):
            if end_def.cardinality is Cardinality.single:
                held[end.guid, end_def.name, relationship.type_name] += 1
    return [
        Failure(
            str(by_guid[guid].attributes.get("qualifiedName", guid)) if guid in by_guid else guid,
            name,
            FailureKind.too_many_values,
            f"{count} relationships of {type_name}, at most 1",
        )
        for (guid, name, type_name), count in sorted(held.items())
        if count > 1
    ]


def validate(
    entities: Sequence[Entity],
    relationships: Sequence[Relationship],
    registry: TypeRegistry,
    limits: CustomAttributeLimits,
) -> tuple[Failure, ...]:
    """
    Required attributes, unique qualified names and guids, the types at each end of a relationship, the permitted
    number of values, and the limits of Atlas on custom attributes.
    """
    by_guid = {entity.guid: entity for entity in entities}
    names = Counter(str(entity.attributes.get("qualifiedName")) for entity in entities)
    guids = Counter([*(entity.guid for entity in entities), *(relationship.guid for relationship in relationships)])
    return tuple(
        sorted(
            [
                *(failure for entity in entities for failure in entity_failures(entity, registry, limits)),
                *(
                    failure
                    for relationship in relationships
                    for failure in relationship_failures(relationship, by_guid, registry)
                ),
                *single_end_failures(relationships, by_guid, registry),
                *(
                    Failure(name, "qualifiedName", FailureKind.duplicate_name, f"{count} entities")
                    for name, count in names.items()
                    if count > 1
                ),
                *(
                    Failure(guid, "guid", FailureKind.duplicate_guid, f"{count} entities or relationships")
                    for guid, count in guids.items()
                    if count > 1
                ),
            ]
        )
    )
