"""
The domain model. An agent's return must validate against these types, and nothing else enters the atlas.

A field is free text only where it copies its source: a name, an expression, a definition. Each field that
needs a judgment is a reference to a declared thing or a member of a closed list.
"""

from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from enum import Enum, StrEnum
from typing import Annotated, Literal, Self, assert_never

from pydantic import Field, model_validator

from agent_skills_mcp.atlas.base import AtlasRecord, Text
from agent_skills_mcp.atlas.refs import (
    CodebaseRef,
    ConceptRef,
    DataRef,
    DatasetRef,
    FieldRef,
    ProcessRef,
    Ref,
    RuleRef,
    ScopeRef,
    SystemRef,
    container_of,
    key_of,
)


class SystemDeclaration(AtlasRecord):
    kind: Literal["system"]
    ref: SystemRef


class CodebaseDeclaration(AtlasRecord):
    kind: Literal["codebase"]
    ref: CodebaseRef


class DatasetDeclaration(AtlasRecord):
    kind: Literal["dataset"]
    ref: DatasetRef


class FieldDeclaration(AtlasRecord):
    kind: Literal["field"]
    ref: FieldRef
    data_type: Text | None = Field(default=None, description="The type as the system reports it.")


class ProcessDeclaration(AtlasRecord):
    kind: Literal["process"]
    ref: ProcessRef


class ConceptDeclaration(AtlasRecord):
    kind: Literal["concept"]
    ref: ConceptRef
    definition: Text


class RuleDeclaration(AtlasRecord):
    kind: Literal["rule"]
    ref: RuleRef
    description: Text = Field(description="The business reason for the rule, in plain words.")
    expression: Text | None = Field(default=None, description="The condition as a query would write it.")


class Name(AtlasRecord):
    """A name that people or systems use for the subject: a full name, an acronym, a former name, a synonym."""

    kind: Literal["name"]
    subject: Ref
    name: Text


class Description(AtlasRecord):
    kind: Literal["description"]
    subject: Ref
    text: Text


class Transformation(Enum):
    """
    How an input takes part in an output. These are the OpenLineage transformation subtypes.

    This is not a StrEnum, because a member named `join` would replace `str.join`.
    """

    identity = "identity"
    """The output is the input, unchanged. A rename is an identity."""
    transformation = "transformation"
    """The output is computed from the input, row by row."""
    aggregation = "aggregation"
    """The output is computed from many rows of the input."""
    join = "join"
    group_by = "group_by"
    filter = "filter"
    sort = "sort"
    window = "window"
    conditional = "conditional"

    @property
    def is_direct(self) -> bool:
        """A direct input supplies the value. An indirect input only decides which rows or which value."""
        return self in {Transformation.identity, Transformation.transformation, Transformation.aggregation}


class Derivation(AtlasRecord):
    """The target gets its data from the source. State one per source."""

    kind: Literal["derivation"]
    target: DataRef
    source: DataRef
    transformation: Transformation
    process: ProcessRef | None = Field(default=None, description="The process that does it.")
    expression: Text | None = Field(default=None, description="The source text that computes the target.")

    @model_validator(mode="after")
    def check_distinct(self) -> Self:
        if self.target == self.source:
            raise ValueError("target and source must differ")
        return self


class AccessMode(StrEnum):
    read = "read"
    write = "write"


class Access(AtlasRecord):
    """A process reads or writes a dataset or a field."""

    kind: Literal["access"]
    process: ProcessRef
    asset: DataRef
    mode: AccessMode


class Match(StrEnum):
    """How what the asset stores relates to the concept. These are the SKOS mapping relations."""

    exact = "exact"
    narrower = "narrower"
    """The asset stores part of what the concept covers."""
    broader = "broader"
    """The asset stores more than the concept covers."""
    related = "related"


class Meaning(AtlasRecord):
    """
    What an asset stores. For a dataset: one record stands for one instance of the concept.
    For a field: the value is the concept, or identifies an instance of it.
    """

    kind: Literal["meaning"]
    asset: DataRef
    concept: ConceptRef
    match: Match
    restriction: Text | None = Field(
        default=None,
        description="For a narrower match: the condition that selects the part, as a query would write it.",
    )

    @model_validator(mode="after")
    def check_restriction(self) -> Self:
        if self.restriction is not None and self.match is not Match.narrower:
            raise ValueError("restriction needs match 'narrower'")
        return self


class ConceptRelationKind(StrEnum):
    narrower_than = "narrower_than"
    attribute_of = "attribute_of"
    related_to = "related_to"


class ConceptRelation(AtlasRecord):
    kind: Literal["concept_relation"]
    subject: ConceptRef
    relation: ConceptRelationKind
    other: ConceptRef

    @model_validator(mode="after")
    def check_distinct(self) -> Self:
        if self.subject == self.other:
            raise ValueError("subject and other must differ")
        return self


class Cardinality(StrEnum):
    one_to_one = "one_to_one"
    one_to_many = "one_to_many"
    many_to_one = "many_to_one"
    many_to_many = "many_to_many"


class Relationship(AtlasRecord):
    """Records of two datasets match where each left field equals the right field at the same position."""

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


class RuleStatus(StrEnum):
    required = "required"
    """A reader of the scope must apply the rule."""
    holds = "holds"
    """The data in the scope already satisfies the rule. A requirement from upstream ends here."""


class RuleScope(AtlasRecord):
    """Where a rule applies. It also applies to what the scope contains and to what is derived from the scope."""

    kind: Literal["rule_scope"]
    rule: RuleRef
    scope: ScopeRef
    status: RuleStatus
    having_field: Text | None = Field(
        default=None,
        description="For a system scope: the rule applies only to datasets that have a field of this name.",
    )

    @model_validator(mode="after")
    def check_having_field(self) -> Self:
        match self.scope:
            case SystemRef():
                return self
            case DatasetRef() | FieldRef():
                if self.having_field is not None:
                    raise ValueError("having_field needs a system scope")
                return self
            case _:
                assert_never(self.scope)


class Formula(AtlasRecord):
    """A concept that is computed, such as a metric."""

    kind: Literal["formula"]
    concept: ConceptRef
    expression: Text
    inputs: tuple[FieldRef, ...] = Field(min_length=1)


class Missing(StrEnum):
    derivation = "derivation"
    access = "access"
    meaning = "meaning"


class Cause(StrEnum):
    source_unavailable = "source_unavailable"
    """The code or definition that would show it is not among the sources."""
    decided_at_run_time = "decided_at_run_time"
    """The source builds it while it runs, so the text does not show it."""
    not_parsed = "not_parsed"
    """The reader could not parse the source."""


class Gap(AtlasRecord):
    """Something that the atlas knows it does not know."""

    kind: Literal["gap"]
    subject: DataRef
    missing: Missing
    cause: Cause
    detail: Text | None = None


type Declaration = (
    SystemDeclaration
    | CodebaseDeclaration
    | DatasetDeclaration
    | FieldDeclaration
    | ProcessDeclaration
    | ConceptDeclaration
    | RuleDeclaration
)
type AnyStatement = (
    Declaration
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


def mentioned_by(statement: AnyStatement) -> tuple[Ref, ...]:
    """The things that must be declared before the atlas accepts the statement. A declaration needs its container."""
    match statement:
        case (
            SystemDeclaration()
            | CodebaseDeclaration()
            | DatasetDeclaration()
            | FieldDeclaration()
            | ProcessDeclaration()
            | ConceptDeclaration()
            | RuleDeclaration()
        ):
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
        case (
            SystemDeclaration()
            | CodebaseDeclaration()
            | DatasetDeclaration()
            | FieldDeclaration()
            | ProcessDeclaration()
            | ConceptDeclaration()
            | RuleDeclaration()
        ):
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
    """The keys that the statements mention and that neither the atlas nor the statements themselves declare."""
    batch = list(statements)
    known = declared | {key_of(ref) for statement in batch if (ref := declared_by(statement)) is not None}
    return sorted({key for statement in batch for ref in mentioned_by(statement) if (key := key_of(ref)) not in known})
