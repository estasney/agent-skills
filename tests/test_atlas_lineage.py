from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath

import pytest

from agent_skills_mcp.atlas.claims import AgentProducer, Claim, Rejected, ScriptProducer, Tier, Verdict, Verified
from agent_skills_mcp.atlas.claims import VerificationMethod as Method
from agent_skills_mcp.atlas.evidence import CodeCitation
from agent_skills_mcp.atlas.lineage import (
    GapEnd,
    LineageGraph,
    OriginKind,
    UpstreamEnd,
    column_origin,
    conventions_in_effect,
    notices_in_effect,
    trace_upstream,
    upstream_systems,
    writers_of,
)
from agent_skills_mcp.atlas.names import ObjectId
from agent_skills_mcp.atlas.physical import ColumnAddress, PhysicalObject, RelationAddress, first_sight_id
from agent_skills_mcp.atlas.state import ClaimState, Visibility, compute_statuses, visible_claims
from agent_skills_mcp.atlas.statements import (
    Cardinality,
    ColumnLineageStatement,
    ColumnNameConventionScope,
    ConventionKind,
    GapReason,
    LineageGapStatement,
    LineageInput,
    NoticeStatement,
    OwnedRelationStatement,
    QueryConventionStatement,
    RelationConventionScope,
    RelationLineageStatement,
    ResolutionEffect,
    ResolutionStatement,
    RowScope,
    Statement,
    Transformation,
    UpstreamRelationStatement,
    WriteMode,
    WriteStatement,
)


@dataclass
class Scenario:
    """Two systems. CRM provides a customer table. The warehouse copies it, derives a column, and builds a view."""

    at: datetime = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    objects: dict[str, PhysicalObject] = field(default_factory=dict)
    claims: list[Claim] = field(default_factory=list)

    def relation(self, key: str, system: str, schema: str, name: str) -> ObjectId:
        address = RelationAddress(system=system, schema_name=schema, relation=name)
        self.objects[key] = PhysicalObject(id=first_sight_id(address), address=address)
        return self.objects[key].id

    def column(self, key: str, relation_key: str, name: str) -> ObjectId:
        parent = self.objects[relation_key]
        match parent.address:
            case RelationAddress(system=system, schema_name=schema, relation=relation):
                address = ColumnAddress(system=system, schema_name=schema, relation=relation, column=name)
            case other:
                raise TypeError(f"{relation_key} is a {other.kind}, not a relation")
        self.objects[key] = PhysicalObject(id=first_sight_id(address), address=address, parent=parent.id)
        return self.objects[key].id

    def claim(self, statement: Statement) -> Claim:
        evidence = CodeCitation(
            repository="warehouse",
            commit="a" * 40,
            path=PurePosixPath("load.sql"),
            start_line=len(self.claims) + 1,
            end_line=len(self.claims) + 1,
            unit_hash="b" * 64,
        )
        claim = Claim.record(statement, evidence, ScriptProducer(script="sql-lineage", version="1"), self.at)
        self.claims.append(claim)
        return claim

    def id(self, key: str) -> ObjectId:
        return self.objects[key].id

    def graph(self) -> LineageGraph:
        return LineageGraph.from_claims(self.claims, self.objects.values())


def copy(source: ObjectId) -> tuple[LineageInput, ...]:
    return (LineageInput(source=source, transformation=Transformation.identity),)


@pytest.fixture
def scenario() -> Scenario:
    s = Scenario()
    crm = s.relation("crm", "CRM", "sales", "customer")
    s.column("crm.id", "crm", "id")
    s.column("crm.name", "crm", "cust_nm")
    s.column("crm.deleted", "crm", "deleted_at")
    dim = s.relation("dim", "DW", "core", "dim_customer")
    s.column("dim.name", "dim", "customer_name")
    s.column("dim.upper", "dim", "name_upper")
    s.column("dim.deleted", "dim", "deleted_at")
    s.column("dim.loaded", "dim", "loaded_at")
    s.column("dim.legacy", "dim", "legacy_code")
    view = s.relation("view", "DW", "core", "v_customer")
    s.column("view.name", "view", "customer_name")

    s.claim(UpstreamRelationStatement(relation=crm, provider="CRM"))
    s.claim(OwnedRelationStatement(relation=dim))
    s.claim(WriteStatement(process="load-customer", relation=dim, mode=WriteMode.merge))
    s.claim(ColumnLineageStatement(output=s.id("dim.name"), inputs=copy(s.id("crm.name"))))
    s.claim(ColumnLineageStatement(output=s.id("dim.deleted"), inputs=copy(s.id("crm.deleted"))))
    s.claim(
        ColumnLineageStatement(
            output=s.id("dim.upper"),
            inputs=(LineageInput(source=s.id("crm.name"), transformation=Transformation.transformation),),
            expression="upper(cust_nm)",
        )
    )
    s.claim(LineageGapStatement(target=s.id("dim.legacy"), reason=GapReason.dynamic_sql))
    s.claim(ColumnLineageStatement(output=s.id("view.name"), inputs=copy(s.id("dim.name"))))
    s.claim(
        RelationLineageStatement(
            output=view,
            inputs=(LineageInput(source=s.id("dim.deleted"), transformation=Transformation.filter),),
        )
    )
    return s


def test_trace_follows_renames_to_the_upstream_system(scenario: Scenario) -> None:
    """
    Arrange: a view column copied from a warehouse column, which copies a renamed CRM column.
    Act: trace the view column upstream.
    Assert: the trace passes both copies, lists the view's filter, and ends at the CRM table's upstream mark.
    """
    trace = trace_upstream(scenario.graph(), scenario.id("view.name"))

    assert [step.edge.source for step in trace.steps] == [scenario.id("dim.name"), scenario.id("crm.name")]
    assert [edge.transformation for edge in trace.relation_steps] == [Transformation.filter]
    match trace.ends:
        case (UpstreamEnd(column=column, marks=(mark,)),):
            assert column == scenario.id("crm.name")
            assert mark.statement.provider == "CRM"
        case other:
            pytest.fail(f"expected one upstream end, got {other}")


@pytest.mark.parametrize(
    ("column", "origin"),
    [
        ("dim.name", OriginKind.copied),
        ("dim.upper", OriginKind.derived),
        ("dim.loaded", OriginKind.originated),
        ("dim.legacy", OriginKind.unknown),
        ("crm.name", OriginKind.upstream),
    ],
)
def test_column_origin(scenario: Scenario, column: str, origin: OriginKind) -> None:
    """
    Arrange: columns that are copied, derived, written with no lineage, behind a gap, and provided by CRM.
    Act: label each column's origin.
    Assert: each label matches how the column gets its value.
    """
    assert column_origin(scenario.graph(), scenario.id(column)) is origin


def test_gap_ends_the_trace_with_its_reason(scenario: Scenario) -> None:
    """
    Arrange: a warehouse column whose lineage is a recorded gap.
    Act: trace it upstream.
    Assert: the trace ends at the gap and keeps its reason.
    """
    trace = trace_upstream(scenario.graph(), scenario.id("dim.legacy"))

    match trace.ends:
        case (GapEnd(gap=gap),):
            assert gap.statement.reason is GapReason.dynamic_sql
        case other:
            pytest.fail(f"expected one gap end, got {other}")


def test_row_notice_reaches_downstream_until_resolved(scenario: Scenario) -> None:
    """
    Arrange: a notice that the warehouse load keeps one row per customer.
    Act: read the notices in effect on the view column, before and after a resolution at the view.
    Assert: the notice is in effect one step upstream, and the resolution ends it.
    """
    notice = scenario.claim(
        NoticeStatement(
            relation=scenario.id("dim"),
            rule="keep the latest address per customer",
            scope=RowScope(),
            original=Cardinality.one_to_many,
            result=Cardinality.one_to_one,
            unnarrowed_source=scenario.id("crm"),
        )
    )

    before = notices_in_effect(scenario.graph(), scenario.id("view.name"))
    scenario.claim(
        ResolutionStatement(
            resolves=notice.id, relation=scenario.id("view"), effect=ResolutionEffect.override, reason="all addresses"
        )
    )
    after = notices_in_effect(scenario.graph(), scenario.id("view.name"))

    assert [(item.rule.claim, item.distance) for item in before] == [(notice.id, 1)]
    assert after == []


def test_soft_delete_convention_flows_until_a_filter_on_a_copy(scenario: Scenario) -> None:
    """
    Arrange: a soft-delete convention on the CRM table. The warehouse copies every row. The view filters on the
    warehouse copy of the delete column.
    Act: read the conventions in effect for the warehouse table and for the view.
    Assert: the warehouse table carries the convention from one step upstream, and the view does not.
    """
    convention = scenario.claim(
        QueryConventionStatement(
            convention=ConventionKind.soft_delete,
            scope=RelationConventionScope(relation=scenario.id("crm"), columns=(scenario.id("crm.deleted"),)),
            predicate="deleted_at is null",
        )
    )
    graph = scenario.graph()

    on_table = conventions_in_effect(graph, [scenario.id("dim")])
    on_view = conventions_in_effect(graph, [scenario.id("view")])

    assert [(item.rule.claim, item.at, item.distance) for item in on_table] == [(convention.id, scenario.id("crm"), 1)]
    assert on_view == []


def test_column_name_convention_covers_matching_relations(scenario: Scenario) -> None:
    """
    Arrange: a convention on every warehouse relation with a deleted_at column.
    Act: read the conventions in effect for the warehouse table.
    Assert: it applies to that table directly.
    """
    convention = scenario.claim(
        QueryConventionStatement(
            convention=ConventionKind.soft_delete,
            scope=ColumnNameConventionScope(system="DW", column="deleted_at"),
            predicate="deleted_at is null",
        )
    )

    found = conventions_in_effect(scenario.graph(), [scenario.id("dim")])

    assert [(item.rule.claim, item.at, item.distance) for item in found] == [(convention.id, scenario.id("dim"), 0)]


def test_writers_and_upstream_systems(scenario: Scenario) -> None:
    """
    Arrange: a warehouse table written by a load process, fed from a CRM table that CRM provides.
    Act: ask for the writers of each table and for the upstream systems in use.
    Assert: the warehouse table names its process, the CRM table names its provider, and CRM is the one upstream
    system.
    """
    graph = scenario.graph()

    warehouse = writers_of(graph, scenario.id("dim"))
    crm = writers_of(graph, scenario.id("crm"))

    assert [write.statement.process for write in warehouse.writes] == ["load-customer"]
    assert [mark.statement.provider for mark in crm.upstream] == ["CRM"]
    assert upstream_systems(graph) == {"CRM": frozenset({scenario.id("crm")})}


def test_latest_verdict_decides_and_visibility_filters(scenario: Scenario) -> None:
    """
    Arrange: one claim verified then rejected, one verified, and the rest with no verdict.
    Act: compute statuses and the claims visible to a verified-only and an unverified-too query.
    Assert: the later rejection wins, and each visibility admits the expected claims.
    """
    first, second = scenario.claims[0], scenario.claims[1]
    verifier = AgentProducer(tier=Tier.top, model="opus", task="verify-1")
    verdicts = [
        Verdict(
            claim=first.id,
            decision=Verified(method=Method.blind_reextraction),
            producer=verifier,
            decided_at=scenario.at,
        ),
        Verdict(
            claim=first.id,
            decision=Rejected(reason="the table is owned"),
            producer=verifier,
            decided_at=scenario.at + timedelta(days=1),
        ),
        Verdict(
            claim=second.id, decision=Verified(method=Method.script_check), producer=verifier, decided_at=scenario.at
        ),
    ]

    statuses = compute_statuses(scenario.claims, verdicts)

    assert statuses[first.id].state is ClaimState.rejected
    assert visible_claims(statuses.values(), Visibility.verified) == [second]
    assert len(visible_claims(statuses.values(), Visibility.unverified_too)) == len(scenario.claims) - 1


def test_verdict_on_unknown_claim_is_an_error(scenario: Scenario) -> None:
    """
    Arrange: a verdict that names a claim id no claim has.
    Act: compute statuses.
    Assert: it raises ValueError and names the id.
    """
    verdict = Verdict(
        claim="c-" + "0" * 16,
        decision=Verified(method=Method.person_confirmed),
        producer=AgentProducer(tier=Tier.top, model="opus", task="verify-1"),
        decided_at=scenario.at,
    )

    with pytest.raises(ValueError, match="c-0000000000000000"):
        compute_statuses(scenario.claims, [verdict])
