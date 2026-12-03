"""Lineage queries over claims: traces, origins, notices and conventions in effect, writers and upstream systems.

Every function here is pure. The caller chooses which claims to pass, usually the verified ones.
"""

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Self, assert_never

from agent_skills_mcp.atlas.claims import Claim
from agent_skills_mcp.atlas.names import ClaimId, Name, ObjectId, SystemCode
from agent_skills_mcp.atlas.physical import (
    ColumnAddress,
    JobAddress,
    PhysicalObject,
    RelationAddress,
    RoutineAddress,
    SchemaAddress,
    SystemAddress,
    TriggerAddress,
)
from agent_skills_mcp.atlas.statements import (
    AttributeStatement,
    ColumnDenotationStatement,
    ColumnLineageStatement,
    ColumnNameConventionScope,
    ColumnScope,
    CrosswalkStatement,
    EntityRelationshipStatement,
    EntityStatement,
    FeedStatement,
    GlossaryStatement,
    JoinStatement,
    KeyIssuerStatement,
    LineageGapStatement,
    LineageInput,
    MetricStatement,
    NoticeStatement,
    OwnedRelationStatement,
    OwnershipStatement,
    PopulationStatement,
    ProcessStatement,
    QueryConventionStatement,
    RelationConventionScope,
    RelationDenotationStatement,
    RelationLineageStatement,
    ResolutionStatement,
    RowScope,
    StandardMetricStatement,
    SystemOfRecordStatement,
    SystemStatement,
    Transformation,
    UpstreamRelationStatement,
    ValueDomainStatement,
    WriteStatement,
)


@dataclass(frozen=True)
class Cited[S]:
    statement: S
    claim: ClaimId


@dataclass(frozen=True)
class Edge:
    """One input of one lineage claim."""

    output: ObjectId
    source: ObjectId
    transformation: Transformation
    masking: bool
    claim: ClaimId


def edges_of(output: ObjectId, inputs: Iterable[LineageInput], claim: ClaimId) -> list[Edge]:
    return [Edge(output, item.source, item.transformation, item.masking, claim) for item in inputs]


@dataclass(frozen=True)
class LineageGraph:
    objects: Mapping[ObjectId, PhysicalObject]
    children: Mapping[ObjectId, tuple[ObjectId, ...]]
    column_edges: Mapping[ObjectId, tuple[Edge, ...]]
    identity_copies: Mapping[ObjectId, tuple[ObjectId, ...]]
    relation_edges: Mapping[ObjectId, tuple[Edge, ...]]
    relation_sources: Mapping[ObjectId, frozenset[ObjectId]]
    gaps: Mapping[ObjectId, tuple[Cited[LineageGapStatement], ...]]
    upstream_marks: Mapping[ObjectId, tuple[Cited[UpstreamRelationStatement], ...]]
    owned: frozenset[ObjectId]
    writes: Mapping[ObjectId, tuple[Cited[WriteStatement], ...]]
    notices: tuple[Cited[NoticeStatement], ...]
    conventions: tuple[Cited[QueryConventionStatement], ...]
    resolutions: Mapping[ClaimId, tuple[Cited[ResolutionStatement], ...]]

    @classmethod
    def from_claims(cls, claims: Iterable[Claim], objects: Iterable[PhysicalObject]) -> Self:
        registry = {record.id: record for record in objects}
        children: defaultdict[ObjectId, list[ObjectId]] = defaultdict(list)
        for record in registry.values():
            if record.parent is not None:
                children[record.parent].append(record.id)
        column_edges: defaultdict[ObjectId, list[Edge]] = defaultdict(list)
        relation_edges: defaultdict[ObjectId, list[Edge]] = defaultdict(list)
        gaps: defaultdict[ObjectId, list[Cited[LineageGapStatement]]] = defaultdict(list)
        upstream_marks: defaultdict[ObjectId, list[Cited[UpstreamRelationStatement]]] = defaultdict(list)
        owned: set[ObjectId] = set()
        writes: defaultdict[ObjectId, list[Cited[WriteStatement]]] = defaultdict(list)
        notices: list[Cited[NoticeStatement]] = []
        conventions: list[Cited[QueryConventionStatement]] = []
        resolutions: defaultdict[ClaimId, list[Cited[ResolutionStatement]]] = defaultdict(list)
        for claim in claims:
            match claim.statement:
                case ColumnLineageStatement(output=output, inputs=inputs):
                    column_edges[output].extend(edges_of(output, inputs, claim.id))
                case RelationLineageStatement(output=output, inputs=inputs):
                    relation_edges[output].extend(edges_of(output, inputs, claim.id))
                case LineageGapStatement() as gap:
                    gaps[gap.target].append(Cited(gap, claim.id))
                case UpstreamRelationStatement() as mark:
                    upstream_marks[mark.relation].append(Cited(mark, claim.id))
                case OwnedRelationStatement(relation=relation):
                    owned.add(relation)
                case WriteStatement() as write:
                    writes[write.relation].append(Cited(write, claim.id))
                case NoticeStatement() as notice:
                    notices.append(Cited(notice, claim.id))
                case QueryConventionStatement() as convention:
                    conventions.append(Cited(convention, claim.id))
                case ResolutionStatement() as resolution:
                    resolutions[resolution.resolves].append(Cited(resolution, claim.id))
                case (
                    SystemStatement()
                    | ProcessStatement()
                    | FeedStatement()
                    | EntityStatement()
                    | AttributeStatement()
                    | EntityRelationshipStatement()
                    | PopulationStatement()
                    | ValueDomainStatement()
                    | CrosswalkStatement()
                    | GlossaryStatement()
                    | MetricStatement()
                    | StandardMetricStatement()
                    | JoinStatement()
                    | RelationDenotationStatement()
                    | ColumnDenotationStatement()
                    | SystemOfRecordStatement()
                    | KeyIssuerStatement()
                    | OwnershipStatement()
                ):
                    pass
                case _:
                    assert_never(claim.statement)
        identity_copies: defaultdict[ObjectId, list[ObjectId]] = defaultdict(list)
        for edge in (e for es in column_edges.values() for e in es):
            if edge.transformation is Transformation.identity:
                identity_copies[edge.source].append(edge.output)
        relation_sources: defaultdict[ObjectId, set[ObjectId]] = defaultdict(set)
        for edge in [
            *(e for es in column_edges.values() for e in es),
            *(e for es in relation_edges.values() for e in es),
        ]:
            output = relation_of(registry, edge.output)
            source = relation_of(registry, edge.source)
            if output is not None and source is not None and output != source:
                relation_sources[output].add(source)
        return cls(
            objects=registry,
            children={key: tuple(value) for key, value in children.items()},
            column_edges={key: tuple(value) for key, value in column_edges.items()},
            identity_copies={key: tuple(value) for key, value in identity_copies.items()},
            relation_edges={key: tuple(value) for key, value in relation_edges.items()},
            relation_sources={key: frozenset(value) for key, value in relation_sources.items()},
            gaps={key: tuple(value) for key, value in gaps.items()},
            upstream_marks={key: tuple(value) for key, value in upstream_marks.items()},
            owned=frozenset(owned),
            writes={key: tuple(value) for key, value in writes.items()},
            notices=tuple(notices),
            conventions=tuple(conventions),
            resolutions={key: tuple(value) for key, value in resolutions.items()},
        )

    def relation_of(self, object_id: ObjectId) -> ObjectId | None:
        return relation_of(self.objects, object_id)

    def upstream_relations(self, start: ObjectId) -> dict[ObjectId, int]:
        """Relations whose rows reach `start`, each at its fewest lineage steps away. `start` itself is at 0."""
        distances = {start: 0}
        queue = deque([start])
        while queue:
            relation = queue.popleft()
            for source in self.relation_sources.get(relation, frozenset()):
                if source not in distances:
                    distances[source] = distances[relation] + 1
                    queue.append(source)
        return distances

    def with_identity_copies(self, columns: frozenset[ObjectId]) -> frozenset[ObjectId]:
        """The columns and every column downstream that copies one of them unchanged."""
        found = set(columns)
        queue = deque(columns)
        while queue:
            for copy in self.identity_copies.get(queue.popleft(), ()):
                if copy not in found:
                    found.add(copy)
                    queue.append(copy)
        return frozenset(found)

    def is_resolved(self, rule: ClaimId, rule_distance: int, distances: Mapping[ObjectId, int]) -> bool:
        """A resolution ends a rule when it sits between the rule and the reader."""
        return any(
            distances.get(resolution.statement.relation, rule_distance) < rule_distance
            for resolution in self.resolutions.get(rule, ())
        )


def relation_of(objects: Mapping[ObjectId, PhysicalObject], object_id: ObjectId) -> ObjectId | None:
    """The relation an object belongs to: itself for a relation, its parent for a column or trigger."""
    record = objects.get(object_id)
    if record is None:
        return None
    match record.address:
        case RelationAddress():
            return record.id
        case ColumnAddress() | TriggerAddress():
            return record.parent
        case SystemAddress() | SchemaAddress() | RoutineAddress() | JobAddress():
            return None
        case _:
            assert_never(record.address)


@dataclass(frozen=True)
class TraceStep:
    edge: Edge
    depth: int


@dataclass(frozen=True)
class OriginEnd:
    """No lineage reaches the column, and a process writes its relation: the value starts there."""

    column: ObjectId
    writes: tuple[Cited[WriteStatement], ...]


@dataclass(frozen=True)
class UpstreamEnd:
    """The column's relation comes from another system, and no source for it is available."""

    column: ObjectId
    marks: tuple[Cited[UpstreamRelationStatement], ...]


@dataclass(frozen=True)
class GapEnd:
    target: ObjectId
    gap: Cited[LineageGapStatement]


@dataclass(frozen=True)
class UntracedEnd:
    """Nothing in the atlas explains the column: no lineage, no gap, no writer and no upstream mark."""

    column: ObjectId


type TraceEnd = OriginEnd | UpstreamEnd | GapEnd | UntracedEnd


@dataclass(frozen=True)
class Trace:
    column: ObjectId
    steps: tuple[TraceStep, ...]
    relation_steps: tuple[Edge, ...]
    ends: tuple[TraceEnd, ...]


def ends_without_lineage(graph: LineageGraph, column: ObjectId) -> list[TraceEnd]:
    relation = graph.relation_of(column)
    gaps = [*graph.gaps.get(column, ()), *(graph.gaps.get(relation, ()) if relation is not None else ())]
    if gaps:
        return [GapEnd(gap.statement.target, gap) for gap in gaps]
    if relation is not None and relation in graph.upstream_marks:
        return [UpstreamEnd(column, graph.upstream_marks[relation])]
    if relation is not None and relation in graph.writes:
        return [OriginEnd(column, graph.writes[relation])]
    return [UntracedEnd(column)]


def trace_upstream(graph: LineageGraph, column: ObjectId) -> Trace:
    """Walk direct inputs upstream from a column. Indirect inputs are listed but not walked.

    A column that has lineage and also a gap keeps both, so a partial trace says where it is partial.
    """
    steps: list[TraceStep] = []
    ends: list[TraceEnd] = []
    relations: dict[ObjectId, None] = {}
    seen = {column}
    queue = deque([(column, 0)])
    while queue:
        current, depth = queue.popleft()
        relation = graph.relation_of(current)
        if relation is not None:
            relations[relation] = None
        edges = graph.column_edges.get(current, ())
        if not edges:
            ends.extend(ends_without_lineage(graph, current))
            continue
        ends.extend(GapEnd(current, gap) for gap in graph.gaps.get(current, ()))
        for edge in edges:
            steps.append(TraceStep(edge, depth + 1))
            if edge.transformation.is_direct and edge.source not in seen:
                seen.add(edge.source)
                queue.append((edge.source, depth + 1))
    relation_steps = tuple(edge for relation in relations for edge in graph.relation_edges.get(relation, ()))
    return Trace(column, tuple(steps), relation_steps, tuple(ends))


class OriginKind(StrEnum):
    originated = "originated"
    copied = "copied"
    derived = "derived"
    upstream = "upstream"
    unknown = "unknown"


def column_origin(graph: LineageGraph, column: ObjectId) -> OriginKind:
    """Whether a column's value is copied, derived, written from input, or provided by another system."""
    direct = [edge for edge in graph.column_edges.get(column, ()) if edge.transformation.is_direct]
    if direct:
        if all(edge.transformation is Transformation.identity for edge in direct):
            return OriginKind.copied
        return OriginKind.derived
    if graph.column_edges.get(column):
        return OriginKind.derived
    match ends_without_lineage(graph, column)[0]:
        case OriginEnd():
            return OriginKind.originated
        case UpstreamEnd():
            return OriginKind.upstream
        case GapEnd() | UntracedEnd():
            return OriginKind.unknown
        case end:
            assert_never(end)


@dataclass(frozen=True)
class InEffect[S]:
    rule: Cited[S]
    at: ObjectId
    distance: int


def notices_in_effect(graph: LineageGraph, column: ObjectId) -> list[InEffect[NoticeStatement]]:
    """Notices on the lineage path of a column, nearest first. A row notice reaches every column downstream of
    its relation. A column notice reaches only columns that its column flows into."""
    relation = graph.relation_of(column)
    if relation is None:
        return []
    distances = graph.upstream_relations(relation)
    traced = {column} | {step.edge.source for step in trace_upstream(graph, column).steps}
    found: list[InEffect[NoticeStatement]] = []
    for notice in graph.notices:
        distance = distances.get(notice.statement.relation)
        if distance is None or graph.is_resolved(notice.claim, distance, distances):
            continue
        match notice.statement.scope:
            case RowScope():
                found.append(InEffect(notice, notice.statement.relation, distance))
            case ColumnScope(column=scoped) if scoped in traced:
                found.append(InEffect(notice, notice.statement.relation, distance))
            case ColumnScope():
                pass
            case scope:
                assert_never(scope)
    return sorted(found, key=lambda item: item.distance)


def column_name(graph: LineageGraph, object_id: ObjectId) -> Name | None:
    record = graph.objects.get(object_id)
    match record:
        case PhysicalObject(address=ColumnAddress(column=name)):
            return name
        case _:
            return None


def convention_columns(
    graph: LineageGraph, convention: QueryConventionStatement, relation: ObjectId
) -> frozenset[ObjectId] | None:
    """The predicate columns of a convention on a relation, or None when the convention does not cover it."""
    match convention.scope:
        case RelationConventionScope(relation=scoped, columns=columns):
            return frozenset(columns) if scoped == relation else None
        case ColumnNameConventionScope(system=system, column=name):
            record = graph.objects.get(relation)
            if record is None or record.address.system != system:
                return None
            matches = frozenset(
                child for child in graph.children.get(relation, ()) if column_name(graph, child) == name
            )
            return matches or None
        case scope:
            assert_never(scope)


def is_filtered_downstream(
    graph: LineageGraph, columns: frozenset[ObjectId], rule_distance: int, distances: Mapping[ObjectId, int]
) -> bool:
    """A step between the rule and the reader filters on the rule's columns or on unchanged copies of them."""
    filtered = graph.with_identity_copies(columns)
    return any(
        edge.transformation is Transformation.filter and edge.source in filtered
        for output, distance in distances.items()
        if distance < rule_distance
        for edge in graph.relation_edges.get(output, ())
    )


def conventions_in_effect(
    graph: LineageGraph, relations: Iterable[ObjectId]
) -> list[InEffect[QueryConventionStatement]]:
    """Conventions a query that reads these relations must apply, nearest first, each once.

    A convention reaches downstream relations until a step filters on its columns or a resolution ends it.
    """
    nearest: dict[tuple[ClaimId, ObjectId], InEffect[QueryConventionStatement]] = {}
    for read in relations:
        distances = graph.upstream_relations(read)
        for convention in graph.conventions:
            for relation, distance in distances.items():
                columns = convention_columns(graph, convention.statement, relation)
                if columns is None:
                    continue
                if graph.is_resolved(convention.claim, distance, distances):
                    continue
                if is_filtered_downstream(graph, columns, distance, distances):
                    continue
                key = (convention.claim, relation)
                if key not in nearest or distance < nearest[key].distance:
                    nearest[key] = InEffect(convention, relation, distance)
    return sorted(nearest.values(), key=lambda item: item.distance)


@dataclass(frozen=True)
class Writers:
    writes: tuple[Cited[WriteStatement], ...]
    upstream: tuple[Cited[UpstreamRelationStatement], ...]


def writers_of(graph: LineageGraph, relation: ObjectId) -> Writers:
    """The processes that write a relation, or the system that provides it."""
    return Writers(graph.writes.get(relation, ()), graph.upstream_marks.get(relation, ()))


def upstream_systems(graph: LineageGraph) -> dict[SystemCode, frozenset[ObjectId]]:
    """Systems that provide relations whose rows reach an owned relation, with those relations."""
    reached = {relation for owned in graph.owned for relation in graph.upstream_relations(owned)}
    providers: defaultdict[SystemCode, set[ObjectId]] = defaultdict(set)
    for relation in reached:
        for mark in graph.upstream_marks.get(relation, ()):
            providers[mark.statement.provider].add(relation)
    return {system: frozenset(found) for system, found in sorted(providers.items())}
