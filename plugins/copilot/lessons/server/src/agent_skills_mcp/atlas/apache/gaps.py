"""The gap report of an export: what the store lacks for Atlas."""

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import assert_never

from agent_skills_mcp.atlas.apache.custom import CustomEntity, RdbmsEntity, StandardEntity, StandardRelation, TypeName
from agent_skills_mcp.atlas.apache.instances import Entity
from agent_skills_mcp.atlas.apache.mapping import AtlasExport, NotExportedReason, StoredClaim
from agent_skills_mcp.atlas.apache.validate import Failure, FailureKind
from agent_skills_mcp.atlas.claims import UnrecognizedClaim
from agent_skills_mcp.atlas.coverage import CoverageStatus, FailReason, SkipReason
from agent_skills_mcp.atlas.cycles import cycles_of
from agent_skills_mcp.atlas.merges import merge_ends
from agent_skills_mcp.atlas.open_names import OpenNameCount, open_name_counts
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    Authority,
    CategoryDeclaration,
    ClassificationAssignment,
    ClassificationDeclaration,
    CodebaseDeclaration,
    ConceptCategory,
    ConceptDeclaration,
    ConceptGlossary,
    ConceptRelation,
    DatasetDeclaration,
    DatasetIndex,
    Derivation,
    Description,
    FieldDeclaration,
    ForeignKey,
    Formula,
    Gap,
    GlossaryDeclaration,
    KindOfSystem,
    Meaning,
    Name,
    NamespaceDeclaration,
    OpenDeclaration,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PartDeclaration,
    PersonDeclaration,
    PersonRole,
    PrimaryKey,
    ProcessDeclaration,
    RuleDeclaration,
    RuleScope,
    SameAs,
    SystemDeclaration,
    Usage,
)
from agent_skills_mcp.atlas.statements import Relationship as Join


def recommended_attributes(type_name: TypeName) -> tuple[str, ...]:
    """
    The fields that a complete element of the type has and that its Atlas type marks optional, by the attribute
    that holds each.
    """
    match type_name:
        case CustomEntity.system:
            return ("kind", "product", "owner")
        case CustomEntity.codebase | RdbmsEntity.instance:
            return ("owner",)
        case CustomEntity.namespace:
            return ("level",)
        case CustomEntity.dataset | RdbmsEntity.table:
            return ("description", "owner")
        case CustomEntity.field | RdbmsEntity.column:
            return ("data_type", "description")
        case StandardEntity.term:
            return ("shortDescription", "longDescription", "abbreviation", "usage")
        case StandardEntity.glossary:
            return ("shortDescription",)
        case StandardEntity.category:
            return ()
        case CustomEntity.rule | CustomEntity.derivation:
            return ("expression",)
        case CustomEntity.person:
            return ("role",)
        case (
            StandardEntity.process
            | CustomEntity.dataset_join
            | CustomEntity.formula
            | CustomEntity.rule_scope
            | CustomEntity.gap
            | CustomEntity.source
            | CustomEntity.evidence
            | CustomEntity.primary_key
            | CustomEntity.foreign_key
            | CustomEntity.dataset_index
            | CustomEntity.open_element
            | CustomEntity.open_field_value
            | CustomEntity.open_relation
            | RdbmsEntity.database
            | RdbmsEntity.table_index
            | RdbmsEntity.foreign_key
        ):
            return ()
        case (
            StandardEntity.referenceable
            | StandardEntity.asset
            | StandardEntity.dataset
            | StandardEntity.infrastructure
            | StandardEntity.internal
        ):
            raise ValueError(f"the export writes no entity of type {type_name}")
        case _:
            assert_never(type_name)


@dataclass(frozen=True, order=True)
class Lacking:
    """How many elements of one type lack one recommended field."""

    type_name: str
    attribute: str
    lacking: int
    total: int


@dataclass(frozen=True, order=True)
class UnreadPart:
    """A part of a tracked source that its latest read did not read: skipped or failed, with the reason."""

    source: str
    part: str
    status: CoverageStatus
    reason: SkipReason | FailReason


@dataclass(frozen=True)
class GapReport:
    failures: tuple[Failure, ...]
    """Each validation failure but a missing required attribute."""
    missing_required: tuple[Failure, ...]
    """Each missing required field."""
    lacking: tuple[Lacking, ...]
    """Each recommended field with the elements that lack it."""
    assets_without_term: tuple[str, ...]
    """Each dataset, field, table and column without a term."""
    tables_without_primary_key: tuple[str, ...]
    """Each table of a relational system without a primary key."""
    terms_without_asset: tuple[str, ...]
    """Each term without a dataset or field."""
    gaps: tuple[StoredClaim, ...]
    """Each gap statement in force."""
    unread: tuple[UnreadPart, ...]
    """Each part of a tracked source that its latest read did not read."""
    unrecognized: tuple[UnrecognizedClaim, ...]
    """Each claim that this code does not recognize, in claim id order."""
    open_names: tuple[OpenNameCount, ...]
    """Each name of an open form, with the count of its claims in force."""
    cycles: tuple[tuple[str, ...], ...]
    """Each cycle that the derivations in force form, as the keys of its things (`cycles_of`)."""
    home_cycles: tuple[tuple[str, ...], ...]
    """Each chain of homes of open elements that returns to its start, as the keys of its elements."""
    merge_cycles: tuple[tuple[str, ...], ...]
    """Each group of elements that the same-as statements in force lead from each one to each other one."""


@dataclass(frozen=True)
class TraceClaims:
    """The claims in force that say where traces go and where they stop."""

    gaps: tuple[StoredClaim, ...]
    """The claims of gap statements, in claim id order."""
    derivations: tuple[Derivation, ...]


def trace_claims_in_force(claims: Iterable[StoredClaim]) -> TraceClaims:
    """The claims of gap statements in force, in claim id order, and the derivations in force."""
    found: list[StoredClaim] = []
    derivations: list[Derivation] = []
    for stored in claims:
        if not stored.state.in_force:
            continue
        match stored.claim.statement:
            case Gap():
                found.append(stored)
            case Derivation() as derivation:
                derivations.append(derivation)
            case (
                SystemDeclaration()
                | CodebaseDeclaration()
                | NamespaceDeclaration()
                | DatasetDeclaration()
                | FieldDeclaration()
                | ProcessDeclaration()
                | ConceptDeclaration()
                | RuleDeclaration()
                | GlossaryDeclaration()
                | CategoryDeclaration()
                | ClassificationDeclaration()
                | KindOfSystem()
                | Owner()
                | PersonDeclaration()
                | PersonRole()
                | Authority()
                | PrimaryKey()
                | ForeignKey()
                | DatasetIndex()
                | ClassificationAssignment()
                | Name()
                | Description()
                | Access()
                | Meaning()
                | ConceptRelation()
                | ConceptGlossary()
                | ConceptCategory()
                | Abbreviation()
                | Usage()
                | Join()
                | RuleScope()
                | Formula()
                | OpenDeclaration()
                | PartDeclaration()
                | OpenFieldValue()
                | OpenRelation()
                | SameAs()
            ):
                pass
            case _:
                assert_never(stored.claim.statement)
    return TraceClaims(tuple(sorted(found, key=lambda stored: stored.claim.id)), tuple(derivations))


def lacking_counts(entities: Iterable[Entity]) -> list[Lacking]:
    """
    The export writes entities of its own types only, so each type name is one of them. A field that an entity
    holds as a custom attribute, such as another kind of a system, is not lacking.
    """
    types: dict[str, TypeName] = {str(member): member for member in (*StandardEntity, *CustomEntity, *RdbmsEntity)}
    totals: Counter[TypeName] = Counter()
    lacking: Counter[tuple[TypeName, str]] = Counter()
    for entity in entities:
        type_name = types[entity.type_name]
        totals[type_name] += 1
        for attribute in recommended_attributes(type_name):
            if entity.attributes.get(attribute) in (None, "") and attribute not in entity.custom_attributes:
                lacking[type_name, attribute] += 1
    return sorted(
        Lacking(type_name, attribute, lacking[type_name, attribute], total)
        for type_name, total in totals.items()
        for attribute in recommended_attributes(type_name)
        if lacking[type_name, attribute]
    )


def gap_report(
    export: AtlasExport,
    failures: Iterable[Failure],
    claims: Sequence[StoredClaim],
    unread: Iterable[UnreadPart],
    unrecognized: Iterable[UnrecognizedClaim],
) -> GapReport:
    listed = sorted(failures)
    # The export lists each same-as statement in force that joined with the reason merged.
    joined = {entry.claim for entry in export.not_exported if entry.reason is NotExportedReason.merged}
    assigned = [
        relationship
        for relationship in export.relationships
        if relationship.type_name == StandardRelation.semantic_assignment
    ]
    with_term = {relationship.end2.guid for relationship in assigned}
    with_asset = {relationship.end1.guid for relationship in assigned}
    traced = trace_claims_in_force(claims)
    return GapReport(
        failures=tuple(failure for failure in listed if failure.kind is not FailureKind.missing_required),
        missing_required=tuple(failure for failure in listed if failure.kind is FailureKind.missing_required),
        lacking=tuple(lacking_counts(export.entities)),
        assets_without_term=tuple(
            sorted(
                str(entity.attributes["qualifiedName"])
                for entity in export.entities
                if entity.type_name in {CustomEntity.dataset, CustomEntity.field, RdbmsEntity.table, RdbmsEntity.column}
                and entity.guid not in with_term
            )
        ),
        tables_without_primary_key=tuple(
            sorted(
                str(entity.attributes["qualifiedName"])
                for entity in export.entities
                if entity.type_name == RdbmsEntity.table and "primary_key" not in entity.custom_attributes
            )
        ),
        terms_without_asset=tuple(
            sorted(
                str(entity.attributes["qualifiedName"])
                for entity in export.entities
                if entity.type_name == StandardEntity.term and entity.guid not in with_asset
            )
        ),
        gaps=traced.gaps,
        unread=tuple(sorted(set(unread))),
        unrecognized=tuple(sorted(unrecognized, key=lambda claim: claim.id)),
        open_names=tuple(
            sorted(open_name_counts(stored.claim.statement for stored in claims if stored.state.in_force))
        ),
        cycles=tuple(
            cycles_of((key_of(derivation.source), key_of(derivation.target)) for derivation in traced.derivations)
        ),
        home_cycles=export.home_cycles,
        merge_cycles=tuple(
            cycles_of(
                (key_of(ends[0]), key_of(ends[1]))
                for stored in claims
                if stored.claim.id in joined and (ends := merge_ends(stored.claim.statement)) is not None
            )
        ),
    )
