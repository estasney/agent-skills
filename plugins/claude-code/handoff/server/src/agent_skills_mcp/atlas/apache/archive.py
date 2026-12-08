"""
The bytes of an Atlas export archive, as `ZipSink` of tag `release-2.5.0` lays it out: `atlas-export-info.json`,
`atlas-export-order.json`, `atlas-typesdef.json`, and `<guid>.json` with one entity with its ext info each.
"""

import io
import json
import zipfile
from collections import defaultdict
from collections.abc import Sequence
from typing import assert_never

from pydantic import BaseModel

from agent_skills_mcp.atlas.apache.instances import Entity, EntityWithExtInfo, RelatedObjectId, Relationship, Struct
from agent_skills_mcp.atlas.apache.mapping import AtlasExport
from agent_skills_mcp.atlas.apache.typedefs import Cardinality, TypeRegistry


def json_bytes(value: BaseModel | list[str]) -> bytes:
    """Atlas omits null members. Sorted keys and no spaces make the bytes depend on the content only."""
    match value:
        case BaseModel():
            dumped: object = value.model_dump(mode="json", exclude_none=True)
        case list():
            dumped = value
        case _:
            assert_never(value)
    return json.dumps(dumped, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def with_relationships(
    entities: Sequence[Entity], relationships: Sequence[Relationship], registry: TypeRegistry
) -> list[Entity]:
    """
    Each relationship goes into the relationship attributes of the end that comes later in the entity order, under
    the name of that end, so that the import has created the other end first. An end of cardinality one holds one
    related object, unless validation found more.
    """
    position = {entity.guid: place for place, entity in enumerate(entities)}
    held: defaultdict[str, defaultdict[str, list[RelatedObjectId]]] = defaultdict(lambda: defaultdict(list))
    single: set[tuple[str, str]] = set()
    for relationship in relationships:
        definition = registry.relationships.get(relationship.type_name)
        first, second = position.get(relationship.end1.guid), position.get(relationship.end2.guid)
        if definition is None or first is None or second is None:
            raise ValueError(
                f"relationship {relationship.guid} of type {relationship.type_name} between "
                f"{relationship.end1.guid} and {relationship.end2.guid} has an unknown type or an end that is "
                "not an entity of the export"
            )
        later_is_end1 = first > second
        holder, other, end = (
            (relationship.end1, relationship.end2, definition.end_def1)
            if later_is_end1
            else (relationship.end2, relationship.end1, definition.end_def2)
        )
        held[holder.guid][end.name].append(
            RelatedObjectId(
                guid=other.guid,
                type_name=other.type_name,
                unique_attributes=other.unique_attributes,
                relationship_type=relationship.type_name,
                relationship_guid=relationship.guid,
                relationship_status=relationship.status,
                relationship_attributes=Struct(type_name=relationship.type_name, attributes=relationship.attributes),
            )
        )
        if end.cardinality is Cardinality.single:
            single.add((holder.guid, end.name))
    return [
        entity.model_copy(
            update={
                "relationship_attributes": {
                    name: related[0] if (entity.guid, name) in single and len(related) == 1 else related
                    for name, related in sorted(held[entity.guid].items())
                }
            }
        )
        for entity in entities
    ]


def archive_bytes(export: AtlasExport, registry: TypeRegistry) -> bytes:
    """
    The archive: entries in sorted order, each with one fixed time and stored without compression, so one export
    gives the same bytes on every machine. Deflated bytes differ between builds of zlib.
    """
    entities = with_relationships(export.entities, export.relationships, registry)
    entries = {
        "atlas-export-info.json": json_bytes(export.info),
        "atlas-export-order.json": json_bytes([entity.guid for entity in entities]),
        "atlas-typesdef.json": json_bytes(export.types),
        **{f"{entity.guid}.json": json_bytes(EntityWithExtInfo(entity=entity)) for entity in entities},
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3
            info.external_attr = 0o644 << 16
            archive.writestr(info, entries[name])
    return buffer.getvalue()
