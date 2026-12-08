"""
The instances of Apache Atlas as an export archive of tag `release-2.5.0` holds them in JSON: `AtlasEntity`,
`AtlasClassification`, `AtlasRelatedObjectId`, `AtlasRelationship`, `AtlasEntity.AtlasEntityWithExtInfo` and
`AtlasExportResult` of `intg/src/main/java/org/apache/atlas/model/`.
"""

from enum import StrEnum

from pydantic import Field

from agent_skills_mcp.atlas.apache.typedefs import AtlasJson

type AttributeValue = bool | int | str | list[str] | list[int] | dict[str, str]
"""The attribute values that the export writes: Atlas primitives, a date as milliseconds, arrays of text or numbers, maps of text."""


class EntityStatus(StrEnum):
    """`AtlasEntity.Status`."""

    active = "ACTIVE"
    deleted = "DELETED"
    purged = "PURGED"


class RelationshipStatus(StrEnum):
    """`AtlasRelationship.Status`."""

    active = "ACTIVE"
    deleted = "DELETED"


class OperationStatus(StrEnum):
    """`AtlasExportResult.OperationStatus`."""

    success = "SUCCESS"
    partial_success = "PARTIAL_SUCCESS"
    in_progress = "INPROGRESS"
    fail = "FAIL"


class ObjectId(AtlasJson):
    """`AtlasObjectId`: an entity by its guid, its type and its unique attributes."""

    guid: str
    type_name: str
    unique_attributes: dict[str, str]


class Struct(AtlasJson):
    """`AtlasStruct`: a type name and attribute values."""

    type_name: str
    attributes: dict[str, AttributeValue] = Field(default_factory=dict)


class RelatedObjectId(ObjectId):
    """`AtlasRelatedObjectId`: the other end of one relationship, as an entity's `relationshipAttributes` holds it."""

    relationship_type: str
    relationship_guid: str
    relationship_status: RelationshipStatus = RelationshipStatus.active
    relationship_attributes: Struct


class Classification(Struct):
    """
    `AtlasClassification`: a classification type on one entity. `propagate` says whether Atlas passes it to the
    entities that the lineage of the entity reaches.
    """

    entity_guid: str
    entity_status: EntityStatus = EntityStatus.active
    propagate: bool


class Entity(Struct):
    """
    `AtlasEntity`. `relationship_attributes` holds each relationship end of the entity under the name of its end:
    one related object for an end of cardinality SINGLE, a list for the others.
    """

    guid: str
    status: EntityStatus = EntityStatus.active
    relationship_attributes: dict[str, RelatedObjectId | list[RelatedObjectId]] = Field(default_factory=dict)
    custom_attributes: dict[str, str] = Field(default_factory=dict)
    classifications: tuple[Classification, ...] = ()


class Relationship(Struct):
    """`AtlasRelationship`: a relationship instance between the entities at its two ends."""

    guid: str
    end1: ObjectId
    end2: ObjectId
    status: RelationshipStatus = RelationshipStatus.active


class EntityWithExtInfo(AtlasJson):
    """`AtlasEntity.AtlasEntityWithExtInfo`: the content of one `<guid>.json` entry of an export archive."""

    entity: Entity
    referred_entities: dict[str, Entity] = Field(default_factory=dict)


class ExportRequest(AtlasJson):
    """`AtlasExportRequest`."""

    items_to_export: tuple[ObjectId, ...] = ()
    options: dict[str, str] = Field(default_factory=dict)


class ExportResult(AtlasJson):
    """`AtlasExportResult`: the content of `atlas-export-info.json`. The export service clears `data` before it writes it."""

    request: ExportRequest
    user_name: str
    time_stamp: int
    change_marker: int
    metrics: dict[str, int]
    operation_status: OperationStatus
    source_cluster_name: str


class TermRelationshipStatus(StrEnum):
    """`AtlasGlossaryTermRelationshipStatus` of the glossary model."""

    draft = "DRAFT"
    active = "ACTIVE"
    deprecated = "DEPRECATED"
    obsolete = "OBSOLETE"
    other = "OTHER"
