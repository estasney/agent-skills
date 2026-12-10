"""
The pure mapping of the store's records to Apache Atlas entities and relationships. It reads nothing and writes
nothing: the shell passes a snapshot of the store in and writes the result out.
"""

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Literal, assert_never
from uuid import NAMESPACE_URL, uuid5

from agent_skills_mcp.atlas.apache.custom import (
    CustomEntity,
    CustomRelation,
    RdbmsEntity,
    RdbmsRelation,
    RelationName,
    StandardEntity,
    StandardRelation,
    TypeName,
    classification_def,
    classification_type_name,
    custom_types,
)
from agent_skills_mcp.atlas.apache.instances import (
    AttributeValue,
    Classification,
    Entity,
    ExportRequest,
    ExportResult,
    ObjectId,
    OperationStatus,
    Relationship,
    TermRelationshipStatus,
)
from agent_skills_mcp.atlas.apache.typedefs import AtlasRelease, TypesDef
from agent_skills_mcp.atlas.base import AtlasRecord, ClaimId, OtherName
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Inference,
    Passage,
    Person,
    Rejected,
    Report,
    Script,
    State,
    StoredVerdict,
    UnrecognizedClaim,
    UnrecognizedVerdict,
    Upheld,
)
from agent_skills_mcp.atlas.cycles import cycles_of
from agent_skills_mcp.atlas.glossary import returns_to
from agent_skills_mcp.atlas.merges import (
    Blocked,
    MergeBlock,
    Merges,
    RejectedMerge,
    Undeclared,
    merge_ends,
    merges_among,
)
from agent_skills_mcp.atlas.precedence import (
    FieldChoice,
    Precedence,
    SingleValuedField,
    Step,
    in_field_order,
    single_valued_fields,
)
from agent_skills_mcp.atlas.refs import (
    AnyRef,
    CategoryRef,
    ClassificationRef,
    CodebaseRef,
    ConceptRef,
    DatasetRef,
    FieldRef,
    GlossaryRef,
    NamedRef,
    NamespaceRef,
    OpenRef,
    PartRef,
    PersonRef,
    ProcessRef,
    Ref,
    RuleRef,
    SystemRef,
    container_of,
    escaped_name,
    key_of,
    name_of,
)
from agent_skills_mcp.atlas.sources import (
    DocumentRevision,
    SourceOrder,
    StoredDocument,
    standings,
)
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    AccessMode,
    AnyStatement,
    Authority,
    CategoryDeclaration,
    Cause,
    ClassificationAssignment,
    ClassificationDeclaration,
    CodebaseDeclaration,
    ConceptCategory,
    ConceptDeclaration,
    ConceptGlossary,
    ConceptRelation,
    ConceptRelationKind,
    DatasetDeclaration,
    DatasetIndex,
    Declaration,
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
    NameKeptDeclaration,
    NamespaceDeclaration,
    OpenDeclaration,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PersonDeclaration,
    PersonRole,
    PrimaryKey,
    ProcessDeclaration,
    RuleDeclaration,
    RuleScope,
    SameAs,
    SystemDeclaration,
    SystemKind,
    Transformation,
    Usage,
    comparison_key,
    declared_by,
    declared_name,
    mentioned_by,
)
from agent_skills_mcp.atlas.statements import Relationship as Join
from agent_skills_mcp.atlas.support import CitedInference, CitedPassage, CitedReport, HeldClaim, Support, supports_of


@dataclass(frozen=True)
class StoredClaim:
    """A claim as the store holds it: its state, its project and its verdicts in the order they were recorded."""

    claim: Claim
    state: State
    project: str
    verdicts: tuple[StoredVerdict, ...]


@dataclass(frozen=True)
class StoreSnapshot:
    """What the export reads from the store, in one reader transaction."""

    claims: tuple[StoredClaim, ...]
    documents: tuple[StoredDocument, ...]
    default_glossaries: Mapping[str, GlossaryRef]
    """By project id, the default glossary of the project. A fact of the project: it needs no claim."""
    latest: datetime | None
    """The time of the latest claim, verdict or reading. None for an empty store."""
    speakers: Mapping[str, str]
    """The speaker rows: by claim id, the person key of the person who says its passage."""
    unrecognized: tuple[UnrecognizedClaim, ...]
    """The claims that this code does not recognize."""


class NotExportedReason(StrEnum):
    """The closed list of reasons that apply to the store today."""

    rejected = "rejected"
    merged = "merged"
    conflict = "conflict"
    container_not_in_force = "container not in force"
    unrecognized = "unrecognized"
    part = "part of a codebase"


@dataclass(frozen=True)
class NotExported:
    """A claim that is not exported for a reason other than a conflict."""

    claim: ClaimId
    kind: str
    reason: Literal[
        NotExportedReason.rejected,
        NotExportedReason.merged,
        NotExportedReason.container_not_in_force,
        NotExportedReason.part,
    ]
    missing: tuple[str, ...] = ()
    """For a container not in force, the key of each thing that the statement needs and the export lacks."""


@dataclass(frozen=True)
class NotRecognized:
    """A claim that this code does not recognize, with its kind name and its stored record as written."""

    claim: str
    kind: str
    record: str
    reason: Literal[NotExportedReason.unrecognized] = NotExportedReason.unrecognized


@dataclass(frozen=True)
class Chosen:
    """The single-value choice selected another claim for the field, at the step that decided between the two."""

    selected: ClaimId
    step: Step


@dataclass(frozen=True)
class Superseded:
    """The standing claim, the selected one, gives the person another role or authority (`FieldChoice.latest`)."""

    selected: ClaimId


@dataclass(frozen=True)
class ParentCycle:
    """The category declaration closes a parent cycle. No claim of the cycle is selected."""


@dataclass(frozen=True)
class OtherGlossary:
    """The concept category places the term in a category of another glossary than `glossary`, that of the term."""

    glossary: str


@dataclass(frozen=True)
class MergeWithoutEffect:
    """A same-as statement in force that joins nothing, with why: the elements that it names stay apart."""

    why: MergeBlock


type ConflictCause = Chosen | Superseded | ParentCycle | OtherGlossary | MergeWithoutEffect


@dataclass(frozen=True)
class InConflict:
    """A claim that is not exported because of a conflict, with what decided it."""

    claim: ClaimId
    kind: str
    cause: ConflictCause
    reason: Literal[NotExportedReason.conflict] = NotExportedReason.conflict


@dataclass(frozen=True)
class AtlasExport:
    """
    The export of one store. `entities` are in creation order, without relationship attributes: the archive puts
    each relationship on its later end. Each claim is in `exported` or in `not_exported`.
    """

    entities: tuple[Entity, ...]
    relationships: tuple[Relationship, ...]
    exported: tuple[ClaimId, ...]
    not_exported: tuple[NotExported | InConflict | NotRecognized, ...]
    home_cycles: tuple[tuple[str, ...], ...]
    """Each group of open elements whose selected homes lead from each one to each other one (`home_cycles`)."""
    info: ExportResult
    types: TypesDef


@dataclass(frozen=True, order=True)
class Node:
    """An entity of the export, by its type and qualified name."""

    type_name: TypeName
    qualified_name: str


@dataclass(frozen=True, order=True)
class Link:
    """
    A relationship of the export. `positions` are the places of a field in one side of a join or in the list of a
    key or an index, part of its identity; empty for every other relationship. `kind` is the kind name of a generic
    term relation, part of its identity and of its identifier; None for every other relationship.
    """

    type_name: RelationName
    end1: Node
    end2: Node
    positions: tuple[int, ...] = ()
    kind: str | None = None


@dataclass(frozen=True, order=True)
class Tag:
    """A classification on an entity, by the type name of the classification."""

    node: Node
    classification: str


@dataclass(frozen=True, order=True)
class Definition:
    """The classification type definition of a declared classification, by its type name."""

    type_name: str


@dataclass(frozen=True)
class Custom:
    """A text value that the entity keeps in its custom attributes, because its Atlas type has no attribute for it."""

    text: str


type SlotValue = str | bool | Link | Custom
type Target = Node | Link | Tag | Definition
type SlotValues = tuple[tuple[str, SlotValue | None], ...]


@dataclass(frozen=True)
class Slot:
    """
    The single-valued fields that one claim gives one entity, relationship, classification or classification type
    definition. A text or boolean value is an attribute, a custom value a custom attribute, and a link value a
    relationship end of cardinality one, named by the attribute. None leaves the field to another claim.
    """

    target: Target
    values: SlotValues


@dataclass(frozen=True)
class NodeSpec:
    """An entity that a claim states, with the attributes and custom attributes that its statement fixes."""

    node: Node
    attributes: tuple[tuple[str, str], ...] = ()
    custom: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Shape:
    """What one claim adds to the export. `sets` are attributes that the claim gives entities that others state."""

    nodes: tuple[NodeSpec, ...] = ()
    links: tuple[Link, ...] = ()
    slots: tuple[Slot, ...] = ()
    names: tuple[tuple[Node, str], ...] = ()
    supports: tuple[Node, ...] = ()
    sets: tuple[tuple[Node, str, bool], ...] = ()


@dataclass(frozen=True)
class Candidate:
    """A claim that is not rejected, with its support."""

    stored: StoredClaim
    support: Support


def in_slot_order[T](competing: Sequence[tuple[Candidate, T]]) -> tuple[SingleValuedField, list[tuple[Candidate, T]]]:
    """
    The single-valued field that the claims of one slot give a value, and the claims in the order of that field,
    by the one function that the lookup also uses.
    """
    fields = single_valued_fields(competing[0][0].stored.claim.statement)
    if not fields:
        raise ValueError(f"the claim {competing[0][0].stored.claim.id} gives no single-valued field a value")
    # Every field of one statement has the same source order and choice, so any of them orders the slot.
    field = fields[0]
    by_claim = {candidate.stored.claim.id: (candidate, value) for candidate, value in competing}
    ordered = in_field_order((candidate.support for candidate, _ in competing), field)
    return field, [by_claim[support.claim.id] for support in ordered]


def export_guid(*names: str) -> str:
    """A version 5 UUID of the names, one per line, in the export's fixed namespace."""
    return str(uuid5(uuid5(NAMESPACE_URL, "urn:agent-skills:data-atlas:apache-atlas-export"), "\n".join(names)))


def short_digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


def kept_key(ref: AnyRef, kept: Mapping[str, NamedRef]) -> str:
    """The key of the thing, or of its kept element when it is merged."""
    key = key_of(ref)
    return key_of(kept[key]) if key in kept else key


@dataclass(frozen=True)
class Placement:
    """
    What decides how a thing maps: the keys of the things in the export, the systems whose selected kind is
    relational database, the foreign keys whose selected constraint name is given, and by dataset key the fields in
    the export, in key order.
    """

    present: frozenset[str]
    relational: frozenset[str]
    named_foreign_keys: frozenset[str]
    fields: Mapping[str, tuple[FieldRef, ...]]
    kept: Mapping[str, NamedRef]
    """By the key of a merged element, its kept element: each statement about it maps onto the kept element."""

    def in_relational(self, ref: SystemRef | NamespaceRef | DatasetRef | FieldRef) -> bool:
        return key_of(SystemRef(kind="system", system=ref.system)) in self.relational

    def type_of(self, ref: NamedRef) -> TypeName:
        """
        The Atlas type of a declared thing. A system of kind relational database, its first namespace level, its
        datasets and their fields take the relational types. Every other thing takes a custom or standard type.
        """
        match ref:
            case SystemRef():
                return RdbmsEntity.instance if self.in_relational(ref) else CustomEntity.system
            case NamespaceRef(path=(_,)) if self.in_relational(ref):
                return RdbmsEntity.database
            case NamespaceRef():
                return CustomEntity.namespace
            case DatasetRef():
                return RdbmsEntity.table if self.in_relational(ref) else CustomEntity.dataset
            case FieldRef():
                return RdbmsEntity.column if self.in_relational(ref) else CustomEntity.field
            case CodebaseRef():
                return CustomEntity.codebase
            case ProcessRef():
                return StandardEntity.process
            case ConceptRef():
                return StandardEntity.term
            case RuleRef():
                return CustomEntity.rule
            case GlossaryRef():
                return StandardEntity.glossary
            case CategoryRef():
                return StandardEntity.category
            case PersonRef():
                return CustomEntity.person
            case OpenRef():
                return CustomEntity.open_element
            case PartRef():
                raise ValueError("a part of a codebase is not exported")
            case _:
                assert_never(ref)

    def key(self, ref: AnyRef) -> str:
        """The key of the thing, or of its kept element when it is merged."""
        return kept_key(ref, self.kept)

    def node(self, ref: NamedRef) -> Node:
        """The entity of the thing, or of its kept element when it is merged."""
        held = self.kept.get(key_of(ref), ref)
        return Node(self.type_of(held), key_of(held))


def described_attribute(ref: NamedRef) -> str:
    """The attribute that a description statement writes: a declaration owns `longDescription` and `description`."""
    match ref:
        case ConceptRef() | GlossaryRef() | CategoryRef():
            return "shortDescription"
        case RuleRef():
            return "userDescription"
        case (
            SystemRef()
            | CodebaseRef()
            | NamespaceRef()
            | DatasetRef()
            | FieldRef()
            | ProcessRef()
            | PersonRef()
            | OpenRef()
        ):
            return "description"
        case PartRef():
            raise ValueError("a part of a codebase is not exported")
        case _:
            assert_never(ref)


def creation_tier(type_name: TypeName) -> int:
    """Containers and the things that a relationship points at come first in the entity order."""
    match type_name:
        case StandardEntity.glossary:
            return 0
        case StandardEntity.category:
            return 1
        case StandardEntity.term:
            return 2
        case CustomEntity.system | CustomEntity.codebase | CustomEntity.person | RdbmsEntity.instance:
            return 3
        case CustomEntity.namespace | RdbmsEntity.database:
            return 4
        case CustomEntity.dataset | RdbmsEntity.table:
            return 5
        case CustomEntity.field | RdbmsEntity.column:
            return 6
        case CustomEntity.rule | CustomEntity.open_element:
            return 7
        case StandardEntity.process:
            return 8
        case CustomEntity.derivation:
            return 9
        case (
            CustomEntity.dataset_join
            | CustomEntity.formula
            | CustomEntity.rule_scope
            | CustomEntity.gap
            | CustomEntity.primary_key
            | CustomEntity.foreign_key
            | CustomEntity.dataset_index
            | CustomEntity.open_field_value
            | CustomEntity.open_relation
            | RdbmsEntity.table_index
            | RdbmsEntity.foreign_key
        ):
            return 10
        case CustomEntity.source:
            return 11
        case CustomEntity.evidence:
            return 12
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


def term_relation_status(state: State) -> TermRelationshipStatus:
    """Upheld is active, stale is obsolete, unverified and contested are draft."""
    match state:
        case State.upheld:
            return TermRelationshipStatus.active
        case State.unverified | State.contested:
            return TermRelationshipStatus.draft
        case State.stale:
            return TermRelationshipStatus.obsolete
        case State.rejected:
            raise ValueError("a rejected claim is not exported")
        case _:
            assert_never(state)


def producer_role(claim: Claim) -> str:
    """A producer by role, never by a person's name."""
    match claim.producer:
        case Script(name=name):
            return f"script {name}"
        case Agent(name=name):
            return f"agent {name}"
        case Person():
            return "person"
        case _:
            assert_never(claim.producer)


def citation(claim: Claim) -> str:
    match claim.evidence:
        case Passage(document=document, revision=revision, first_line=first, last_line=last):
            return f"{document}@{revision}#L{first}-L{last}"
        case Report(origin=origin):
            return f"report of {origin}"
        case Inference(method=method, rests_on=rests_on):
            return f"inference by {method.value} from {', '.join(rests_on)}"
        case _:
            assert_never(claim.evidence)


def evidence_text(claim: Claim) -> str:
    match claim.evidence:
        case Passage(quote=quote):
            return quote
        case Report(content=content):
            return content
        case Inference(reason=reason):
            return reason
        case _:
            assert_never(claim.evidence)


def present_keys(declared: Mapping[str, NamedRef], kept: Mapping[str, NamedRef]) -> frozenset[str]:
    """
    The things that the export holds: each has a declaration that is not rejected, and so has each container of
    its container chain. A merged container stands for its kept element, and the chain goes on from there. A merged
    element is in the export when its kept element is.
    """

    def chain_declared(ref: NamedRef) -> bool:
        container = container_of(ref)
        walked: set[str] = set()
        while container is not None:
            held = kept.get(key_of(container), container)
            if key_of(held) not in declared or key_of(held) in walked:
                return False
            walked.add(key_of(held))
            container = container_of(held)
        return True

    present = frozenset(key for key, ref in declared.items() if chain_declared(ref))
    return present | {key for key, ref in kept.items() if key_of(ref) in present}


def database_of(ref: DatasetRef, placement: Placement) -> NamespaceRef | None:
    """The first namespace level of a dataset of a relational system, when it is in the export: its database."""
    database = NamespaceRef(kind="namespace", system=ref.system, path=ref.path[:1])
    return database if len(ref.path) > 1 and key_of(database) in placement.present else None


def container_link(ref: NamedRef, placement: Placement) -> Link | None:
    """
    The relationship from the thing's container to the thing. A dataset of a relational system sits in its
    database, or in its system without one. Any other dataset sits in its deepest declared namespace.
    """
    match ref:
        case SystemRef() | CodebaseRef() | ConceptRef() | RuleRef() | GlossaryRef() | PersonRef() | OpenRef():
            return None
        case CategoryRef():
            return Link(StandardRelation.category_anchor, placement.node(ref.container), placement.node(ref))
        case NamespaceRef(path=(_,)) if placement.in_relational(ref):
            return Link(RdbmsRelation.instance_databases, placement.node(ref.container), placement.node(ref))
        case NamespaceRef(path=(_,)):
            return Link(CustomRelation.system_namespaces, placement.node(ref.container), placement.node(ref))
        case NamespaceRef(path=(_, _)) if placement.in_relational(ref):
            return Link(CustomRelation.database_namespaces, placement.node(ref.container), placement.node(ref))
        case NamespaceRef():
            return Link(CustomRelation.namespace_namespaces, placement.node(ref.container), placement.node(ref))
        case DatasetRef() if placement.in_relational(ref):
            database = database_of(ref, placement)
            if database is None:
                return Link(CustomRelation.instance_tables, placement.node(ref.container), placement.node(ref))
            return Link(RdbmsRelation.database_tables, placement.node(database), placement.node(ref))
        case DatasetRef(system=system, path=path):
            namespaces = (
                NamespaceRef(kind="namespace", system=system, path=path[:end]) for end in range(len(path) - 1, 0, -1)
            )
            namespace = next((namespace for namespace in namespaces if key_of(namespace) in placement.present), None)
            if namespace is None:
                return Link(CustomRelation.system_datasets, placement.node(ref.container), placement.node(ref))
            return Link(CustomRelation.namespace_datasets, placement.node(namespace), placement.node(ref))
        case FieldRef() if placement.in_relational(ref):
            return Link(RdbmsRelation.table_columns, placement.node(ref.container), placement.node(ref))
        case FieldRef():
            return Link(CustomRelation.dataset_fields, placement.node(ref.container), placement.node(ref))
        case ProcessRef():
            return Link(CustomRelation.process_home, placement.node(ref.home), placement.node(ref))
        case PartRef():
            raise ValueError("a part of a codebase is not exported")
        case _:
            assert_never(ref)


def formula_input_link(formula: Node, ref: FieldRef | OpenRef, placement: Placement) -> Link:
    """A field input is a data set of the formula. An open element input, such as a routine parameter, is not."""
    match ref:
        case FieldRef():
            return Link(CustomRelation.formula_inputs, formula, placement.node(ref))
        case OpenRef():
            return Link(CustomRelation.formula_parameters, formula, placement.node(ref))
        case _:
            assert_never(ref)


def declaration_slots(statement: Declaration, node: Node, placement: Placement) -> tuple[Slot, ...]:
    """
    One slot for each single-valued field that the declaration gives a value. A declaration that gives none has
    no slot. The name and the definition of a concept are two slots. The name as written of a system, a codebase
    or a rule is a slot of its own, apart from the other fields.
    """
    match statement:
        case SystemDeclaration(part_of=part_of, name=name):
            part = (
                Link(CustomRelation.system_parts, placement.node(part_of), node)
                if part_of is not None and key_of(part_of) in placement.present
                else None
            )
            given = (("partOf", part), ("name", name))
            return tuple(Slot(node, ((attribute, value),)) for attribute, value in given if value is not None)
        case CodebaseDeclaration(name=str() as name):
            return (Slot(node, (("name", name),)),)
        case NamespaceDeclaration(level=str() as level) if node.type_name is RdbmsEntity.database:
            return (Slot(node, (("level", Custom(level)),)),)
        case NamespaceDeclaration(level=str() as level):
            return (Slot(node, (("level", level),)),)
        case FieldDeclaration(data_type=data_type, nullable=nullable, default_value=default_value) if (
            data_type is not None or nullable is not None or default_value is not None
        ):
            null_attribute = "isNullable" if node.type_name is RdbmsEntity.column else "is_nullable"
            return (
                Slot(node, (("data_type", data_type), (null_attribute, nullable), ("default_value", default_value))),
            )
        case ConceptDeclaration(definition=definition, name=name):
            given = (("longDescription", definition), ("name", name))
            return tuple(Slot(node, ((attribute, value),)) for attribute, value in given if value is not None)
        case RuleDeclaration(description=description, expression=expression, name=name):
            written = () if name is None else (Slot(node, (("name", name),)),)
            return (Slot(node, (("description", description), ("expression", expression))), *written)
        case GlossaryDeclaration(name=name):
            return (Slot(node, (("name", name),)),)
        case CategoryDeclaration(name=name, parent=parent):
            held_by = (
                Link(StandardRelation.category_hierarchy, placement.node(parent), node)
                if parent is not None and key_of(parent) in placement.present
                else None
            )
            return (Slot(node, (("name", name), ("parentCategory", held_by))),)
        case NamespaceDeclaration() | FieldDeclaration():
            return ()
        case OpenDeclaration(name=name, home=home):
            placed = (
                (Slot(node, (("home", Link(CustomRelation.open_element_home, placement.node(home), node)),)),)
                if home is not None and key_of(home) in placement.present
                else ()
            )
            return (Slot(node, (("name", name),)), *placed)
        case PersonDeclaration(name=name):
            return (Slot(node, (("name", name),)),)
        case CodebaseDeclaration() | DatasetDeclaration() | ProcessDeclaration() | ClassificationDeclaration():
            return ()
        case _:
            raise TypeError(f"no declaration rule for {type(statement).__name__}")


def derivation_shape(statement: Derivation, placement: Placement) -> Shape:
    """
    Each derivation is a custom process from its source to its target, as the column lineage of the Hive model.
    Its process, when known, does it. Without a known process, it is marked `known_process: false`.
    """
    target, source = placement.node(statement.target), placement.node(statement.source)
    named = f"derivation:{target.qualified_name}<-{source.qualified_name}"
    name = f"{name_of(statement.target)} <- {name_of(statement.source)}"
    match statement.process:
        case ProcessRef() as process:
            doer = Node(CustomEntity.derivation, f"{named}@{placement.key(process)}")
            spec = NodeSpec(doer, attributes=(("name", name),))
            done_by: tuple[Link, ...] = (Link(CustomRelation.derivation_process, placement.node(process), doer),)
        case None:
            doer = Node(CustomEntity.derivation, named)
            spec = NodeSpec(doer, attributes=(("name", name),), custom=(("known_process", "false"),))
            done_by = ()
        case _:
            assert_never(statement.process)
    match statement.transformation:
        case Transformation() as known:
            transformation: SlotValue = known.value
        case OtherName(value=other):
            transformation = Custom(other)
        case _:
            assert_never(statement.transformation)
    return Shape(
        nodes=(spec,),
        links=(
            Link(StandardRelation.process_inputs, doer, source),
            Link(StandardRelation.process_outputs, doer, target),
            *done_by,
        ),
        slots=(Slot(doer, (("transformation", transformation), ("expression", statement.expression))),),
        supports=(doer,),
    )


def access_shape(statement: Access, placement: Placement) -> Shape:
    process, asset = placement.node(statement.process), placement.node(statement.asset)
    match statement.asset:
        case DatasetRef():
            reads, writes = StandardRelation.process_inputs, StandardRelation.process_outputs
        case FieldRef():
            reads, writes = CustomRelation.process_field_inputs, CustomRelation.process_field_outputs
        case _:
            assert_never(statement.asset)
    match statement.mode:
        case AccessMode.read:
            relation = reads
        case AccessMode.write:
            relation = writes
        case _:
            assert_never(statement.mode)
    return Shape(links=(Link(relation, process, asset),), supports=(process, asset))


def concept_relation_shape(statement: ConceptRelation, placement: Placement) -> Shape:
    """
    Standard glossary relations where the kind fits. A symmetric relation puts its ends in qualified name order.
    A directed relation follows its type definition: end 1 holds the attribute named by end 1, whose values are the
    end 2 terms. So the generic term of an `is a` relation, the term that a preferred or replacement term stands
    for, a translation and a valid value are at end 1. `distinct_from` and another kind are the generic term relation
    from the subject, end 1, to the other, which carries the kind as written.
    """
    subject, other = placement.node(statement.subject), placement.node(statement.other)
    first, second = sorted((subject, other))
    match statement.relation:
        case ConceptRelationKind.same_as:
            return open_relation_shape(statement.subject, statement.relation.value, statement.other, placement)
        case ConceptRelationKind.synonym:
            link = Link(StandardRelation.synonym, first, second)
        case ConceptRelationKind.related:
            link = Link(StandardRelation.related_term, first, second)
        case ConceptRelationKind.antonym:
            link = Link(StandardRelation.antonym, first, second)
        case ConceptRelationKind.preferred_term:
            link = Link(StandardRelation.preferred_term, other, subject)
        case ConceptRelationKind.replacement:
            link = Link(StandardRelation.replacement_term, other, subject)
        case ConceptRelationKind.translation:
            link = Link(StandardRelation.translation, subject, other)
        case ConceptRelationKind.parent_concept:
            link = Link(StandardRelation.is_a, other, subject)
        case ConceptRelationKind.valid_value:
            link = Link(StandardRelation.valid_value, subject, other)
        case ConceptRelationKind.attribute:
            link = Link(CustomRelation.term_attribute, other, subject)
        case ConceptRelationKind.distinct:
            link = Link(CustomRelation.term_relation, subject, other, kind=statement.relation.value)
        case OtherName(value=kind):
            link = Link(CustomRelation.term_relation, subject, other, kind=kind)
        case _:
            assert_never(statement.relation)
    return Shape(links=(link,), supports=(subject, other))


def open_relation_shape(subject: AnyRef, relation: str, other: AnyRef, placement: Placement) -> Shape:
    """
    An open relation entity with a link to each end. A same-as statement that is not in force takes this form with
    the kind `same_as`: Atlas has two roots of entity types, so no one relationship type joins a term to an open
    element.
    """
    subject_key, other_key = placement.key(subject), placement.key(other)
    related = Node(CustomEntity.open_relation, f"open_relation:{subject_key}#{relation}@{other_key}")
    attributes = (("kind", relation), ("subject_key", subject_key), ("other_key", other_key))
    return Shape(
        nodes=(NodeSpec(related, attributes=attributes),),
        links=(
            *element_links(
                related,
                subject,
                placement,
                CustomRelation.open_relation_subject,
                CustomRelation.open_relation_glossary_subject,
            ),
            *element_links(
                related,
                other,
                placement,
                CustomRelation.open_relation_other,
                CustomRelation.open_relation_glossary_other,
            ),
        ),
        supports=(related,),
    )


def gap_links(gap: Node, subject: AnyRef, placement: Placement) -> tuple[Link, ...]:
    """
    The link from the entity of the subject of a gap to the gap, or none when the subject is a classification,
    which has no entity. A subject that is a glossary, a category or a term takes the glossary link, as an element
    of an open statement does.
    """
    match subject:
        case ClassificationRef():
            return ()
        case (
            SystemRef()
            | CodebaseRef()
            | NamespaceRef()
            | DatasetRef()
            | FieldRef()
            | ProcessRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | PersonRef()
            | OpenRef()
        ):
            held = placement.node(subject)
            glossary_types = {StandardEntity.glossary, StandardEntity.category, StandardEntity.term}
            relation = (
                CustomRelation.gap_glossary_subject if held.type_name in glossary_types else CustomRelation.gap_subject
            )
            return (Link(relation, held, gap),)
        case PartRef():
            raise ValueError("a part of a codebase is not exported")
        case _:
            assert_never(subject)


def element_links(
    statement: Node, element: AnyRef, placement: Placement, plain: CustomRelation, glossary: CustomRelation
) -> tuple[Link, ...]:
    """
    The link from the entity of an open statement to one element, or none when the element is a classification,
    which has no entity. Atlas has two roots of entity types: the glossary types descend from `__internal`, every
    other type from `Referenceable`. So an element that is a glossary, a category or a term takes the glossary link.
    """
    match element:
        case ClassificationRef():
            return ()
        case (
            SystemRef()
            | CodebaseRef()
            | NamespaceRef()
            | DatasetRef()
            | FieldRef()
            | ProcessRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | PersonRef()
            | OpenRef()
        ):
            held = placement.node(element)
            glossary_types = {StandardEntity.glossary, StandardEntity.category, StandardEntity.term}
            return (Link(glossary if held.type_name in glossary_types else plain, statement, held),)
        case PartRef():
            raise ValueError("a part of a codebase is not exported")
        case _:
            assert_never(element)


def positioned_links(
    relation: CustomRelation, holder: Node, fields: Sequence[FieldRef], placement: Placement
) -> list[Link]:
    """One relationship for each field of a list, such as a side of a join, with every place of the field in it."""
    places: defaultdict[FieldRef, list[int]] = defaultdict(list)
    for place, ref in enumerate(fields, 1):
        places[ref].append(place)
    return [Link(relation, holder, placement.node(ref), tuple(sorted(found))) for ref, found in places.items()]


def field_names(fields: Sequence[FieldRef]) -> Custom:
    """The names of the fields of a list, in order, as a JSON array."""
    return Custom(json.dumps([ref.field for ref in fields], ensure_ascii=False))


def declaration_spec(ref: NamedRef, placement: Placement) -> NodeSpec:
    """The entity of a declared thing with its name. A table also has the names of its path below its database."""
    node = placement.node(ref)
    match ref:
        case DatasetRef() if node.type_name is RdbmsEntity.table:
            below = ref.path[1:] if database_of(ref, placement) is not None else ref.path
            name_path = "/".join(escaped_name(name) for name in below)
            return NodeSpec(node, attributes=(("name", name_of(ref)), ("name_path", name_path)))
        case OpenRef(element_kind=kind, name=name):
            return NodeSpec(node, attributes=(("name", name), ("kind", kind)))
        case (
            SystemRef()
            | CodebaseRef()
            | NamespaceRef()
            | DatasetRef()
            | FieldRef()
            | ProcessRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | PersonRef()
        ):
            return NodeSpec(node, attributes=(("name", name_of(ref)),))
        case PartRef():
            raise ValueError("a part of a codebase is not exported")
        case _:
            assert_never(ref)


def primary_key_shape(statement: PrimaryKey, placement: Placement) -> Shape:
    """
    A primary key of a table sets `isPrimaryKey` of each column of the table in the export, and the table keeps
    the names of its fields in order. Any other primary key is a custom entity with its fields in order.
    """
    dataset = statement.fields[0].container
    held = placement.node(dataset)
    if held.type_name is RdbmsEntity.table:
        keyed = set(statement.fields)
        columns = placement.fields.get(placement.key(dataset), ())
        return Shape(
            slots=(Slot(held, (("primary_key", field_names(statement.fields)),)),),
            supports=(held,),
            sets=tuple((placement.node(column), "isPrimaryKey", column in keyed) for column in columns),
        )
    key = Node(CustomEntity.primary_key, f"primary_key:{placement.key(dataset)}")
    return Shape(
        nodes=(NodeSpec(key),),
        links=(
            Link(CustomRelation.dataset_primary_key, held, key),
            *positioned_links(CustomRelation.primary_key_fields, key, statement.fields, placement),
        ),
        slots=(Slot(key, (("fields", field_names(statement.fields)),)),),
        supports=(key,),
    )


def foreign_key_identity(statement: ForeignKey, kept: Mapping[str, NamedRef]) -> str:
    """
    The qualified name of a foreign key: its dataset and the field lists of both sides, each key resolved through the
    merges. One key per pair of lists.
    """
    sides = [[kept_key(ref, kept) for ref in statement.fields], [kept_key(ref, kept) for ref in statement.references]]
    return f"foreign_key:{kept_key(statement.fields[0].container, kept)}#{short_digest(sides)}"


def foreign_key_shape(statement: ForeignKey, placement: Placement) -> Shape:
    """
    A foreign key between two tables whose selected constraint name is given is a relational foreign key. Any other
    foreign key is a custom entity with its fields in order.
    """
    dataset, referenced = statement.fields[0].container, statement.references[0].container
    held, target = placement.node(dataset), placement.node(referenced)
    named = foreign_key_identity(statement, placement.kept)
    custom = (
        ("fields", field_names(statement.fields).text),
        ("referenced_fields", field_names(statement.references).text),
    )
    if (
        held.type_name is RdbmsEntity.table
        and target.type_name is RdbmsEntity.table
        and named in placement.named_foreign_keys
    ):
        key = Node(RdbmsEntity.foreign_key, named)
        links = (
            Link(RdbmsRelation.table_foreign_keys, held, key),
            *(Link(RdbmsRelation.foreign_key_columns, key, placement.node(ref)) for ref in statement.fields),
            Link(RdbmsRelation.foreign_key_table_references, key, target),
            *(
                Link(RdbmsRelation.foreign_key_column_references, key, placement.node(ref))
                for ref in statement.references
            ),
        )
        name_attribute = "name"
    else:
        key = Node(CustomEntity.foreign_key, named)
        links = (
            Link(CustomRelation.dataset_foreign_keys, held, key),
            *positioned_links(CustomRelation.foreign_key_fields, key, statement.fields, placement),
            Link(CustomRelation.foreign_key_references, key, target),
            *positioned_links(CustomRelation.foreign_key_referenced_fields, key, statement.references, placement),
        )
        name_attribute = "constraint_name"
    return Shape(
        nodes=(NodeSpec(key, custom=custom),),
        links=links,
        slots=(Slot(key, ((name_attribute, statement.name),)),),
        supports=(key,),
    )


def index_shape(statement: DatasetIndex, placement: Placement) -> Shape:
    """An index of a table is a relational index. Any other index is a custom entity with its fields in order."""
    dataset = statement.fields[0].container
    held = placement.node(dataset)
    named = f"index:{placement.key(dataset)}#{statement.name}"
    if held.type_name is RdbmsEntity.table:
        index = Node(RdbmsEntity.table_index, named)
        links = (
            Link(RdbmsRelation.table_indexes, held, index),
            *(Link(RdbmsRelation.index_columns, index, placement.node(ref)) for ref in statement.fields),
        )
        unique = "isUnique"
    else:
        index = Node(CustomEntity.dataset_index, named)
        links = (
            Link(CustomRelation.dataset_indexes, held, index),
            *positioned_links(CustomRelation.index_fields, index, statement.fields, placement),
        )
        unique = "is_unique"
    return Shape(
        nodes=(NodeSpec(index, attributes=(("name", statement.name),)),),
        links=links,
        slots=(Slot(index, ((unique, statement.unique), ("fields", field_names(statement.fields)))),),
        supports=(index,),
    )


def needed_by(statement: AnyStatement) -> tuple[Ref, ...]:
    """The things that the export must hold for the statement to be exported."""
    match statement:
        case Declaration():
            return (statement.ref,)
        case (
            Name()
            | Description()
            | Derivation()
            | Access()
            | Meaning()
            | ConceptRelation()
            | ConceptGlossary()
            | ConceptCategory()
            | Abbreviation()
            | Usage()
            | KindOfSystem()
            | Owner()
            | PersonRole()
            | Authority()
            | PrimaryKey()
            | ForeignKey()
            | DatasetIndex()
            | ClassificationAssignment()
            | Join()
            | RuleScope()
            | Formula()
            | Gap()
            | OpenFieldValue()
            | OpenRelation()
            | SameAs()
        ):
            return mentioned_by(statement)
        case _:
            assert_never(statement)


def shape_of(statement: AnyStatement, placement: Placement) -> Shape | None:
    """What the statement adds to the export, or None when a thing it needs is not in the export."""
    if any(key_of(ref) not in placement.present for ref in needed_by(statement)):
        return None
    match statement:
        case ClassificationDeclaration(ref=ref, name=name, description=description):
            definition = Definition(classification_type_name(ref))
            return Shape(slots=(Slot(definition, (("name", name), ("description", description))),))
        case NameKeptDeclaration(name=str() as written) | OpenDeclaration(name=written):
            spec = declaration_spec(statement.ref, placement)
            return Shape(
                nodes=(spec,),
                slots=declaration_slots(statement, spec.node, placement),
                supports=(spec.node,),
                names=((spec.node, written),),
            )
        case Declaration():
            spec = declaration_spec(statement.ref, placement)
            return Shape(
                nodes=(spec,),
                slots=declaration_slots(statement, spec.node, placement),
                supports=(spec.node,),
            )
        case Name(subject=subject, name=name):
            return Shape(names=((placement.node(subject), name),), supports=(placement.node(subject),))
        case Description(subject=subject, text=text):
            node = placement.node(subject)
            return Shape(slots=(Slot(node, ((described_attribute(subject), text),)),), supports=(node,))
        case Derivation():
            return derivation_shape(statement, placement)
        case Access():
            return access_shape(statement, placement)
        case Meaning(asset=asset, concept=concept, match=match, restriction=restriction):
            term, held = placement.node(concept), placement.node(asset)
            link = Link(StandardRelation.semantic_assignment, term, held)
            slot = Slot(link, (("description", match.value), ("expression", restriction)))
            return Shape(links=(link,), slots=(slot,), supports=(term, held))
        case ConceptRelation():
            return concept_relation_shape(statement, placement)
        case ConceptGlossary(concept=concept, glossary=glossary):
            term = placement.node(concept)
            anchor = Link(StandardRelation.term_anchor, placement.node(glossary), term)
            return Shape(slots=(Slot(term, (("anchor", anchor),)),), supports=(term,))
        case ConceptCategory(concept=concept, category=category):
            term, group = placement.node(concept), placement.node(category)
            return Shape(links=(Link(StandardRelation.term_categorization, group, term),), supports=(term, group))
        case Abbreviation(concept=concept, text=text):
            term = placement.node(concept)
            return Shape(slots=(Slot(term, (("abbreviation", text),)),), supports=(term,))
        case Usage(concept=concept, text=text):
            term = placement.node(concept)
            return Shape(slots=(Slot(term, (("usage", text),)),), supports=(term,))
        case KindOfSystem(subject=system, system_kind=system_kind, product=product):
            node = placement.node(system)
            match system_kind:
                case SystemKind():
                    kind: SlotValue = system_kind.value
                case OtherName(value=other):
                    kind = Custom(other)
                case _:
                    assert_never(system_kind)
            if node.type_name is RdbmsEntity.instance:
                values: SlotValues = (("kind", Custom(system_kind.value)), ("rdbms_type", product))
            else:
                values = (("kind", kind), ("product", product))
            return Shape(slots=(Slot(node, values),), supports=(node,))
        case Owner(subject=subject, text=text):
            node = placement.node(subject)
            return Shape(slots=(Slot(node, (("owner", text),)),), supports=(node,))
        case PersonRole(subject=subject, role=role):
            node = placement.node(subject)
            return Shape(slots=(Slot(node, (("role", role),)),), supports=(node,))
        case Authority(subject=subject, authority=authority):
            node = placement.node(subject)
            return Shape(slots=(Slot(node, (("authority", authority.value),)),), supports=(node,))
        case PrimaryKey():
            return primary_key_shape(statement, placement)
        case ForeignKey():
            return foreign_key_shape(statement, placement)
        case DatasetIndex():
            return index_shape(statement, placement)
        case ClassificationAssignment(classification=classification, target=target, propagate=propagate):
            node = placement.node(target)
            tag = Tag(node, classification_type_name(classification))
            return Shape(slots=(Slot(tag, (("propagate", propagate),)),), supports=(node,))
        case Join(left=left, right=right, cardinality=cardinality):
            left_keys, right_keys = [placement.key(ref) for ref in left], [placement.key(ref) for ref in right]
            sides = f"{placement.key(left[0].container)}={placement.key(right[0].container)}"
            join = Node(CustomEntity.dataset_join, f"join:{sides}#{short_digest([left_keys, right_keys])}")
            fields = (
                *positioned_links(CustomRelation.join_left, join, left, placement),
                *positioned_links(CustomRelation.join_right, join, right, placement),
            )
            slot = Slot(join, (("cardinality", cardinality.value),))
            return Shape(nodes=(NodeSpec(join),), links=fields, slots=(slot,), supports=(join,))
        case RuleScope(rule=rule, scope=scope, status=status, having_field=having_field):
            having = "" if having_field is None else f"#{having_field}"
            scoped = Node(CustomEntity.rule_scope, f"rule_scope:{placement.key(rule)}@{placement.key(scope)}{having}")
            attributes = () if having_field is None else (("having_field", having_field),)
            return Shape(
                nodes=(NodeSpec(scoped, attributes=attributes),),
                links=(
                    Link(CustomRelation.rule_scopes, placement.node(rule), scoped),
                    Link(CustomRelation.rule_scope_target, placement.node(scope), scoped),
                ),
                slots=(Slot(scoped, (("status", status.value),)),),
                supports=(scoped,),
            )
        case Formula(concept=concept, expression=expression, inputs=inputs):
            resolved = statement.model_copy(
                update={
                    "concept": placement.kept.get(key_of(concept), concept),
                    "inputs": tuple(placement.kept.get(key_of(ref), ref) for ref in inputs),
                }
            )
            formula = Node(
                CustomEntity.formula, f"formula:{placement.key(concept)}#{short_digest(comparison_key(resolved))}"
            )
            return Shape(
                nodes=(NodeSpec(formula, attributes=(("expression", expression),)),),
                links=(
                    Link(CustomRelation.formula_term, placement.node(concept), formula),
                    *(formula_input_link(formula, ref, placement) for ref in inputs),
                ),
                supports=(formula,),
            )
        case Gap(subject=subject, missing=missing, cause=cause):
            gap = Node(CustomEntity.gap, f"gap:{placement.key(subject)}#{missing.value}/{cause.value}")
            match cause:
                case Cause():
                    spec = NodeSpec(gap, attributes=(("missing", missing.value), ("cause", cause.value)))
                case OtherName(value=other):
                    spec = NodeSpec(gap, attributes=(("missing", missing.value),), custom=(("cause", other),))
                case _:
                    assert_never(cause)
            return Shape(nodes=(spec,), links=gap_links(gap, subject, placement), supports=(gap,))
        case OpenFieldValue(element=element, field_name=field, value=value):
            element_key = placement.key(element)
            held = Node(CustomEntity.open_field_value, f"open_field:{element_key}#{field}")
            return Shape(
                nodes=(NodeSpec(held, attributes=(("element_key", element_key), ("field_name", field))),),
                links=element_links(
                    held,
                    element,
                    placement,
                    CustomRelation.open_field_value_element,
                    CustomRelation.open_field_value_glossary_element,
                ),
                slots=(Slot(held, (("value", value),)),),
                supports=(held,),
            )
        case OpenRelation(subject=subject, relation=relation, other=other, description=description):
            shape = open_relation_shape(subject, relation, other, placement)
            (related,) = shape.nodes
            return replace(shape, slots=(Slot(related.node, (("description", description),)),))
        case SameAs(merged=merged, kept=kept):
            return open_relation_shape(merged, ConceptRelationKind.same_as.value, kept, placement)
        case _:
            assert_never(statement)


def same_value(one: SlotValue, other: SlotValue) -> bool:
    """
    Text is the same value when it differs only in whitespace. A custom value, a boolean and a link are the same
    value as an equal value of their own type.
    """
    match one:
        case str():
            match other:
                case str():
                    return " ".join(one.split()) == " ".join(other.split())
                case bool() | Custom() | Link():
                    return False
                case _:
                    assert_never(other)
        case bool() | Custom() | Link():
            return one == other
        case _:
            assert_never(one)


@dataclass(frozen=True)
class Resolved:
    """
    The values that the export writes for one slot, and by claim id the cause of each claim whose values differ
    from them.
    """

    values: dict[str, SlotValue]
    conflicted: dict[ClaimId, Chosen | Superseded]


def resolve(candidates: Sequence[tuple[Candidate, SlotValues]], field: SingleValuedField) -> Resolved:
    """
    The value of one slot, with the candidates in the order of its field, the selected first. The first gives the
    values. A later candidate that gives another value to a field is in conflict with the candidate that gave the
    value. A field that the values leave empty takes the value of the first later candidate in agreement that
    gives one.
    """
    values: dict[str, SlotValue] = {}
    given_by: dict[str, Candidate] = {}
    conflicted: dict[ClaimId, Chosen | Superseded] = {}
    for candidate, slot_values in candidates:
        given = {name: value for name, value in slot_values if value is not None}
        differing = [name for name, value in given.items() if name in values and not same_value(values[name], value)]
        if differing:
            selected = given_by[differing[0]]
            match field.choice:
                case FieldChoice.precedence:
                    step = Precedence.of(selected.support, field.order).deciding_step(
                        Precedence.of(candidate.support, field.order)
                    )
                    conflicted[candidate.stored.claim.id] = Chosen(selected.stored.claim.id, step)
                case FieldChoice.latest:
                    conflicted[candidate.stored.claim.id] = Superseded(selected.stored.claim.id)
                case _:
                    assert_never(field.choice)
            continue
        given_by = {**dict.fromkeys(given, candidate), **given_by}
        values = {**given, **values}
    return Resolved(values=values, conflicted=conflicted)


def evidence_spec(candidate: Candidate) -> NodeSpec:
    claim = candidate.stored.claim
    match claim.evidence:
        case Passage() as passage:
            cited: tuple[tuple[str, str], ...] = (
                ("revision", passage.revision),
                ("quote", passage.quote),
            )
        case Report() as report:
            cited = (("origin", report.origin), ("content", report.content))
        case Inference() as inference:
            cited = (("method", inference.method.value), ("reason", inference.reason))
        case _:
            assert_never(claim.evidence)
    statement = json.dumps(claim.statement.model_dump(mode="json", exclude_defaults=True), sort_keys=True)
    return NodeSpec(
        Node(CustomEntity.evidence, claim.id),
        attributes=(
            ("statement", statement),
            ("evidence_kind", claim.evidence.kind),
            ("producer", producer_role(claim)),
            *cited,
        ),
    )


def evidence_values(claim: Claim) -> dict[str, AttributeValue]:
    """
    The attributes of an evidence entity that are not text: the lines of a passage, the ids of the claims that an
    inference rests on, and the time of the claim.
    """
    recorded = int(claim.recorded.timestamp() * 1000)
    match claim.evidence:
        case Passage(first_line=first, last_line=last):
            return {"first_line": first, "last_line": last, "recorded": recorded}
        case Report():
            return {"recorded": recorded}
        case Inference(rests_on=rests_on):
            return {"rests_on": list(rests_on), "recorded": recorded}
        case _:
            assert_never(claim.evidence)


@dataclass
class Collected:
    """What the exported claims add up to, before it becomes entities and relationships."""

    specs: dict[Node, NodeSpec] = field(default_factory=dict)
    declared_by: defaultdict[Node, list[Candidate]] = field(default_factory=lambda: defaultdict(list))
    links: defaultdict[Link, list[Candidate]] = field(default_factory=lambda: defaultdict(list))
    names: defaultdict[Node, set[str]] = field(default_factory=lambda: defaultdict(set))
    attributes: defaultdict[Node | Link, dict[str, AttributeValue]] = field(default_factory=lambda: defaultdict(dict))
    custom: defaultdict[Node, dict[str, str]] = field(default_factory=lambda: defaultdict(dict))
    tags: defaultdict[Node, dict[str, bool]] = field(default_factory=lambda: defaultdict(dict))
    definitions: dict[str, dict[str, str]] = field(default_factory=dict)
    speakers: dict[Node, Node] = field(default_factory=dict)
    """The person who says the passage of each evidence entity that has a speaker."""

    def add_claim(self, candidate: Candidate, shape: Shape) -> None:
        """The claim's own entities, relationships and names, and its evidence and source."""
        for spec in shape.nodes:
            self.specs.setdefault(spec.node, spec)
            self.declared_by[spec.node].append(candidate)
        for link in shape.links:
            self.links[link].append(candidate)
        for node, name in shape.names:
            self.names[node].add(name)
        for node, attribute, value in shape.sets:
            self.attributes[node][attribute] = value
        claim = candidate.stored.claim
        evidence = evidence_spec(candidate)
        self.specs[evidence.node] = evidence
        self.declared_by[evidence.node].append(candidate)
        self.attributes[evidence.node].update(evidence_values(claim))
        for supported in shape.supports:
            self.links[Link(support_relation(supported.type_name), supported, evidence.node)].append(candidate)
        match candidate.support.evidence:
            case CitedPassage(source=document, kind=kind, speaker=speaker):
                source = Node(CustomEntity.source, f"source:{document}")
                self.specs.setdefault(source, NodeSpec(source, attributes=(("name", document), ("kind", kind.value))))
                self.links[Link(CustomRelation.source_evidence, source, evidence.node)].append(candidate)
                if speaker is not None:
                    self.speakers[evidence.node] = Node(CustomEntity.person, speaker.person)
            case CitedReport() | CitedInference():
                pass
            case _:
                assert_never(candidate.support.evidence)

    def add_resolved(self, target: Target, values: Mapping[str, SlotValue], agreeing: Sequence[Candidate]) -> None:
        """
        The values of one slot: text and booleans as attributes, a custom value as a custom attribute, and a link
        as a relationship that the slot's claims support. A classification keeps its propagate flag, and a
        classification type definition its name and description.
        """
        match target:
            case Tag(node=node, classification=classification):
                match values.get("propagate"):
                    case bool() as propagate:
                        self.tags[node][classification] = propagate
                    case other:
                        raise TypeError(f"the propagate flag of a classification is a boolean, not {other!r}")
            case Definition(type_name=type_name):
                self.definitions[type_name] = {name: str(value) for name, value in values.items()}
            case Node():
                for name, value in values.items():
                    match value:
                        case Link():
                            self.links[value].extend(agreeing)
                        case str() | bool():
                            self.attributes[target][name] = value
                        case Custom(text=text):
                            self.custom[target][name] = text
                        case _:
                            assert_never(value)
            case Link():
                for name, value in values.items():
                    match value:
                        case Link():
                            self.links[value].extend(agreeing)
                        case str() | bool():
                            self.attributes[target][name] = value
                        case Custom():
                            raise TypeError(f"a relationship has no custom attribute {name}")
                        case _:
                            assert_never(value)
            case _:
                assert_never(target)


def support_relation(type_name: TypeName) -> CustomRelation:
    """A glossary, a category and a term are not referenceable, so each has its own relation to its evidence."""
    match type_name:
        case StandardEntity.term:
            return CustomRelation.evidence_supports_term
        case StandardEntity.glossary:
            return CustomRelation.evidence_supports_glossary
        case StandardEntity.category:
            return CustomRelation.evidence_supports_category
        case (
            StandardEntity.referenceable
            | StandardEntity.asset
            | StandardEntity.dataset
            | StandardEntity.infrastructure
            | StandardEntity.internal
            | StandardEntity.process
            | CustomEntity.open_element
            | CustomEntity.open_field_value
            | CustomEntity.open_relation
            | CustomEntity.system
            | CustomEntity.namespace
            | CustomEntity.dataset
            | CustomEntity.field
            | CustomEntity.codebase
            | CustomEntity.derivation
            | CustomEntity.dataset_join
            | CustomEntity.formula
            | CustomEntity.rule
            | CustomEntity.rule_scope
            | CustomEntity.gap
            | CustomEntity.source
            | CustomEntity.evidence
            | CustomEntity.primary_key
            | CustomEntity.foreign_key
            | CustomEntity.dataset_index
            | CustomEntity.person
            | RdbmsEntity.instance
            | RdbmsEntity.database
            | RdbmsEntity.table
            | RdbmsEntity.column
            | RdbmsEntity.table_index
            | RdbmsEntity.foreign_key
        ):
            return CustomRelation.evidence_supports
        case _:
            assert_never(type_name)


def object_id(node: Node) -> ObjectId:
    return ObjectId(
        guid=export_guid(node.type_name, node.qualified_name),
        type_name=node.type_name,
        unique_attributes={"qualifiedName": node.qualified_name},
    )


def entity_of(spec: NodeSpec, collected: Collected) -> Entity:
    """
    An entity with the state of its best declaration, by the single-value choice with the source order for
    structure, its names and its custom values, in its custom attributes, and its classifications.
    """
    node = spec.node
    guid = export_guid(node.type_name, node.qualified_name)
    custom = dict(spec.custom) | collected.custom.get(node, {})
    declaring = collected.declared_by.get(node, [])
    if declaring:
        best = min(declaring, key=lambda candidate: Precedence.of(candidate.support, SourceOrder.structure).steps)
        custom["state"] = best.stored.state.value
    attributes: dict[str, AttributeValue] = {
        "qualifiedName": node.qualified_name,
        **dict(spec.attributes),
        **collected.attributes.get(node, {}),
    }
    other_names = sorted(name for name in collected.names.get(node, set()) if name != attributes.get("name"))
    if other_names:
        custom["names"] = json.dumps(other_names, ensure_ascii=False)
    tags = collected.tags.get(node, {})
    return Entity(
        type_name=node.type_name,
        guid=guid,
        attributes=attributes,
        custom_attributes=dict(sorted(custom.items())),
        classifications=tuple(
            Classification(type_name=classification, entity_guid=guid, propagate=tags[classification])
            for classification in sorted(tags)
        ),
    )


def relationship_of(link: Link, collected: Collected) -> Relationship:
    """
    A relationship. A glossary relation carries the status, the source and the quote of its best claim, by the
    single-value choice with the source order for meaning; a term assignment carries its producer instead of the
    quote. A side of a join and a field of a custom key or index carry the places of the field.
    """
    attributes: dict[str, AttributeValue] = dict(collected.attributes.get(link, {}))
    supporting = collected.links[link]
    match link.type_name:
        case StandardRelation.semantic_assignment:
            best = min(supporting, key=lambda candidate: Precedence.of(candidate.support, SourceOrder.meaning).steps)
            attributes |= {
                "status": term_relation_status(best.stored.state).value,
                "source": citation(best.stored.claim),
                "createdBy": producer_role(best.stored.claim),
            }
        case (
            StandardRelation.synonym
            | StandardRelation.related_term
            | StandardRelation.antonym
            | StandardRelation.preferred_term
            | StandardRelation.replacement_term
            | StandardRelation.translation
            | StandardRelation.is_a
            | StandardRelation.valid_value
            | CustomRelation.term_attribute
            | CustomRelation.term_relation
        ):
            best = min(supporting, key=lambda candidate: Precedence.of(candidate.support, SourceOrder.meaning).steps)
            attributes |= {
                "status": term_relation_status(best.stored.state).value,
                "source": citation(best.stored.claim),
                "description": evidence_text(best.stored.claim),
                **({} if link.kind is None else {"kind": link.kind}),
            }
        case StandardRelation.term_categorization:
            best = min(supporting, key=lambda candidate: Precedence.of(candidate.support, SourceOrder.meaning).steps)
            attributes |= {
                "status": term_relation_status(best.stored.state).value,
                "description": evidence_text(best.stored.claim),
            }
        case (
            CustomRelation.join_left
            | CustomRelation.join_right
            | CustomRelation.primary_key_fields
            | CustomRelation.foreign_key_fields
            | CustomRelation.foreign_key_referenced_fields
            | CustomRelation.index_fields
        ):
            attributes["positions"] = list(link.positions)
        case (
            StandardRelation.process_inputs
            | StandardRelation.process_outputs
            | StandardRelation.term_anchor
            | StandardRelation.category_anchor
            | StandardRelation.category_hierarchy
            | CustomRelation.system_parts
            | CustomRelation.system_namespaces
            | CustomRelation.namespace_namespaces
            | CustomRelation.system_datasets
            | CustomRelation.namespace_datasets
            | CustomRelation.dataset_fields
            | CustomRelation.process_home
            | CustomRelation.derivation_process
            | CustomRelation.process_field_inputs
            | CustomRelation.process_field_outputs
            | CustomRelation.open_field_value_element
            | CustomRelation.open_field_value_glossary_element
            | CustomRelation.open_relation_subject
            | CustomRelation.open_relation_glossary_subject
            | CustomRelation.open_relation_other
            | CustomRelation.open_relation_glossary_other
            | CustomRelation.formula_term
            | CustomRelation.formula_inputs
            | CustomRelation.formula_parameters
            | CustomRelation.open_element_home
            | CustomRelation.rule_scopes
            | CustomRelation.rule_scope_target
            | CustomRelation.gap_subject
            | CustomRelation.gap_glossary_subject
            | CustomRelation.source_evidence
            | CustomRelation.evidence_speakers
            | CustomRelation.evidence_supports
            | CustomRelation.evidence_supports_term
            | CustomRelation.evidence_supports_glossary
            | CustomRelation.evidence_supports_category
            | CustomRelation.instance_tables
            | CustomRelation.database_namespaces
            | CustomRelation.dataset_primary_key
            | CustomRelation.dataset_foreign_keys
            | CustomRelation.foreign_key_references
            | CustomRelation.dataset_indexes
            | RdbmsRelation.instance_databases
            | RdbmsRelation.database_tables
            | RdbmsRelation.table_columns
            | RdbmsRelation.table_indexes
            | RdbmsRelation.index_columns
            | RdbmsRelation.table_foreign_keys
            | RdbmsRelation.foreign_key_columns
            | RdbmsRelation.foreign_key_table_references
            | RdbmsRelation.foreign_key_column_references
        ):
            pass
        case _:
            assert_never(link.type_name)
    return Relationship(
        type_name=link.type_name,
        guid=export_guid(
            link.type_name,
            link.end1.qualified_name,
            link.end2.qualified_name,
            *(() if link.kind is None else (link.kind,)),
        ),
        end1=object_id(link.end1),
        end2=object_id(link.end2),
        attributes=dict(sorted(attributes.items())),
    )


@dataclass(frozen=True)
class Placed:
    """
    The claims that are not rejected: each with its shape, among the claims whose things are not exported, or among
    the category declarations whose parent chain returns to their own category.
    """

    shaped: tuple[tuple[Candidate, Shape], ...]
    unplaced: tuple[Candidate, ...]
    cyclic: tuple[Candidate, ...]
    declared: Mapping[str, NamedRef]
    placement: Placement


def category_parents(candidates: Iterable[Candidate]) -> dict[str, frozenset[str]]:
    """By category key, the parents that its declarations give."""
    parents: defaultdict[str, set[str]] = defaultdict(set)
    for statement in (item.stored.claim.statement for item in candidates):
        if isinstance(statement, CategoryDeclaration) and statement.parent is not None:
            parents[key_of(statement.ref)].add(key_of(statement.parent))
    return {category: frozenset(held) for category, held in parents.items()}


def closes_cycle(statement: AnyStatement, parents: Mapping[str, frozenset[str]]) -> bool:
    """A category declaration whose parent chain returns to its own category."""
    match statement:
        case CategoryDeclaration(ref=ref, parent=CategoryRef() as parent):
            return returns_to(key_of(ref), key_of(parent), parents)
        case (
            Declaration()
            | Name()
            | Description()
            | Derivation()
            | Access()
            | Meaning()
            | ConceptRelation()
            | ConceptGlossary()
            | ConceptCategory()
            | Abbreviation()
            | Usage()
            | KindOfSystem()
            | Owner()
            | PersonRole()
            | Authority()
            | PrimaryKey()
            | ForeignKey()
            | DatasetIndex()
            | ClassificationAssignment()
            | Join()
            | RuleScope()
            | Formula()
            | Gap()
            | OpenFieldValue()
            | OpenRelation()
            | SameAs()
        ):
            return False
        case _:
            assert_never(statement)


def place(
    candidates: Sequence[Candidate], default_glossaries: Mapping[str, GlossaryRef], merged_into: Mapping[str, NamedRef]
) -> Placed:
    """
    The default glossary of each project is in the export without a claim. A category declaration that closes a
    parent cycle declares nothing. The single-value choice among the kind claims of a system selects its kind, and
    the system is relational when the selected kind is relational database. The single-value choice among the
    claims of one foreign key selects its constraint name.
    """
    parents = category_parents(candidates)
    cyclic = tuple(item for item in candidates if closes_cycle(item.stored.claim.statement, parents))
    cyclic_ids = {item.stored.claim.id for item in cyclic}
    kept = [item for item in candidates if item.stored.claim.id not in cyclic_ids]
    declared: dict[str, NamedRef] = {key_of(glossary): glossary for glossary in default_glossaries.values()}
    classifications: set[str] = set()
    system_kinds: defaultdict[str, list[tuple[Candidate, SlotValues]]] = defaultdict(list)
    foreign_keys: list[tuple[Candidate, ForeignKey]] = []
    for item in kept:
        match item.stored.claim.statement:
            case ClassificationDeclaration(ref=ref):
                classifications.add(key_of(ref))
            case Declaration() as declaration:
                declared[key_of(declaration.ref)] = declaration.ref
            case KindOfSystem(subject=system, system_kind=system_kind):
                system_kinds[key_of(system)].append((item, (("kind", system_kind.value),)))
            case ForeignKey() as foreign_key:
                foreign_keys.append((item, foreign_key))
            case Owner() | PersonRole() | Authority() | PrimaryKey() | DatasetIndex() | ClassificationAssignment():
                pass
            case (
                Name()
                | Description()
                | Derivation()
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
                | Gap()
                | OpenFieldValue()
                | OpenRelation()
                | SameAs()
            ):
                pass
            case _:
                assert_never(item.stored.claim.statement)
    entities = present_keys(declared, merged_into)
    present = entities | classifications
    fields: defaultdict[str, list[FieldRef]] = defaultdict(list)
    for ref in (declared[key] for key in sorted(entities) if key in declared):
        match ref:
            case FieldRef() as field_ref:
                container = merged_into.get(key_of(field_ref.container), field_ref.container)
                fields[key_of(container)].append(field_ref)
            case (
                SystemRef()
                | CodebaseRef()
                | PartRef()
                | NamespaceRef()
                | DatasetRef()
                | ProcessRef()
                | ConceptRef()
                | RuleRef()
                | GlossaryRef()
                | CategoryRef()
                | PersonRef()
                | OpenRef()
            ):
                pass
            case _:
                assert_never(ref)
    foreign_key_names: defaultdict[str, list[tuple[Candidate, SlotValues]]] = defaultdict(list)
    for item, foreign_key in foreign_keys:
        if all(key_of(ref) in present for ref in mentioned_by(foreign_key)):
            foreign_key_names[foreign_key_identity(foreign_key, merged_into)].append(
                (item, (("name", foreign_key.name),))
            )

    def selected(competing: Sequence[tuple[Candidate, SlotValues]], name: str) -> SlotValue | None:
        field, ordered = in_slot_order(competing)
        return resolve(ordered, field).values.get(name)

    placement = Placement(
        present=present,
        relational=frozenset(
            system
            for system, competing in system_kinds.items()
            if system in present and selected(competing, "kind") == SystemKind.relational_database.value
        ),
        named_foreign_keys=frozenset(
            identity for identity, competing in foreign_key_names.items() if selected(competing, "name") is not None
        ),
        fields={dataset: tuple(held) for dataset, held in fields.items()},
        kept=merged_into,
    )
    shapes = [(item, shape_of(item.stored.claim.statement, placement)) for item in kept]
    return Placed(
        shaped=tuple((item, shape) for item, shape in shapes if shape is not None),
        unplaced=tuple(item for item, shape in shapes if shape is None),
        cyclic=cyclic,
        declared=declared,
        placement=placement,
    )


def resolve_slots(
    shaped: Iterable[tuple[Candidate, Shape]],
) -> dict[Target, list[tuple[Resolved, tuple[Candidate, ...]]]]:
    """
    Each slot of each target, resolved in the source order of the field that the statements of its claims give a
    value, with the claims that agree with its values.
    """
    slots: defaultdict[tuple[Target, tuple[str, ...]], list[tuple[Candidate, Slot]]] = defaultdict(list)
    for item, shape in shaped:
        for slot in shape.slots:
            slots[slot.target, tuple(name for name, _ in slot.values)].append((item, slot))
    resolved: defaultdict[Target, list[tuple[Resolved, tuple[Candidate, ...]]]] = defaultdict(list)
    for (target, _), competing in slots.items():
        field, ordered = in_slot_order(competing)
        outcome = resolve([(item, slot.values) for item, slot in ordered], field)
        agreeing = tuple(item for item, _ in ordered if item.stored.claim.id not in outcome.conflicted)
        resolved[target].append((outcome, agreeing))
    return resolved


def home_cycles(resolved: Mapping[Target, Sequence[tuple[Resolved, tuple[Candidate, ...]]]]) -> list[tuple[str, ...]]:
    """
    Each group of open elements whose selected homes lead from each one to each other one, by their keys
    (`cycles_of`). An element whose chain of homes only enters such a group is not in it.
    """
    pairs: list[tuple[str, str]] = []
    for outcomes in resolved.values():
        for outcome, _ in outcomes:
            for value in outcome.values.values():
                match value:
                    case Link(type_name=CustomRelation.open_element_home, end1=home, end2=element):
                        pairs.append((element.qualified_name, home.qualified_name))
                    case Link() | str() | bool() | Custom():
                        pass
                    case _:
                        assert_never(value)
    return cycles_of(pairs)


def closes_home_cycle(value: SlotValue, cyclic: AbstractSet[str]) -> bool:
    """The value is the home link of an open element of a home cycle."""
    match value:
        case Link(type_name=CustomRelation.open_element_home, end2=element):
            return element.qualified_name in cyclic
        case Link() | str() | bool() | Custom():
            return False
        case _:
            assert_never(value)


@dataclass
class TermClaims:
    """The claims of the export that the glossary of a term depends on."""

    declarations: defaultdict[Node, list[Candidate]] = field(default_factory=lambda: defaultdict(list))
    categorizations: list[tuple[Candidate, ConceptCategory]] = field(default_factory=list)


def term_claims(
    shaped: Iterable[tuple[Candidate, Shape]], conflicted: AbstractSet[ClaimId], placement: Placement
) -> TermClaims:
    """The concept declarations that are not in conflict, and every concept category claim."""
    found = TermClaims()
    for item, _ in shaped:
        match item.stored.claim.statement:
            case ConceptDeclaration(ref=ref) if item.stored.claim.id not in conflicted:
                found.declarations[placement.node(ref)].append(item)
            case ConceptCategory() as categorization:
                found.categorizations.append((item, categorization))
            case (
                Declaration()
                | Name()
                | Description()
                | Derivation()
                | Access()
                | Meaning()
                | ConceptRelation()
                | ConceptGlossary()
                | Abbreviation()
                | Usage()
                | KindOfSystem()
                | Owner()
                | PersonRole()
                | Authority()
                | PrimaryKey()
                | ForeignKey()
                | DatasetIndex()
                | ClassificationAssignment()
                | Join()
                | RuleScope()
                | Formula()
                | Gap()
                | OpenFieldValue()
                | OpenRelation()
                | SameAs()
            ):
                pass
            case _:
                assert_never(item.stored.claim.statement)
    return found


def stated_anchor(outcomes: Iterable[tuple[Resolved, tuple[Candidate, ...]]]) -> Link | None:
    """The anchor that the glossary statements of a term resolve to, if any."""
    for outcome, _ in outcomes:
        match outcome.values.get("anchor"):
            case Link() as anchor:
                return anchor
            case None:
                pass
            case str() | bool() | Custom() as value:
                raise TypeError(f"the anchor of a term is a relationship, not the value {value!r}")
            case _ as other:
                assert_never(other)
    return None


def term_anchors(
    declarations: Mapping[Node, Sequence[Candidate]],
    resolved: Mapping[Target, Sequence[tuple[Resolved, tuple[Candidate, ...]]]],
    default_glossaries: Mapping[str, GlossaryRef],
    placement: Placement,
) -> dict[Node, Link]:
    """
    The anchor of each term of the export: the one that its glossary statements give, or else the anchor to the
    default glossary of the project of its best declaration.
    """
    anchors: dict[Node, Link] = {}
    for node, declaring in sorted(declarations.items()):
        stated = stated_anchor(resolved.get(node, ()))
        if stated is None:
            best = min(declaring, key=lambda candidate: Precedence.of(candidate.support, SourceOrder.meaning).steps)
            glossary = placement.node(default_glossaries[best.stored.project])
            stated = Link(StandardRelation.term_anchor, glossary, node)
        anchors[node] = stated
    return anchors


def misfiled_categorizations(
    categorizations: Iterable[tuple[Candidate, ConceptCategory]], anchors: Mapping[Node, Link], placement: Placement
) -> dict[ClaimId, OtherGlossary]:
    """The claims that put a term in a category of a glossary that is not the glossary of the term."""
    misfiled: dict[ClaimId, OtherGlossary] = {}
    for item, categorization in categorizations:
        glossary = anchors[placement.node(categorization.concept)].end1
        if glossary != placement.node(categorization.category.container):
            misfiled[item.stored.claim.id] = OtherGlossary(glossary.qualified_name)
    return misfiled


def default_glossary_specs(default_glossaries: Mapping[str, GlossaryRef], placement: Placement) -> dict[Node, NodeSpec]:
    """The entity of each default glossary, named by the first project id that has it."""
    specs: dict[Node, NodeSpec] = {}
    for project, glossary in sorted(default_glossaries.items()):
        node = placement.node(glossary)
        specs.setdefault(node, NodeSpec(node, attributes=(("name", project),)))
    return specs


def rejected_merges(rejected: Iterable[StoredClaim]) -> list[RejectedMerge]:
    """Each rejected same-as statement, with the time of its latest verdict that rejects it."""
    merges: list[RejectedMerge] = []
    for stored in rejected:
        ends = merge_ends(stored.claim.statement)
        times: list[datetime] = []
        for verdict in stored.verdicts:
            match verdict:
                case Rejected(recorded=recorded):
                    times.append(recorded)
                case Upheld() | UnrecognizedVerdict():
                    pass
                case _ as unreachable:
                    assert_never(unreachable)
        if ends is not None and times:
            merges.append(RejectedMerge(pair=frozenset(key_of(ref) for ref in ends), rejected=max(times)))
    return merges


def export_merges(candidates: Sequence[Candidate], rejected: Iterable[StoredClaim]) -> Merges:
    """The merges of the claims, by the rule that the lookups use."""
    return merges_among(
        (
            (item.stored.claim, Precedence.of(item.support, SourceOrder.meaning))
            for item in candidates
            if item.stored.state.in_force
        ),
        rejected_merges(rejected),
    )


def kept_elements(candidates: Sequence[Candidate], merges: Merges) -> dict[str, NamedRef]:
    """By the key of each merged element, its kept element. The rule merges no classification."""
    refs: dict[str, NamedRef] = {}
    for item in candidates:
        match declared_by(item.stored.claim.statement):
            case ClassificationRef() | None:
                pass
            case (
                SystemRef()
                | CodebaseRef()
                | PartRef()
                | NamespaceRef()
                | DatasetRef()
                | FieldRef()
                | ProcessRef()
                | ConceptRef()
                | RuleRef()
                | GlossaryRef()
                | CategoryRef()
                | PersonRef()
                | OpenRef()
            ) as ref:
                refs.setdefault(key_of(ref), ref)
            case _ as unreachable:
                assert_never(unreachable)
    return {merged: refs[into] for merged, into in merges.kept_of.items() if merged in refs and into in refs}


def merge_entry(claim: Claim, merges: Merges) -> NotExported | InConflict:
    """
    The entry of a same-as statement in force, or of a declaration of a merged element: merged when it joined, a
    container not in force with the missing elements when it names an element that is not declared, and a conflict
    with the cause merge without effect when the rule keeps its elements apart.
    """
    match merges.not_joined.get(claim.id):
        case None:
            return NotExported(claim.id, claim.statement.kind, NotExportedReason.merged)
        case Undeclared(missing=missing):
            return NotExported(claim.id, claim.statement.kind, NotExportedReason.container_not_in_force, missing)
        case Blocked(why=why):
            return InConflict(claim.id, claim.statement.kind, MergeWithoutEffect(why))
        case _ as unreachable:
            assert_never(unreachable)


def build_export(snapshot: StoreSnapshot, release: AtlasRelease) -> AtlasExport:
    """Map the snapshot of a store to its Atlas export."""
    kinds = {DocumentRevision(document.document, document.revision): document.kind for document in snapshot.documents}
    ordered = sorted(snapshot.claims, key=lambda stored: stored.claim.id)
    rejected = [stored for stored in ordered if stored.state is State.rejected]
    standing = standings(stored.claim for stored in ordered if stored.state.in_force)
    supports = supports_of(
        {stored.claim.id: HeldClaim(stored.claim, stored.state, stored.verdicts) for stored in ordered},
        kinds,
        snapshot.speakers,
        standing,
    )
    # The parts of a codebase stay in the atlas: Apache Atlas has no type for them.
    of_parts = [
        stored
        for stored in ordered
        if stored.state is not State.rejected
        and any(
            isinstance(ref, PartRef)
            for ref in (*mentioned_by(stored.claim.statement), declared_by(stored.claim.statement))
        )
    ]
    part_ids = {stored.claim.id for stored in of_parts}
    candidates = [
        Candidate(stored, supports[stored.claim.id])
        for stored in ordered
        if stored.state is not State.rejected and stored.claim.id not in part_ids
    ]
    merges = export_merges(candidates, rejected)
    kept = kept_elements(candidates, merges)
    merging = [
        item
        for item in candidates
        if (item.stored.state.in_force and merge_ends(item.stored.claim.statement) is not None)
        or ((declared := declared_by(item.stored.claim.statement)) is not None and key_of(declared) in kept)
    ]
    merging_ids = {item.stored.claim.id for item in merging}
    placed = place(
        [item for item in candidates if item.stored.claim.id not in merging_ids], snapshot.default_glossaries, kept
    )
    resolved = resolve_slots(placed.shaped)
    # A claim with several slots stays in the export while one of its values is selected or agrees.
    agreeing_claims = {
        item.stored.claim.id for outcomes in resolved.values() for _, agreeing in outcomes for item in agreeing
    }
    in_conflict: dict[ClaimId, ConflictCause] = {
        claim: cause
        for outcomes in resolved.values()
        for outcome, _ in outcomes
        for claim, cause in outcome.conflicted.items()
        if claim not in agreeing_claims
    }
    placement = placed.placement
    terms = term_claims(placed.shaped, in_conflict.keys(), placement)
    anchors = term_anchors(terms.declarations, resolved, snapshot.default_glossaries, placement)
    conflicted: dict[ClaimId, ConflictCause] = {
        **in_conflict,
        **misfiled_categorizations(terms.categorizations, anchors, placement),
        **{item.stored.claim.id: ParentCycle() for item in placed.cyclic},
    }
    exported = [(item, shape) for item, shape in placed.shaped if item.stored.claim.id not in conflicted]

    collected = Collected()
    for item, shape in exported:
        collected.add_claim(item, shape)
    # The claims of the export are decided above: a home cycle leaves out a link, never a claim.
    cycles = home_cycles(resolved)
    cyclic = {key for group in cycles for key in group}
    for target, outcomes in resolved.items():
        for outcome, agreeing in outcomes:
            kept = {name: value for name, value in outcome.values.items() if not closes_home_cycle(value, cyclic)}
            collected.add_resolved(target, kept, agreeing)
    for key, ref in sorted(placed.declared.items()):
        if key not in placement.present:
            continue
        node = placement.node(ref)
        container = container_link(ref, placement)
        if container is not None:
            collected.links[container].extend(collected.declared_by[node])
    for evidence, person in collected.speakers.items():
        if person.qualified_name in placement.present:
            collected.links[Link(CustomRelation.evidence_speakers, evidence, person)].extend(
                collected.declared_by[evidence]
            )
    for item in merging:
        match item.stored.claim.statement:
            case Declaration() as declaration if key_of(declaration.ref) in placement.present:
                into = placement.kept[key_of(declaration.ref)]
                collected.names[placement.node(into)].add(declared_name(declaration))
            case AtlasRecord():
                pass
            case _ as unreachable:
                assert_never(unreachable)
    # A declaration that lost the choice stays out of the export, but the name that it writes is a name of its element.
    for item, _ in placed.shaped:
        match item.stored.claim.statement:
            case NameKeptDeclaration(ref=ref, name=str() as written) | OpenDeclaration(ref=ref, name=written) if (
                item.stored.claim.id in conflicted and key_of(ref) in placement.present
            ):
                collected.names[placement.node(ref)].add(written)
            case AtlasRecord():
                pass
            case _ as unreachable:
                assert_never(unreachable)
    for node, spec in default_glossary_specs(snapshot.default_glossaries, placement).items():
        collected.specs.setdefault(node, spec)
    for anchor in anchors.values():
        collected.links.setdefault(anchor, [])

    nodes = sorted(collected.specs, key=lambda node: (creation_tier(node.type_name), node.qualified_name))
    entities = tuple(entity_of(collected.specs[node], collected) for node in nodes)
    relationships = tuple(relationship_of(link, collected) for link in sorted(collected.links))
    not_exported: list[NotExported | InConflict | NotRecognized] = [
        *(NotRecognized(claim.id, claim.kind, claim.record) for claim in snapshot.unrecognized),
        *(NotExported(stored.claim.id, stored.claim.statement.kind, NotExportedReason.rejected) for stored in rejected),
        *(NotExported(stored.claim.id, stored.claim.statement.kind, NotExportedReason.part) for stored in of_parts),
        *(merge_entry(item.stored.claim, merges) for item in merging),
        *(
            NotExported(
                item.stored.claim.id,
                item.stored.claim.statement.kind,
                NotExportedReason.container_not_in_force,
                tuple(
                    sorted(
                        {
                            key
                            for ref in needed_by(item.stored.claim.statement)
                            if (key := key_of(ref)) not in placement.present
                        }
                    )
                ),
            )
            for item in placed.unplaced
        ),
        *(
            InConflict(item.stored.claim.id, item.stored.claim.statement.kind, conflicted[item.stored.claim.id])
            for item in (*placed.cyclic, *(item for item, _ in placed.shaped))
            if item.stored.claim.id in conflicted
        ),
    ]
    moment = 0 if snapshot.latest is None else int(snapshot.latest.timestamp() * 1000)
    counts: defaultdict[str, int] = defaultdict(int)
    for entity in entities:
        counts[f"entity:{entity.type_name}"] += 1
    return AtlasExport(
        entities=entities,
        relationships=relationships,
        exported=tuple(sorted(item.stored.claim.id for item, _ in exported)),
        not_exported=tuple(sorted(not_exported, key=lambda entry: entry.claim)),
        home_cycles=tuple(cycles),
        info=ExportResult(
            request=ExportRequest(options={"atlasRelease": release.version, "exporter": "data-atlas"}),
            user_name="data-atlas",
            time_stamp=moment,
            change_marker=moment,
            metrics=dict(sorted(counts.items())),
            operation_status=OperationStatus.success,
            source_cluster_name="data-atlas",
        ),
        types=custom_types().model_copy(
            update={
                "classification_defs": tuple(
                    classification_def(type_name, values["name"], values["description"])
                    for type_name, values in sorted(collected.definitions.items())
                )
            }
        ),
    )
