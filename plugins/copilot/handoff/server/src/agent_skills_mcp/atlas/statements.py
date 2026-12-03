"""What a claim asserts. One statement type per kind of fact in the domain model.

Physical objects are referred to by object id. Semantic objects are referred to by concept name.
"""

from enum import Enum, StrEnum
from typing import Annotated, Literal, Self, assert_never

from pydantic import Field, model_validator

from agent_skills_mcp.atlas.names import AtlasModel, ClaimId, ConceptName, Name, ObjectId, SystemCode, Text


class Cardinality(StrEnum):
    one_to_one = "one_to_one"
    one_to_many = "one_to_many"
    many_to_one = "many_to_one"
    many_to_many = "many_to_many"


# Operational layer


class SystemStatement(AtlasModel):
    """A system and the names people use for it, such as acronyms, full names and former names.

    Records refer to the system by its key. Lookup resolves any of its names to the key.
    """

    kind: Literal["system"] = "system"
    system: SystemCode
    names: tuple[Text, ...] = Field(min_length=1)
    description: Text | None = None


class ProcessKind(StrEnum):
    service = "service"
    flow = "flow"
    scheduled_job = "scheduled_job"
    procedure = "procedure"
    trigger = "trigger"
    script = "script"


class ProcessStatement(AtlasModel):
    """A process that writes data. This is its definition, not one run of it."""

    kind: Literal["process"] = "process"
    process: ConceptName
    process_kind: ProcessKind
    schedule: Text | None = Field(default=None, description="The schedule as its scheduler states it")
    database_object: ObjectId | None = Field(
        default=None, description="The routine, trigger or scheduler job, for a process that lives in a database"
    )


class FeedStatement(AtlasModel):
    """Data moves from one system to another."""

    kind: Literal["feed"] = "feed"
    source_system: SystemCode
    target_system: SystemCode
    process: ConceptName | None = None
    method: Text = Field(description="How the data moves, such as replication, file transfer or an API call")
    frequency: Text | None = None

    @model_validator(mode="after")
    def check_systems_differ(self) -> Self:
        if self.source_system == self.target_system:
            raise ValueError("a feed connects two different systems")
        return self


class WriteMode(StrEnum):
    insert = "insert"
    update = "update"
    merge = "merge"
    full_reload = "full_reload"
    delete = "delete"


class WriteStatement(AtlasModel):
    kind: Literal["write"] = "write"
    process: ConceptName
    relation: ObjectId
    mode: WriteMode


class OwnedRelationStatement(AtlasModel):
    """A process in the scanned code populates the relation."""

    kind: Literal["owned_relation"] = "owned_relation"
    relation: ObjectId


class UpstreamRelationStatement(AtlasModel):
    """Another system provides the relation, and no source for it is available."""

    kind: Literal["upstream_relation"] = "upstream_relation"
    relation: ObjectId
    provider: SystemCode


# Lineage layer


class Transformation(Enum):
    """OpenLineage column lineage subtypes. Each one belongs to the direct or the indirect type.

    A plain enum, because a string enum member named `join` would hide `str.join`.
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
        """Direct inputs supply the value. Indirect inputs decide which rows or how they combine."""
        match self:
            case Transformation.identity | Transformation.transformation | Transformation.aggregation:
                return True
            case (
                Transformation.join
                | Transformation.group_by
                | Transformation.filter
                | Transformation.sort
                | Transformation.window
                | Transformation.conditional
            ):
                return False
            case _:
                assert_never(self)


class LineageInput(AtlasModel):
    source: ObjectId
    transformation: Transformation
    masking: bool = Field(default=False, description="The step hides or obscures the input value")


class ColumnLineageStatement(AtlasModel):
    """How one output column gets its value."""

    kind: Literal["column_lineage"] = "column_lineage"
    output: ObjectId
    inputs: tuple[LineageInput, ...] = Field(min_length=1)
    process: ConceptName | None = None
    expression: Text | None = Field(default=None, description="The expression that computes the output, where known")


class RelationLineageStatement(AtlasModel):
    """Inputs that affect every column of an output relation, such as a filter or a join. Stored once."""

    kind: Literal["relation_lineage"] = "relation_lineage"
    output: ObjectId
    inputs: tuple[LineageInput, ...] = Field(min_length=1)
    process: ConceptName | None = None
    expression: Text | None = None


class GapReason(StrEnum):
    dynamic_sql = "dynamic_sql"
    no_source = "no_source"
    process_code_unavailable = "process_code_unavailable"
    parse_failure = "parse_failure"


class LineageGapStatement(AtlasModel):
    """The inputs of a column or relation are unknown. A gap is recorded so that it is not read as no lineage."""

    kind: Literal["lineage_gap"] = "lineage_gap"
    target: ObjectId
    reason: GapReason
    detail: Text | None = None


class RowScope(AtlasModel):
    """The notice applies to every column of the relation and everything downstream of it."""

    kind: Literal["rows"] = "rows"


class ColumnScope(AtlasModel):
    """The notice applies to one column and follows its column lineage only."""

    kind: Literal["column"] = "column"
    column: ObjectId


class NoticeStatement(AtlasModel):
    """A business rule that narrows a relationship, inferred from the transformation that applies it."""

    kind: Literal["notice"] = "notice"
    relation: ObjectId = Field(description="The output relation of the narrowing transformation")
    process: ConceptName | None = None
    rule: Text
    scope: Annotated[RowScope | ColumnScope, Field(discriminator="kind")]
    original: Cardinality
    result: Cardinality
    partition_by: tuple[ObjectId, ...] = ()
    order_by: tuple[ObjectId, ...] = ()
    unnarrowed_source: ObjectId = Field(description="The upstream relation that still holds the rows the rule drops")


class ResolutionEffect(StrEnum):
    ends = "ends"
    replaces = "replaces"


class ResolutionStatement(AtlasModel):
    """A downstream transformation ends a notice or a query convention for everything downstream of it.

    The effect `ends` means the step applies or undoes the rule. The effect `replaces` means it applies a different rule.
    """

    kind: Literal["resolution"] = "resolution"
    resolves: ClaimId = Field(description="The notice or query convention claim")
    relation: ObjectId = Field(description="The output relation of the resolving transformation")
    effect: ResolutionEffect
    reason: Text


# Semantic layer


class AttributeRef(AtlasModel):
    entity: ConceptName
    attribute: ConceptName


class EntityStatement(AtlasModel):
    kind: Literal["entity"] = "entity"
    entity: ConceptName
    definition: Text


class AttributeStatement(AtlasModel):
    kind: Literal["attribute"] = "attribute"
    attribute: AttributeRef
    definition: Text


class EntityRelationshipStatement(AtlasModel):
    kind: Literal["entity_relationship"] = "entity_relationship"
    source: ConceptName
    target: ConceptName
    cardinality: Cardinality
    meaning: Text


class PopulationStatement(AtlasModel):
    """A named subset of an entity, defined by a rule."""

    kind: Literal["population"] = "population"
    entity: ConceptName
    population: ConceptName
    rule: Text
    predicate: Text | None = Field(default=None, description="The rule as a SQL predicate, where it can be written")
    within: ConceptName | None = Field(default=None, description="The population this one is a subset of")


class CodeLabel(AtlasModel):
    code: Name
    label: Text


class CodeSet(AtlasModel):
    kind: Literal["code_set"] = "code_set"
    codes: tuple[CodeLabel, ...] = Field(min_length=1)


class Unit(AtlasModel):
    kind: Literal["unit"] = "unit"
    unit: Text


class ValueFormat(AtlasModel):
    kind: Literal["format"] = "format"
    pattern: Text


class ValueDomainStatement(AtlasModel):
    kind: Literal["value_domain"] = "value_domain"
    domain: ConceptName
    spec: Annotated[CodeSet | Unit | ValueFormat, Field(discriminator="kind")]


class CodePair(AtlasModel):
    source_code: Name
    target_code: Name


class ValueMappingStatement(AtlasModel):
    """Codes of one value domain mapped to codes of another."""

    kind: Literal["value_mapping"] = "value_mapping"
    source_domain: ConceptName
    target_domain: ConceptName
    pairs: tuple[CodePair, ...] = Field(min_length=1)


class GlossaryStatement(AtlasModel):
    """A term people use, with SKOS labels."""

    kind: Literal["glossary"] = "glossary"
    term: ConceptName
    preferred_label: Text
    alternative_labels: tuple[Text, ...] = ()
    hidden_labels: tuple[Text, ...] = Field(default=(), description="Misspellings and codes that should still match")
    broader: tuple[ConceptName, ...] = ()
    definition: Text | None = None


class MetricStatement(AtlasModel):
    """One definition of a metric. Several definitions of one metric can coexist."""

    kind: Literal["metric"] = "metric"
    metric: ConceptName
    expression: Text
    inputs: tuple[ObjectId, ...] = Field(min_length=1)
    definition: Text | None = None


class StandardMetricStatement(AtlasModel):
    """The user marks one metric definition as the standard one."""

    kind: Literal["standard_metric"] = "standard_metric"
    metric: ConceptName
    definition: ClaimId


class ConventionKind(StrEnum):
    soft_delete = "soft_delete"
    tenant = "tenant"
    current_effective_date = "current_effective_date"
    test_data_exclusion = "test_data_exclusion"
    other = "other"


class RelationConventionScope(AtlasModel):
    kind: Literal["relation"] = "relation"
    relation: ObjectId
    columns: tuple[ObjectId, ...] = Field(
        min_length=1, description="Columns the predicate reads. A downstream filter on them ends the convention"
    )


class ColumnNameConventionScope(AtlasModel):
    """Every relation in the system that has a column with this name. A candidate until checked per relation."""

    kind: Literal["column_name"] = "column_name"
    system: SystemCode
    column: Name


class QueryConventionStatement(AtlasModel):
    """Queries must apply a predicate unless they ask otherwise, such as a soft delete filter.

    It applies downstream along lineage too, until a step filters on the predicate columns or a resolution ends it.
    """

    kind: Literal["query_convention"] = "query_convention"
    convention: ConventionKind
    scope: Annotated[RelationConventionScope | ColumnNameConventionScope, Field(discriminator="kind")]
    predicate: Text
    population: ConceptName | None = Field(default=None, description="The population the predicate selects")


class JoinStatement(AtlasModel):
    """Two relations join on these columns, with this cardinality. Each source of evidence is its own claim."""

    kind: Literal["join"] = "join"
    left: tuple[ObjectId, ...] = Field(min_length=1)
    right: tuple[ObjectId, ...] = Field(min_length=1)
    cardinality: Cardinality

    @model_validator(mode="after")
    def check_column_pairs(self) -> Self:
        if len(self.left) != len(self.right):
            raise ValueError(f"left has {len(self.left)} columns and right has {len(self.right)}")
        return self


# Denotation


class TimeBasis(StrEnum):
    current = "current"
    as_of = "as_of"
    full_history = "full_history"
    effective_dated = "effective_dated"


class Freshness(AtlasModel):
    refresh_frequency: Text | None = None
    maximum_latency: Text | None = None


class RelationDenotationStatement(AtlasModel):
    """What one row of a relation represents."""

    kind: Literal["relation_denotation"] = "relation_denotation"
    relation: ObjectId
    entity: ConceptName
    grain: tuple[ConceptName, ...] = Field(min_length=1, description="The entities one row represents")
    population: ConceptName | None = None


class ColumnDenotationStatement(AtlasModel):
    """The business attribute a column holds, and the qualifiers that tell copies of it apart."""

    kind: Literal["column_denotation"] = "column_denotation"
    column: ObjectId
    attribute: AttributeRef
    population: ConceptName | None = None
    value_domain: ConceptName | None = None
    time_basis: TimeBasis = TimeBasis.current
    freshness: Freshness | None = None


class SystemOfRecordStatement(AtlasModel):
    kind: Literal["system_of_record"] = "system_of_record"
    attribute: AttributeRef
    system: SystemCode


class KeyIssuerStatement(AtlasModel):
    """The system that issues the values of a key column. Columns with the same issuer and key can join."""

    kind: Literal["key_issuer"] = "key_issuer"
    column: ObjectId
    issuer: SystemCode
    key: ConceptName


class SystemOwnershipTarget(AtlasModel):
    kind: Literal["system"] = "system"
    system: SystemCode


class ObjectOwnershipTarget(AtlasModel):
    kind: Literal["object"] = "object"
    object: ObjectId


class OwnershipStatement(AtlasModel):
    """Stated once at the highest level it covers. It applies to every object that level contains, unless a statement
    on a contained object replaces it."""

    kind: Literal["ownership"] = "ownership"
    target: Annotated[SystemOwnershipTarget | ObjectOwnershipTarget, Field(discriminator="kind")]
    owner: Text
    role: Text | None = None


type Statement = Annotated[
    SystemStatement
    | ProcessStatement
    | FeedStatement
    | WriteStatement
    | OwnedRelationStatement
    | UpstreamRelationStatement
    | ColumnLineageStatement
    | RelationLineageStatement
    | LineageGapStatement
    | NoticeStatement
    | ResolutionStatement
    | EntityStatement
    | AttributeStatement
    | EntityRelationshipStatement
    | PopulationStatement
    | ValueDomainStatement
    | ValueMappingStatement
    | GlossaryStatement
    | MetricStatement
    | StandardMetricStatement
    | QueryConventionStatement
    | JoinStatement
    | RelationDenotationStatement
    | ColumnDenotationStatement
    | SystemOfRecordStatement
    | KeyIssuerStatement
    | OwnershipStatement,
    Field(discriminator="kind"),
]
