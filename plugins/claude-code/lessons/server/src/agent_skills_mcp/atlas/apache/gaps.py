"""The gap report of an export: what the store lacks for Atlas."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from agent_skills_mcp.atlas.apache.custom import CustomEntity, StandardEntity, StandardRelation
from agent_skills_mcp.atlas.apache.instances import Entity
from agent_skills_mcp.atlas.apache.mapping import AtlasExport, StoredClaim
from agent_skills_mcp.atlas.apache.validate import Failure, FailureKind
from agent_skills_mcp.atlas.statements import Gap


def recommended_attributes(type_name: str) -> tuple[str, ...]:
    """
    The fields that a complete element of the type has and that its Atlas type marks optional, by the attribute
    that holds each.
    """
    match type_name:
        case CustomEntity.system | CustomEntity.codebase:
            return ("owner",)
        case CustomEntity.namespace:
            return ("level",)
        case CustomEntity.dataset:
            return ("description", "owner")
        case CustomEntity.field:
            return ("data_type", "description")
        case StandardEntity.term:
            return ("shortDescription", "longDescription", "abbreviation", "usage")
        case StandardEntity.glossary:
            return ("shortDescription",)
        case CustomEntity.rule:
            return ("expression",)
        case CustomEntity.derivation:
            return ("expression",)
        case _:
            return ()


@dataclass(frozen=True, order=True)
class Lacking:
    """How many elements of one type lack one recommended field."""

    type_name: str
    attribute: str
    lacking: int
    total: int


@dataclass(frozen=True)
class GapReport:
    failures: tuple[Failure, ...]
    """Item 1: each validation failure but a missing required attribute."""
    missing_required: tuple[Failure, ...]
    """Item 2: each missing required field."""
    lacking: tuple[Lacking, ...]
    """Item 3: each recommended field with the elements that lack it."""
    assets_without_term: tuple[str, ...]
    """Item 4: each dataset and field without a term."""
    terms_without_asset: tuple[str, ...]
    """Item 4: each term without a dataset or field."""
    gaps: tuple[StoredClaim, ...]
    """Item 6: each gap statement in force."""


def lacking_counts(entities: Iterable[Entity]) -> list[Lacking]:
    totals: Counter[str] = Counter()
    lacking: Counter[tuple[str, str]] = Counter()
    for entity in entities:
        totals[entity.type_name] += 1
        for attribute in recommended_attributes(entity.type_name):
            if entity.attributes.get(attribute) in (None, ""):
                lacking[entity.type_name, attribute] += 1
    return sorted(
        Lacking(type_name, attribute, lacking[type_name, attribute], total)
        for type_name, total in totals.items()
        for attribute in recommended_attributes(type_name)
        if lacking[type_name, attribute]
    )


def gap_report(export: AtlasExport, failures: Iterable[Failure], claims: Iterable[StoredClaim]) -> GapReport:
    listed = sorted(failures)
    assigned = [
        relationship
        for relationship in export.relationships
        if relationship.type_name == StandardRelation.semantic_assignment
    ]
    with_term = {relationship.end2.guid for relationship in assigned}
    with_asset = {relationship.end1.guid for relationship in assigned}
    return GapReport(
        failures=tuple(failure for failure in listed if failure.kind is not FailureKind.missing_required),
        missing_required=tuple(failure for failure in listed if failure.kind is FailureKind.missing_required),
        lacking=tuple(lacking_counts(export.entities)),
        assets_without_term=tuple(
            sorted(
                str(entity.attributes["qualifiedName"])
                for entity in export.entities
                if entity.type_name in {CustomEntity.dataset, CustomEntity.field} and entity.guid not in with_term
            )
        ),
        terms_without_asset=tuple(
            sorted(
                str(entity.attributes["qualifiedName"])
                for entity in export.entities
                if entity.type_name == StandardEntity.term and entity.guid not in with_asset
            )
        ),
        gaps=tuple(
            sorted(
                (stored for stored in claims if isinstance(stored.claim.statement, Gap) and stored.state.in_force),
                key=lambda stored: stored.claim.id,
            )
        ),
    )
