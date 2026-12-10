import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from enum import Enum, StrEnum, nonmember
from typing import Annotated, Literal, Self, assert_never

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from agent_skills_mcp.atlas.base import (
    AtlasRecord,
    OpenList,
    OpenName,
    OtherName,
    StoredRecord,
    Text,
    bare_name_form,
    terse_schema,
)
from agent_skills_mcp.atlas.merge_kinds import KindConflict, kind_conflict
from agent_skills_mcp.atlas.refs import (
    AnyRef,
    CategoryRef,
    ClassificationRef,
    ClassifiedRef,
    CodebaseRef,
    ConceptRef,
    DataRef,
    DatasetRef,
    ElementHomeRef,
    FieldRef,
    GlossaryRef,
    InputRef,
    NamedRef,
    NamespaceRef,
    OpenRef,
    OwnedRef,
    PartRef,
    PersonRef,
    ProcessRef,
    Ref,
    RuleRef,
    ScopeRef,
    SystemRef,
    container_of,
    key_of,
    known_kind_hint,
    name_of,
    path_containers,
    unescaped_name,
)


@dataclass(frozen=True)
class SourceCopy:
    """Source copy. Not compared."""


OptionalText = Text | SkipJsonSchema[None]
OptionalCopy = Annotated[OptionalText, SourceCopy()]
type Json = dict[str, Json] | list[Json] | str | int | float | bool | None
type AnyDeclaration = (
    SystemDeclaration
    | CodebaseDeclaration
    | PartDeclaration
    | NamespaceDeclaration
    | DatasetDeclaration
    | FieldDeclaration
    | ProcessDeclaration
    | ConceptDeclaration
    | RuleDeclaration
    | GlossaryDeclaration
    | CategoryDeclaration
    | ClassificationDeclaration
    | PersonDeclaration
    | OpenDeclaration
)
type AnyStatement = (
    AnyDeclaration
    | Name
    | Description
    | Derivation
    | Access
    | Meaning
    | ConceptRelation
    | ConceptGlossary
    | ConceptCategory
    | Abbreviation
    | Usage
    | KindOfSystem
    | Owner
    | PersonRole
    | Authority
    | PrimaryKey
    | ForeignKey
    | DatasetIndex
    | ClassificationAssignment
    | Relationship
    | RuleScope
    | Formula
    | Gap
    | OpenFieldValue
    | OpenRelation
    | SameAs
)
type Statement = Annotated[AnyStatement, Field(discriminator="kind")]


# Not a StrEnum: a `join` member would replace `str.join`. OpenLineage transformation subtypes.
class Transformation(Enum):
    """
    identity: unchanged or renamed.
    transformation: row by row.
    aggregation: from many rows.
    join, group_by, filter: rows only.
    sort: order only.
    window: rows or value only.
    conditional: value only.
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


# Each value reads as a sentence: subject <value> other.
class ConceptRelationKind(StrEnum):
    """
    related_to: linked otherwise.
    synonym: same meaning.
    antonym: opposite meaning.
    preferred_term: use subject, not other.
    replacement: subject replaces other.
    translation: subject is other in another language.
    narrower_than: subject is a kind of other.
    valid_value: subject is a value of other.
    attribute_of: subject is a property of other.
    same_as: subject is merged into other.
    distinct_from: subject and other are not one concept.
    """

    related = "related_to"
    synonym = "synonym"
    antonym = "antonym"
    preferred_term = "preferred_term"
    replacement = "replacement"
    translation = "translation"
    parent_concept = "narrower_than"
    valid_value = "valid_value"
    attribute = "attribute_of"
    same_as = "same_as"
    distinct = "distinct_from"


class SystemKind(StrEnum):
    """
    relational_database: tables.
    file_store: files or objects.
    message_stream: topics or queues.
    interface: an API.
    application: a program with its own data.
    """

    relational_database = "relational_database"
    file_store = "file_store"
    message_stream = "message_stream"
    interface = "interface"
    application = "application"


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
    unknown_connection: system not shown.
    """

    source_unavailable = "source_unavailable"
    decided_at_run_time = "decided_at_run_time"
    not_parsed = "not_parsed"
    unknown_connection = "unknown_connection"


# The open lists: a known name with its own behaviour, or any other name in one form.
type TransformationName = Annotated[Transformation | OtherName, OpenList(Transformation)]
type ConceptRelationName = Annotated[ConceptRelationKind | OtherName, OpenList(ConceptRelationKind)]
type SystemKindName = Annotated[SystemKind | OtherName, OpenList(SystemKind)]
type CauseName = Annotated[Cause | OtherName, OpenList(Cause)]


class Declaration(AtlasRecord):
    """Declares the thing of `ref`."""


class NameKeptDeclaration(Declaration):
    """
    Declares a thing whose key holds its name whole: a system, a codebase, a concept or a rule. The key holds the
    name in its key form. The declaration keeps the name as the input writes it, when that differs from the key
    form. The key as written gives the name, so the schema shows the name only where a person may give another.
    """

    name: SkipJsonSchema[Text | None] = None

    @model_validator(mode="before")
    @classmethod
    def name_as_written(cls, data: object, info: ValidationInfo) -> object:
        """The name of the key as the input writes it, unless the input gives one. A stored record is as written."""
        try:
            fields = TypeAdapter(dict[str, object]).validate_python(data)
            ref = TypeAdapter(dict[str, object] | str | None).validate_python(fields.get("ref"))
        except ValidationError:
            return data
        match fields.get("kind"), ref:
            case _ if isinstance(info.context, StoredRecord) or "name" in fields:
                return fields
            case str() as kind, str() as key if key.startswith(f"{kind}:"):
                written = unescaped_name(key.removeprefix(f"{kind}:")).strip()
            case str() as kind, dict() if isinstance(named := ref.get(kind), str):
                written = named.strip()
            case _:
                return fields
        form = bare_name_form(written)
        return fields if not form or written == form else fields | {"name": written}


class SystemDeclaration(NameKeptDeclaration):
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


class CodebaseDeclaration(NameKeptDeclaration):
    kind: Literal["codebase"]
    ref: CodebaseRef


def path_prefix(value: str) -> str:
    """
    A folder path or a file path relative to the root of a codebase, with '/' between its names and none at its
    ends. The empty prefix is the whole codebase. A name '..' leaves the codebase and is refused.
    """
    names = [name for name in value.strip().split("/") if name not in ("", ".")]
    if ".." in names:
        raise ValueError("must stay inside the codebase: write a path relative to its root without '..'")
    return "/".join(names)


type PathPrefix = Annotated[str, AfterValidator(path_prefix)]


def prefix_holds(prefix: str, path: str) -> bool:
    """The path is the prefix or lies below it. The empty prefix holds each path."""
    return not prefix or path == prefix or path.startswith(f"{prefix}/")


class PartDeclaration(Declaration):
    """
    A part of a codebase: the files whose path a prefix of the part holds. A file belongs to the part of the
    longest prefix that holds its path.
    """

    kind: Literal["part"]
    ref: PartRef
    prefixes: tuple[PathPrefix, ...] = Field(
        min_length=1,
        description="Folder or file paths relative to the root of the codebase, such as src/billing; '' is the "
        "whole codebase.",
    )

    @model_validator(mode="after")
    def each_prefix_once(self) -> Self:
        if len(set(self.prefixes)) < len(self.prefixes):
            raise ValueError("a prefix must not repeat in one part")
        return self


class NamespaceDeclaration(Declaration):
    kind: Literal["namespace"]
    ref: NamespaceRef
    level: OptionalCopy = Field(default=None, description="Such as database or schema.")


class DatasetDeclaration(Declaration):
    kind: Literal["dataset"]
    ref: DatasetRef = Field(description="dataset:<system>/<name>/...")


class FieldDeclaration(Declaration):
    kind: Literal["field"]
    ref: FieldRef
    data_type: OptionalCopy = Field(default=None, description="As the system reports it.")
    nullable: Annotated[bool | SkipJsonSchema[None], SourceCopy()] = Field(
        default=None, description="False for NOT NULL."
    )
    default_value: OptionalCopy = None


class ProcessDeclaration(Declaration):
    kind: Literal["process"]
    ref: ProcessRef = Field(
        description="process:system:<system>/<name>/... or process:codebase:<codebase>/<path>/<name>/..."
    )


class ConceptDeclaration(NameKeptDeclaration):
    kind: Literal["concept"]
    ref: ConceptRef
    definition: OptionalText = Field(default=None, description="Left out when none is given.")
    name: OptionalText = Field(default=None, description="As written. Without it, the name of the key as written.")


class RuleDeclaration(NameKeptDeclaration):
    kind: Literal["rule"]
    ref: RuleRef
    description: Text = Field(description="The rule and why, copied from the source.")
    expression: OptionalText = Field(default=None, description="The condition as a query would write it.")


class GlossaryDeclaration(Declaration):
    """A vocabulary for one domain."""

    kind: Literal["glossary"]
    ref: GlossaryRef
    name: Text


class CategoryDeclaration(Declaration):
    """Groups terms of its glossary."""

    kind: Literal["category"]
    ref: CategoryRef
    name: Text
    parent: CategoryRef | SkipJsonSchema[None] = Field(default=None, description="In the same glossary.")

    @model_validator(mode="after")
    def check_parent(self) -> Self:
        if self.parent == self.ref:
            raise ValueError("a category cannot be its own parent")
        if self.parent is not None and self.parent.glossary != self.ref.glossary:
            raise ValueError(
                f"the parent must be in glossary:{self.ref.glossary}, the glossary of the category, "
                f"not in glossary:{self.parent.glossary}"
            )
        return self


class ClassificationDeclaration(Declaration):
    """A label for terms and assets."""

    kind: Literal["classification"]
    ref: ClassificationRef
    name: Text
    description: Text


class PersonDeclaration(Declaration):
    """A person who speaks in a source, with the name that the source or the user gives."""

    kind: Literal["person"]
    ref: PersonRef
    name: Text


def name_from_key_schema(schema: dict[str, JsonValue]) -> None:
    """The terse schema, in which the name is optional: the name of the key as written is its value."""
    terse_schema(schema)
    match schema.get("required"):
        case list() as required:
            schema["required"] = [name for name in required if name != "name"]
        case _:
            pass


class OpenDeclaration(Declaration):
    """An element of a kind that no known kind fits. Use a known kind when one fits."""

    model_config = ConfigDict(json_schema_extra=name_from_key_schema)

    kind: Literal["open_element"]
    ref: OpenRef
    name: Text = Field(description="The name as the source writes it. Without it, the name of the key as written.")
    home: ElementHomeRef | SkipJsonSchema[None] = Field(
        default=None,
        description="The system, namespace, dataset, process or open element that holds it.",
    )

    @model_validator(mode="before")
    @classmethod
    def name_as_written(cls, data: object) -> object:
        """The key keeps the name in its one form. The element keeps the name as the input writes it."""
        try:
            fields = TypeAdapter(dict[str, object]).validate_python(data)
        except ValidationError:
            return data
        match fields:
            case {"name": _}:
                return fields
            case {"ref": str() as key} if ":" in key:
                return fields | {"name": unescaped_name(key.split(":", 1)[1]).strip()}
            case {"ref": {"name": str() as name}} | {"ref": OpenRef(name=name)}:
                return fields | {"name": name}
            case _:
                return fields

    @model_validator(mode="after")
    def not_its_own_home(self, info: ValidationInfo) -> Self:
        """An element never holds itself. A stored record is read as stored."""
        match self.home, info.context:
            case OpenRef(), StoredRecord():
                return self
            case OpenRef() as home, _ if home == self.ref:
                raise ValueError(
                    f"{key_of(self.ref)} is its own home: an element is never its own home. Give the system, "
                    "namespace, dataset, process or other open element that holds it, or no home"
                )
            case SystemRef() | NamespaceRef() | DatasetRef() | ProcessRef() | OpenRef() | None, _:
                return self
            case _ as unreachable:
                assert_never(unreachable)


class AuthorityLevel(StrEnum):
    """
    How far the words of a person decide a question, from the most: authoritative, informed, unknown. A person
    without an authority statement is unknown.
    """

    authoritative = "authoritative"
    informed = "informed"
    unknown = "unknown"

    precedence = nonmember((authoritative, informed, unknown))
    """The order of the single-value choice: the speaker with more authority first."""


class PersonRole(AtlasRecord):
    """The role of a person, such as a job title, as the user or the source gives it. One per person."""

    kind: Literal["person_role"]
    subject: PersonRef
    role: Text


class Authority(AtlasRecord):
    """The authority of a person. One per person. Only the user states it."""

    kind: Literal["authority"]
    subject: PersonRef
    authority: AuthorityLevel


class Name(AtlasRecord):
    """Name, acronym, synonym."""

    kind: Literal["name"]
    subject: NamedRef
    name: Text


class Description(AtlasRecord):
    kind: Literal["description"]
    subject: NamedRef
    text: Text = Field(description="Copied from the source.")


class Derivation(AtlasRecord):
    """Target gets data from source. One per source."""

    kind: Literal["derivation"]
    target: DataRef
    source: DataRef
    transformation: TransformationName
    process: ProcessRef | SkipJsonSchema[None] = Field(default=None)
    expression: OptionalCopy = Field(default=None, description="The text that computes the target.")

    @model_validator(mode="after")
    def check_distinct(self) -> Self:
        if self.target == self.source:
            raise ValueError("target and source must differ")
        return self


class Access(AtlasRecord):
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
        description="For narrower: the condition that selects the part.",
    )

    @model_validator(mode="after")
    def check_restriction(self) -> Self:
        if self.restriction is not None and self.match is not Match.narrower:
            raise ValueError("restriction needs match 'narrower'")
        return self


class ConceptRelation(AtlasRecord):
    kind: Literal["concept_relation"]
    subject: ConceptRef
    relation: ConceptRelationName
    other: ConceptRef

    @model_validator(mode="after")
    def check_distinct(self) -> Self:
        if self.subject == self.other:
            raise ValueError("subject and other must differ")
        return self


class ConceptGlossary(AtlasRecord):
    """The glossary that the concept belongs to. Without it, the default glossary of its project."""

    kind: Literal["concept_glossary"]
    concept: ConceptRef
    glossary: GlossaryRef


class ConceptCategory(AtlasRecord):
    """In a category of its glossary."""

    kind: Literal["concept_category"]
    concept: ConceptRef
    category: CategoryRef


class Abbreviation(AtlasRecord):
    """Short form of its name."""

    kind: Literal["abbreviation"]
    concept: ConceptRef
    text: Text = Field(description="Copied from the source.")


class Usage(AtlasRecord):
    """How it is used."""

    kind: Literal["usage"]
    concept: ConceptRef
    text: Text = Field(description="Copied from the source.")


class KindOfSystem(AtlasRecord):
    kind: Literal["system_kind"]
    subject: SystemRef
    system_kind: SystemKindName
    product: OptionalCopy = Field(default=None, description="The database product or platform, such as PostgreSQL.")


class Owner(AtlasRecord):
    """Who owns it."""

    kind: Literal["owner"]
    subject: OwnedRef
    text: Text = Field(description="Copied from the source.")


def key_fields_problem(fields: Sequence[FieldRef]) -> str | None:
    """The fields of one key list belong to one dataset, each once."""
    if len({key_of(field.container) for field in fields}) > 1:
        return "the fields of one list must belong to one dataset"
    if len(set(fields)) < len(fields):
        return "a field must not repeat in one list"
    return None


type KeyFields = Annotated[tuple[FieldRef, ...], Field(min_length=1, description="One dataset, in order.")]


class PrimaryKey(AtlasRecord):
    """Identifies a record."""

    kind: Literal["primary_key"]
    fields: KeyFields

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        problem = key_fields_problem(self.fields)
        if problem is not None:
            raise ValueError(problem)
        return self


class ForeignKey(AtlasRecord):
    """Fields refer to fields of another dataset."""

    kind: Literal["foreign_key"]
    fields: KeyFields
    references: KeyFields
    name: OptionalCopy = Field(default=None, description="The constraint name.")

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        if len(self.fields) != len(self.references):
            raise ValueError("fields and references must hold the same number of fields")
        problem = key_fields_problem(self.fields) or key_fields_problem(self.references)
        if problem is not None:
            raise ValueError(problem)
        return self


class DatasetIndex(AtlasRecord):
    kind: Literal["index"]
    fields: KeyFields
    name: Text
    unique: bool

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        problem = key_fields_problem(self.fields)
        if problem is not None:
            raise ValueError(problem)
        return self


class ClassificationAssignment(AtlasRecord):
    """Puts a declared classification on a concept or asset."""

    kind: Literal["classification_assignment"]
    classification: ClassificationRef
    target: ClassifiedRef
    propagate: bool = Field(default=False, description="Atlas passes it to derived assets.")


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
    kind: Literal["rule_scope"]
    rule: RuleRef
    scope: ScopeRef
    status: RuleStatus
    having_field: OptionalText = Field(
        default=None,
        description="For a system scope: only datasets with a field of this name.",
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
    """A computed concept, such as a metric."""

    kind: Literal["formula"]
    concept: ConceptRef
    expression: Text = Field(description="The computation as the source writes it.")
    inputs: tuple[InputRef, ...] = Field(
        min_length=1,
        description="Fields, or open elements such as the parameters of a routine.",
    )


class Gap(AtlasRecord):
    """Unit stops. Quote stop."""

    kind: Literal["gap"]
    subject: Ref
    missing: Missing
    cause: CauseName


class OpenFieldValue(AtlasRecord):
    """A value of a field that no known statement holds. One value per field of an element of any kind."""

    kind: Literal["open_field"]
    element: Ref
    field_name: OpenName = Field(description="The field name, in short lowercase words.")
    value: Text = Field(description="Copied from the source.")


class OpenRelation(AtlasRecord):
    """Subject relates to other by a kind that no known statement fits. The two can be one element."""

    kind: Literal["open_relation"]
    subject: Ref
    relation: OpenName = Field(description="The kind name of the relation, in short lowercase words.")
    other: Ref
    description: OptionalCopy = Field(default=None, description="What the source says of the relation.")


class SameAs(AtlasRecord):
    """
    Merged and kept are one element. Both are of one kind, or one is an open element that stands for the kind of
    the other. Each statement about the merged element counts for the kept element.
    """

    kind: Literal["same_as"]
    merged: Ref
    kept: Ref

    @model_validator(mode="after")
    def check_ends(self) -> Self:
        if self.merged == self.kept:
            raise ValueError("merged and kept must differ")
        match kind_conflict((self.merged, self.kept)):
            case None:
                return self
            case KindConflict.two_known_kinds:
                raise ValueError(
                    f"a {self.merged.kind} and a {self.kept.kind} are not one element: merge two elements of one "
                    "kind, or an open element and an element that it stands for"
                )
            case KindConflict.known_word_of_another_kind:
                raise ValueError(
                    "the kind name of the open element stands for another kind than the other element: use an open "
                    "element of another kind name, or an element of the kind that it stands for"
                )
            case _ as unreachable:
                assert_never(unreachable)


def mentioned_by(statement: AnyStatement) -> tuple[Ref, ...]:
    """Must be declared first."""
    match statement:
        case SystemDeclaration(part_of=SystemRef() as part_of):
            return (part_of,)
        case CategoryDeclaration(parent=CategoryRef() as parent):
            return (statement.ref.container, parent)
        case OpenDeclaration(home=home):
            return () if home is None else (home,)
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
        case ConceptGlossary():
            return (statement.concept, statement.glossary)
        case ConceptCategory():
            return (statement.concept, statement.category)
        case Abbreviation() | Usage():
            return (statement.concept,)
        case KindOfSystem():
            return (statement.subject,)
        case Owner() | PersonRole() | Authority():
            return (statement.subject,)
        case PrimaryKey() | DatasetIndex():
            return statement.fields
        case ForeignKey():
            return (*statement.fields, *statement.references)
        case ClassificationAssignment():
            return (statement.classification, statement.target)
        case Relationship():
            return (*statement.left, *statement.right)
        case RuleScope():
            return (statement.rule, statement.scope)
        case Formula():
            return (statement.concept, *statement.inputs)
        case Gap():
            return (statement.subject,)
        case OpenFieldValue():
            return (statement.element,)
        case OpenRelation():
            return (statement.subject, statement.other)
        case SameAs():
            return (statement.merged, statement.kept)
        case _:
            assert_never(statement)


def named_concepts(statements: Iterable[AnyStatement]) -> set[str]:
    """The keys of the concepts that the statements mention or declare."""
    named: set[str] = set()
    for statement in statements:
        declared = declared_by(statement)
        refs = (*mentioned_by(statement), *(() if declared is None else (declared,)))
        named.update(key_of(ref) for ref in refs if isinstance(ref, ConceptRef))
    return named


def declared_name(declaration: AnyDeclaration) -> str:
    """The name of the declared thing: the name as written when the declaration keeps one, else the last name of its key."""
    match declaration:
        case (
            OpenDeclaration(name=written)
            | ConceptDeclaration(name=str() as written)
            | SystemDeclaration(name=str() as written)
            | CodebaseDeclaration(name=str() as written)
            | RuleDeclaration(name=str() as written)
        ):
            return written
        case (
            SystemDeclaration()
            | CodebaseDeclaration()
            | PartDeclaration()
            | NamespaceDeclaration()
            | DatasetDeclaration()
            | FieldDeclaration()
            | ProcessDeclaration()
            | ConceptDeclaration()
            | RuleDeclaration()
            | GlossaryDeclaration()
            | CategoryDeclaration()
            | ClassificationDeclaration()
            | PersonDeclaration()
        ):
            return name_of(declaration.ref)
        case _:
            assert_never(declaration)


def declaration_kind(ref: AnyRef) -> str:
    """
    The kind of the statement that declares the thing: the kind of its declaring claims and of its thing row. An open
    element of any kind name has the one kind `open_element`.
    """
    match ref:
        case OpenRef():
            return "open_element"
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
            | ClassificationRef()
            | PersonRef()
        ):
            return ref.kind
        case _:
            assert_never(ref)


def kind_notes(statements: Iterable[AnyStatement]) -> tuple[str, ...]:
    """A note for each open element that the statements name whose kind name is close to a known kind."""
    named = {
        key_of(ref): ref
        for statement in statements
        for ref in (*mentioned_by(statement), *filter(None, (declared_by(statement),)))
    }
    return tuple(
        f"note: {key} is an open element: {hint}"
        for key, ref in sorted(named.items())
        if (hint := known_kind_hint(ref)) is not None
    )


def written_name_notes(statements: Iterable[AnyStatement], held: Mapping[str, AbstractSet[str]]) -> tuple[str, ...]:
    """
    A note for each declaration that writes a name when its key already holds another name that somebody wrote,
    in the atlas or in a declaration before it in the same call: two names with one key form are one element. A
    declaration that writes no name gets none, and one pair of names gets one note.
    """
    written = {key: set(names) for key, names in held.items()}
    notes: list[str] = []
    for statement in statements:
        match statement:
            case NameKeptDeclaration(name=str() as name):
                key = key_of(statement.ref)
                others = sorted(written.setdefault(key, set()) - {name})
                written[key].add(name)
                if others:
                    notes.append(
                        f"note: {key} already holds the written name {', '.join(repr(other) for other in others)}; "
                        f"this declaration writes {name!r}. Both are one {statement.kind} under the one key."
                    )
            case _:
                continue
    return tuple(dict.fromkeys(notes))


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
            | Relationship()
            | RuleScope()
            | Formula()
            | Gap()
            | OpenFieldValue()
            | OpenRelation()
            | SameAs()
        ):
            return None
        case _:
            assert_never(statement)


def declared_on_path(statement: AnyStatement) -> tuple[Ref, ...]:
    """
    The thing that the statement declares, then each container on its key path. A submission that declares the
    thing states the containers that no claim declares (`path_containers`).
    """
    declared = declared_by(statement)
    return () if declared is None else (declared, *path_containers(declared))


def with_refs_renamed[S: AtlasRecord](
    statement: S, renamed: Callable[[dict[str, JsonValue]], dict[str, JsonValue]]
) -> S:
    """
    The statement with each reference in it, innermost first, as `renamed` gives it from its object form. A
    statement whose references all stay is the statement itself.
    """

    def walked(value: JsonValue) -> JsonValue:
        match value:
            case dict():
                return renamed({name: walked(item) for name, item in value.items()})
            case list():
                return [walked(item) for item in value]
            case _:
                return value

    dumped: JsonValue = statement.model_dump(mode="json")
    changed = walked(dumped)
    return statement if changed == dumped else type(statement).model_validate(changed, context=StoredRecord())


def undeclared(statements: Iterable[AnyStatement], declared: AbstractSet[str]) -> list[str]:
    """Declared nowhere."""
    batch = list(statements)
    known = declared | {key_of(ref) for statement in batch if (ref := declared_by(statement)) is not None}
    return sorted({key for statement in batch for ref in mentioned_by(statement) if (key := key_of(ref)) not in known})


def undeclared_home_words(statement: AnyStatement, key: str) -> str | None:
    """
    When `key` is the home of an open element declaration and has the form of an open element key: the problem that
    the home is not declared. It prints the key without escapes and names the key form of each kind of home, so
    that a home of a known kind in another word, such as `table:`, leads to the known kind. None otherwise.
    """
    match statement:
        case OpenDeclaration(home=OpenRef(element_kind=kind, name=name) as home) if key_of(home) == key:
            forms = " or ".join(
                ref_type.key_form for ref_type in (SystemRef, NamespaceRef, DatasetRef, ProcessRef, OpenRef)
            )
            return (
                f"the home {kind}:{name} is not declared: a home must be {forms}, and its declaration comes in the "
                "same call or before"
            )
        case AtlasRecord():
            return None
        case _ as unreachable:
            assert_never(unreachable)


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
