"""
The domain model. An agent's return must validate against these types, and nothing else enters the atlas.

A field is free text only where it copies its source: a name, an expression, a definition. Each field that
needs a judgment is a reference to a declared thing or a member of a closed list.
"""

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
    """
    Marks an optional field that only copies text of the source, and without which the statement is the same
    statement. Two statements that differ only in such fields state one fact, because two readers copy the same
    source text in different ways. A condition that an agent writes, such as a rule's expression, is not such a
    copy: two conditions that differ are two statements.
    """


OptionalCopy = Annotated[Text | SkipJsonSchema[None], SourceCopy()]


class SystemDeclaration(AtlasRecord):
    kind: Literal["system"]
    ref: SystemRef


class CodebaseDeclaration(AtlasRecord):
    kind: Literal["codebase"]
    ref: CodebaseRef


class DatasetDeclaration(AtlasRecord):
    """The source defines or uses this dataset."""

    kind: Literal["dataset"]
    ref: DatasetRef = Field(
        description="dataset:<system>/<name>/...: the names from the system down to the dataset, as the system spells them."
    )


class FieldDeclaration(AtlasRecord):
    """The source defines or uses this field."""

    kind: Literal["field"]
    ref: FieldRef
    data_type: OptionalCopy = Field(default=None, description="The type as the system reports it.")


class ProcessDeclaration(AtlasRecord):
    """The source defines or runs this process."""

    kind: Literal["process"]
    ref: ProcessRef = Field(
        description=(
            "In a database: process:system:<system>/<qualified name, split at dots>. In code: "
            "process:codebase:<codebase>/<file path>/<qualified name of function or class>. A file that runs "
            "as a whole: its path alone. A routine a file creates: in its database."
        )
    )


class ConceptDeclaration(AtlasRecord):
    kind: Literal["concept"]
    ref: ConceptRef
    definition: Text


class RuleDeclaration(AtlasRecord):
    """The source states a condition that data must meet or that a reader must apply."""

    kind: Literal["rule"]
    ref: RuleRef
    description: Text = Field(description="What the source says the rule is and why, copied from it.")
    expression: Text | SkipJsonSchema[None] = Field(
        default=None, description="The condition as a query would write it."
    )


class Name(AtlasRecord):
    """A name that people or systems use for the subject: a full name, an acronym, a former name, a synonym."""

    kind: Literal["name"]
    subject: Ref
    name: Text


class Description(AtlasRecord):
    """What the source says the subject is."""

    kind: Literal["description"]
    subject: Ref
    text: Text = Field(description="Copied from the source.")


# Not a StrEnum, because a member named `join` would replace `str.join`.
# The members are the OpenLineage transformation subtypes.
class Transformation(Enum):
    """
    How the source takes part in the target. identity: the target is the source unchanged, a rename included.
    transformation: computed from the source row by row. aggregation: computed from many rows of the source.
    The others: the source only decides which rows or which value.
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
        """A direct input supplies the value. An indirect input only decides which rows or which value."""
        return self in {Transformation.identity, Transformation.transformation, Transformation.aggregation}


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


class AccessMode(StrEnum):
    read = "read"
    write = "write"


class Access(AtlasRecord):
    """A process reads or writes a dataset or a field."""

    kind: Literal["access"]
    process: ProcessRef
    asset: DataRef
    mode: AccessMode


# The members are the SKOS mapping relations.
class Match(StrEnum):
    """
    How what the asset stores relates to the concept. exact: the same. narrower: part of what the concept
    covers, such as a filtered copy. broader: more than the concept covers. related: linked, but none of these.
    """

    exact = "exact"
    narrower = "narrower"
    broader = "broader"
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
    restriction: Text | SkipJsonSchema[None] = Field(
        default=None,
        description="For a narrower match: the condition that selects the part, as a query would write it.",
    )

    @model_validator(mode="after")
    def check_restriction(self) -> Self:
        if self.restriction is not None and self.match is not Match.narrower:
            raise ValueError("restriction needs match 'narrower'")
        return self


class ConceptRelationKind(StrEnum):
    """
    narrower_than: each instance of the subject is an instance of the other. attribute_of: the subject is a
    property of the other. related_to: linked, but none of these.
    """

    narrower_than = "narrower_than"
    attribute_of = "attribute_of"
    related_to = "related_to"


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
    """
    required: a reader of the scope must apply the rule. holds: the data in the scope already meets the rule,
    for example because the process that loads it applied the rule. A requirement from upstream ends there.
    """

    required = "required"
    holds = "holds"


class RuleScope(AtlasRecord):
    """Where a rule applies: the scope, what the scope contains and what derives from the scope."""

    kind: Literal["rule_scope"]
    rule: RuleRef
    scope: ScopeRef
    status: RuleStatus
    having_field: Text | SkipJsonSchema[None] = Field(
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
    expression: Text = Field(description="The computation as the source writes it.")
    inputs: tuple[FieldRef, ...] = Field(min_length=1, description="The fields that the expression reads.")


class Missing(StrEnum):
    derivation = "derivation"
    access = "access"
    meaning = "meaning"


class Cause(StrEnum):
    """
    source_unavailable: the code or definition that would show it is not available. decided_at_run_time: the
    source builds it while it runs. not_parsed: the source could not be parsed.
    """

    source_unavailable = "source_unavailable"
    decided_at_run_time = "decided_at_run_time"
    not_parsed = "not_parsed"


class Gap(AtlasRecord):
    """The subject has a derivation, an access or a meaning that the unit does not show. Quote where it stops."""

    kind: Literal["gap"]
    subject: SubjectRef
    missing: Missing
    cause: Cause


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


type Json = dict[str, Json] | list[Json] | str | int | float | bool | None


def comparison_key(statement: AnyStatement) -> str:
    """
    The statement as text without its optional source copies, in which each run of whitespace is one space. Two
    statements that differ only in such a copy, or in the whitespace of a required text such as a description,
    have the same key.
    """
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
