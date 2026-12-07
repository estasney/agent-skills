import json
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import Annotated, Literal, Self, assert_never

from pydantic import Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from agent_skills_mcp.atlas.base import AtlasRecord, Text
from agent_skills_mcp.atlas.refs import (
    CodebaseRef,
    ConceptRef,
    DataRef,
    DatasetRef,
    FieldRef,
    NamespaceRef,
    ProcessRef,
    Ref,
    RuleRef,
    ScopeRef,
    SubjectRef,
    SystemRef,
    container_of,
    key_of,
)


@dataclass(frozen=True)
class SourceCopy:
    """Source copy. Not compared."""


OptionalText = Text | SkipJsonSchema[None]
OptionalCopy = Annotated[OptionalText, SourceCopy()]
type Json = dict[str, Json] | list[Json] | str | int | float | bool | None
type AnyStatement = (
    SystemDeclaration
    | CodebaseDeclaration
    | NamespaceDeclaration
    | DatasetDeclaration
    | FieldDeclaration
    | ProcessDeclaration
    | ConceptDeclaration
    | RuleDeclaration
    | Name
    | Description
    | Derivation
    | Access
    | Meaning
    | ConceptRelation
    | Relationship
    | RuleScope
    | Formula
    | Gap
)
type Statement = Annotated[AnyStatement, Field(discriminator="kind")]


# Not a StrEnum: a `join` member would replace `str.join`. OpenLineage transformation subtypes.
class Transformation(Enum):
    """
    identity: unchanged or renamed.
    transformation: computed row by row.
    aggregation: computed from many rows.
    join: decides rows only.
    group_by: decides rows only.
    filter: decides rows only.
    sort: decides order only.
    window: decides rows or value only.
    conditional: decides value only.
    """

    identity = "identity"
    transformation = "transformation"
    aggregation = "aggregation"
    join = "join"
    group_by = "group_by"
    filter = "filter"
    sort = "sort"
    window = "window"
    conditional = "conditional"

    @property
    def is_direct(self) -> bool:
        """Supplies value."""
        return self in {Transformation.identity, Transformation.transformation, Transformation.aggregation}


class AccessMode(StrEnum):
    read = "read"
    write = "write"


# The members are the SKOS mapping relations.
class Match(StrEnum):
    """
    exact: the same.
    narrower: part of the concept.
    broader: more than the concept.
    related: linked otherwise.
    """

    exact = "exact"
    narrower = "narrower"
    broader = "broader"
    related = "related"


class ConceptRelationKind(StrEnum):
    """
    same_as: one concept under two names.
    narrower_than: each subject instance is an other instance.
    attribute_of: subject is a property of the other.
    related_to: linked otherwise.
    """

    same_as = "same_as"
    narrower_than = "narrower_than"
    attribute_of = "attribute_of"
    related_to = "related_to"


class Cardinality(StrEnum):
    one_to_one = "one_to_one"
    one_to_many = "one_to_many"
    many_to_one = "many_to_one"
    many_to_many = "many_to_many"


class RuleStatus(StrEnum):
    """
    required: readers must apply it.
    holds: data already meets it.
    """

    required = "required"
    holds = "holds"


class Missing(StrEnum):
    derivation = "derivation"
    access = "access"
    meaning = "meaning"


class Cause(StrEnum):
    """
    source_unavailable: source not available.
    decided_at_run_time: built at run time.
    not_parsed: source did not parse.
    unknown_connection: the unit does not show which system the statement runs on.
    """

    source_unavailable = "source_unavailable"
    decided_at_run_time = "decided_at_run_time"
    not_parsed = "not_parsed"
    unknown_connection = "unknown_connection"


class Declaration(AtlasRecord):
    """Declares the thing of `ref`."""


class SystemDeclaration(Declaration):
    kind: Literal["system"]
    ref: SystemRef
    part_of: SystemRef | SkipJsonSchema[None] = Field(
        default=None, description="The system that holds this one, such as the server or platform of a database."
    )

    @model_validator(mode="after")
    def not_own_part(self) -> Self:
        if self.part_of == self.ref:
            raise ValueError("a system cannot be part of itself")
        return self


class CodebaseDeclaration(Declaration):
    kind: Literal["codebase"]
    ref: CodebaseRef


class NamespaceDeclaration(Declaration):
    kind: Literal["namespace"]
    ref: NamespaceRef
    level: OptionalCopy = Field(default=None, description="Such as database or schema.")


class DatasetDeclaration(Declaration):
    """The source defines or uses this dataset."""

    kind: Literal["dataset"]
    ref: DatasetRef = Field(
        description="dataset:<system>/<name>/...: the names from the system down to the dataset, as the system spells them."
    )


class FieldDeclaration(Declaration):
    """The source defines or uses this field."""

    kind: Literal["field"]
    ref: FieldRef
    data_type: OptionalCopy = Field(default=None, description="The type as the system reports it.")


class ProcessDeclaration(Declaration):
    """The source defines or runs this process."""

    kind: Literal["process"]
    ref: ProcessRef = Field(
        description=(
            "In a database: process:system:<system>/<qualified name, split at dots>. In code: "
            "process:codebase:<codebase>/<file path>/<qualified name of function or class>. A file that runs "
            "as a whole: its path alone. A routine a file creates: in its database."
        )
    )


class ConceptDeclaration(Declaration):
    kind: Literal["concept"]
    ref: ConceptRef
    definition: Text


class RuleDeclaration(Declaration):
    """The source states a condition that data must meet or that a reader must apply."""

    kind: Literal["rule"]
    ref: RuleRef
    description: Text = Field(description="What the source says the rule is and why, copied from it.")
    expression: OptionalText = Field(default=None, description="The condition as a query would write it.")


class Name(AtlasRecord):
    """Name, acronym, synonym."""

    kind: Literal["name"]
    subject: Ref
    name: Text


class Description(AtlasRecord):
    """What the source says the subject is."""

    kind: Literal["description"]
    subject: Ref
    text: Text = Field(description="Copied from the source.")


class Derivation(AtlasRecord):
    """The target gets its data from the source. State one per source."""

    kind: Literal["derivation"]
    target: DataRef
    source: DataRef
    transformation: Transformation
    process: ProcessRef | SkipJsonSchema[None] = Field(default=None, description="The process that does it.")
    expression: OptionalCopy = Field(default=None, description="The text that computes the target.")

    @model_validator(mode="after")
    def check_distinct(self) -> Self:
        if self.target == self.source:
            raise ValueError("target and source must differ")
        return self


class Access(AtlasRecord):
    """A process reads or writes a dataset or a field."""

    kind: Literal["access"]
    process: ProcessRef
    asset: DataRef
    mode: AccessMode


class Meaning(AtlasRecord):
    """What asset stores."""

    kind: Literal["meaning"]
    asset: DataRef
    concept: ConceptRef
    match: Match
    restriction: OptionalText = Field(
        default=None,
        description="For a narrower match: the condition that selects the part, as a query would write it.",
    )

    @model_validator(mode="after")
    def check_restriction(self) -> Self:
        if self.restriction is not None and self.match is not Match.narrower:
            raise ValueError("restriction needs match 'narrower'")
        return self


class ConceptRelation(AtlasRecord):
    """How one concept relates to another."""

    kind: Literal["concept_relation"]
    subject: ConceptRef
    relation: ConceptRelationKind
    other: ConceptRef

    @model_validator(mode="after")
    def check_distinct(self) -> Self:
        if self.subject == self.other:
            raise ValueError("subject and other must differ")
        return self


class Relationship(AtlasRecord):
    """Join on paired fields."""

    kind: Literal["relationship"]
    left: tuple[FieldRef, ...] = Field(min_length=1)
    right: tuple[FieldRef, ...] = Field(min_length=1)
    cardinality: Cardinality = Field(description="Left records to right records.")

    @model_validator(mode="after")
    def check_sides(self) -> Self:
        if len(self.left) != len(self.right):
            raise ValueError("left and right must hold the same number of fields")
        if any(len({key_of(field.container) for field in side}) > 1 for side in (self.left, self.right)):
            raise ValueError("the fields of one side must belong to one dataset")
        return self


class RuleScope(AtlasRecord):
    """Where a rule applies."""

    kind: Literal["rule_scope"]
    rule: RuleRef
    scope: ScopeRef
    status: RuleStatus
    having_field: OptionalText = Field(
        default=None,
        description="For a system scope: the rule applies only to datasets that have a field of this name.",
    )

    @model_validator(mode="after")
    def check_having_field(self) -> Self:
        match self.scope:
            case SystemRef():
                return self
            case NamespaceRef() | DatasetRef() | FieldRef():
                if self.having_field is not None:
                    raise ValueError("having_field needs a system scope")
                return self
            case _:
                assert_never(self.scope)


class Formula(AtlasRecord):
    """A concept that is computed, such as a metric."""

    kind: Literal["formula"]
    concept: ConceptRef
    expression: Text = Field(description="The computation as the source writes it.")
    inputs: tuple[FieldRef, ...] = Field(min_length=1, description="The fields that the expression reads.")


class Gap(AtlasRecord):
    """Unit stops. Quote stop."""

    kind: Literal["gap"]
    subject: SubjectRef
    missing: Missing
    cause: Cause


def mentioned_by(statement: AnyStatement) -> tuple[Ref, ...]:
    """Must be declared first."""
    match statement:
        case SystemDeclaration(part_of=SystemRef() as part_of):
            return (part_of,)
        case Declaration():
            container = container_of(statement.ref)
            return () if container is None else (container,)
        case Name() | Description():
            return (statement.subject,)
        case Derivation():
            process = () if statement.process is None else (statement.process,)
            return (statement.target, statement.source, *process)
        case Access():
            return (statement.process, statement.asset)
        case Meaning():
            return (statement.asset, statement.concept)
        case ConceptRelation():
            return (statement.subject, statement.other)
        case Relationship():
            return (*statement.left, *statement.right)
        case RuleScope():
            return (statement.rule, statement.scope)
        case Formula():
            return (statement.concept, *statement.inputs)
        case Gap():
            return (statement.subject,)
        case _:
            assert_never(statement)


def declared_by(statement: AnyStatement) -> Ref | None:
    match statement:
        case Declaration():
            return statement.ref
        case (
            Name()
            | Description()
            | Derivation()
            | Access()
            | Meaning()
            | ConceptRelation()
            | Relationship()
            | RuleScope()
            | Formula()
            | Gap()
        ):
            return None
        case _:
            assert_never(statement)


def undeclared(statements: Iterable[AnyStatement], declared: AbstractSet[str]) -> list[str]:
    """Declared nowhere."""
    batch = list(statements)
    known = declared | {key_of(ref) for statement in batch if (ref := declared_by(statement)) is not None}
    return sorted({key for statement in batch for ref in mentioned_by(statement) if (key := key_of(ref)) not in known})


def comparison_key(statement: AnyStatement) -> str:
    """Text without source copies."""
    copies = {
        name
        for name, info in type(statement).model_fields.items()
        if any(isinstance(marker, SourceCopy) for marker in info.metadata)
    }

    def collapsed(value: Json) -> Json:
        match value:
            case str():
                return " ".join(value.split())
            case dict():
                return {key: collapsed(item) for key, item in value.items()}
            case list():
                return [collapsed(item) for item in value]
            case bool() | int() | float() | None:
                return value
            case _:
                assert_never(value)

    dumped = statement.model_dump(mode="json", exclude_defaults=True, exclude=copies)
    return json.dumps(collapsed(dumped), sort_keys=True)
