import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_skills_mcp.atlas.apache.custom import CustomEntity, CustomRelation
from agent_skills_mcp.atlas.apache.gaps import gap_report
from agent_skills_mcp.atlas.apache.mapping import AtlasExport, NotExportedReason, StoredClaim
from agent_skills_mcp.atlas.apache.validate import CustomAttributeLimits, validate
from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import Claim, Person, Reason, Rejected, Report, Script, State
from agent_skills_mcp.atlas.merges import MergedElement, MergeStatement, resolve_merges
from agent_skills_mcp.atlas.precedence import Precedence
from agent_skills_mcp.atlas.sources import SourceOrder, SourcePlace
from agent_skills_mcp.atlas.statements import AuthorityLevel
from tests.atlas_db import fill
from tests.atlas_payloads import Payload, concept, dataset, field, parse, rule, rule_scope, system
from tests.conftest import ToolCaller
from tests.test_atlas_export import ends, entity, exported, held, reasons, registry, relationships


def at(minutes: int) -> datetime:
    return datetime(2026, 12, 1, tzinfo=UTC) + timedelta(minutes=minutes)


def stated(payload: Payload, minutes: int = 0, origin: str = "the data team") -> Claim:
    """A claim with a report as evidence. The origin `user` makes it a decision of the user."""
    return Claim.record(
        parse(payload),
        Report(kind="report", origin=origin, content="stated in a meeting"),
        Script(kind="script", name="test"),
        at(minutes),
    )


def same_as(merged: Payload, kept: Payload) -> Payload:
    return {"kind": "same_as", "merged": merged, "kept": kept}


def merge(claim: str, merged: str, kept: str, *, by_person: bool = False, minutes: int = 0) -> MergeStatement:
    return MergeStatement(
        claim=ClaimId(claim),
        merged=merged,
        kept=kept,
        precedence=Precedence(
            by_person=by_person,
            state=State.unverified,
            source=SourcePlace.of(None, SourceOrder.meaning),
            authority=AuthorityLevel.unknown,
            recorded=at(minutes),
            claim=ClaimId(claim),
        ),
    )


def element(key: str, mentions: int = 1, minutes: int = 0) -> MergedElement:
    known_kind = None if key.startswith("table:") else key.split(":", 1)[0]
    return MergedElement(key=key, known_kind=known_kind, mentions=mentions, declared=at(minutes))


def elements(*held: MergedElement) -> dict[str, MergedElement]:
    return {item.key: item for item in held}


def test_a_chain_of_merges_leads_to_one_kept_element() -> None:
    """
    Arrange: a is the same as b, and b is the same as c; c is mentioned most.
    Act: resolve the merges.
    Assert: a and b are both merged into c.
    """
    merges = resolve_merges(
        [merge("c-1", "concept:a", "concept:b"), merge("c-2", "concept:b", "concept:c")],
        elements(element("concept:a"), element("concept:b"), element("concept:c", mentions=3)),
    )

    assert merges.kept_of == {"concept:a": "concept:c", "concept:b": "concept:c"}
    assert merges.group("concept:a") == ("concept:c", "concept:a", "concept:b")


def test_the_element_that_more_statements_mention_is_kept_whatever_the_direction_an_agent_wrote() -> None:
    """
    Arrange: a statement that no person stated merges buyer into customer; buyer is mentioned more often.
    Act: resolve the merges.
    Assert: buyer is kept.
    """
    merges = resolve_merges(
        [merge("c-1", "concept:buyer", "concept:customer")],
        elements(element("concept:buyer", mentions=4), element("concept:customer", mentions=1)),
    )

    assert merges.kept("concept:customer") == "concept:buyer"


def test_the_earliest_declaration_is_kept_when_the_counts_are_equal() -> None:
    """
    Arrange: two persons with equal counts; ann-lee was declared first.
    Act: resolve the merges.
    Assert: ann-lee is kept.
    """
    merges = resolve_merges(
        [merge("c-1", "person:ann-lee", "person:ann")],
        elements(element("person:ann", minutes=5), element("person:ann-lee", minutes=1)),
    )

    assert merges.kept("person:ann") == "person:ann-lee"


def test_a_user_decision_decides_the_kept_element_first() -> None:
    """
    Arrange: the user merges buyer into customer; buyer is mentioned more often and was declared first.
    Act: resolve the merges.
    Assert: customer is kept.
    """
    merges = resolve_merges(
        [merge("c-1", "concept:buyer", "concept:customer", by_person=True)],
        elements(element("concept:buyer", mentions=9), element("concept:customer", minutes=3)),
    )

    assert merges.kept("concept:buyer") == "concept:customer"


def test_a_cycle_of_user_merges_does_not_fail_and_the_earlier_merge_holds() -> None:
    """
    Arrange: the user merges a into b, and later b into a.
    Act: resolve the merges.
    Assert: one group, and the earlier direction holds: b is kept.
    """
    merges = resolve_merges(
        [
            merge("c-2", "concept:b", "concept:a", by_person=True, minutes=1),
            merge("c-1", "concept:a", "concept:b", by_person=True),
        ],
        elements(element("concept:a"), element("concept:b")),
    )

    assert merges.kept_of == {"concept:a": "concept:b"}
    assert merges.joined_by == {"concept:b": ("c-1", "c-2")}


def test_an_open_element_merges_into_the_known_element_it_stands_for() -> None:
    """
    Arrange: an open element table:crm/customer is the same as the dataset; the open element is mentioned more.
    Act: resolve the merges.
    Assert: the dataset is kept, as a known element comes before an open one.
    """
    merges = resolve_merges(
        [merge("c-1", "dataset:crm/customer", "table:crm/customer")],
        elements(element("dataset:crm/customer"), element("table:crm/customer", mentions=5)),
    )

    assert merges.kept("table:crm/customer") == "dataset:crm/customer"


def test_a_group_never_joins_two_known_kinds_through_an_open_element() -> None:
    """
    Arrange: an open element is the same as a dataset, and later the same as a field.
    Act: resolve the merges.
    Assert: the dataset holds the open element; the field stays apart.
    """
    merges = resolve_merges(
        [
            merge("c-1", "table:crm/customer", "dataset:crm/customer"),
            merge("c-2", "table:crm/customer", "field:crm/customer/id", minutes=1),
        ],
        elements(element("table:crm/customer"), element("dataset:crm/customer"), element("field:crm/customer/id")),
    )

    assert merges.kept_of == {"table:crm/customer": "dataset:crm/customer"}
    assert merges.kept("field:crm/customer/id") == "field:crm/customer/id"


def test_a_merge_of_an_element_that_is_not_declared_has_no_effect() -> None:
    """
    Arrange: a statement names a concept that no declaration in force holds.
    Act: resolve the merges.
    Assert: no merge.
    """
    merges = resolve_merges([merge("c-1", "concept:gone", "concept:customer")], elements(element("concept:customer")))

    assert merges.kept_of == {}


@pytest.mark.parametrize(
    ("merged", "kept"),
    [
        pytest.param(dataset("crm", "customer"), field("crm", "customer", "id"), id="a dataset and a field"),
        pytest.param(concept("buyer"), concept("buyer"), id="an element and itself"),
    ],
)
def test_a_same_as_of_two_known_kinds_or_of_one_element_does_not_parse(merged: Payload, kept: Payload) -> None:
    """
    Arrange: a same-as statement whose ends are of two known kinds, or one element.
    Act: parse it.
    Assert: it does not parse.
    """
    with pytest.raises(ValidationError):
        parse(same_as(merged, kept))


def build_merged_atlas() -> list[Claim]:
    """
    Two tables of one warehouse that are one table, merged: orders_old into orders, which more statements mention. A
    rule scope, a derivation and a description each name the merged table only. Customer and buyer are one concept.
    """
    return [
        stated({"kind": "system", "ref": system("dw")}),
        stated({"kind": "dataset", "ref": dataset("dw", "orders")}),
        stated({"kind": "dataset", "ref": dataset("dw", "orders_old")}, minutes=1),
        stated({"kind": "dataset", "ref": dataset("dw", "raw_orders")}),
        stated({"kind": "description", "subject": dataset("dw", "orders"), "text": "One row per order."}),
        stated({"kind": "description", "subject": dataset("dw", "orders"), "text": "Orders of the shop."}, 1),
        stated({"kind": "description", "subject": dataset("dw", "orders_old"), "text": "Orders before 2020."}),
        *(
            stated({"kind": "name", "subject": dataset("dw", "orders"), "name": name})
            for name in ("order", "sale", "buy")
        ),
        stated({"kind": "rule", "ref": rule("live"), "description": "Read live rows only."}),
        stated(rule_scope("live", dataset("dw", "orders_old"), "required")),
        stated(
            {
                "kind": "derivation",
                "target": dataset("dw", "orders_old"),
                "source": dataset("dw", "raw_orders"),
                "transformation": "identity",
            }
        ),
        stated(same_as(dataset("dw", "orders_old"), dataset("dw", "orders")), minutes=2),
        stated({"kind": "concept", "ref": concept("customer"), "definition": "A party that buys."}),
        stated({"kind": "concept", "ref": concept("buyer"), "definition": "Who buys."}),
        stated(
            {
                "kind": "meaning",
                "asset": dataset("dw", "orders_old"),
                "concept": concept("buyer"),
                "match": "related",
            }
        ),
        stated(same_as(concept("buyer"), concept("customer")), origin="user"),
    ]


@pytest.fixture
def merged_atlas(data_dir: Path) -> Path:
    fill(data_dir, claims=build_merged_atlas())
    return data_dir


@pytest.mark.usefixtures("merged_atlas")
def test_a_lookup_by_the_merged_key_finds_the_kept_element_and_says_so(call_tool: ToolCaller) -> None:
    """
    Arrange: orders_old is merged into orders, which more statements mention.
    Act: look up orders_old.
    Assert: the first line says that it is merged into orders; the same-as claim shows with its support; the
    descriptions of both elements are in the answer.
    """
    text = call_tool("atlas_about", {"key": "dataset:dw/orders_old"})

    assert (
        text.splitlines()[0]
        == "dataset:dw/orders_old is merged into dataset:dw/orders: the lines below are about dataset:dw/orders"
    )
    assert "dataset:dw/orders_old is the same as dataset:dw/orders | " in text
    assert "Orders before 2020." in text
    assert "One row per order." in text


@pytest.mark.usefixtures("merged_atlas")
def test_a_lookup_by_the_kept_key_names_the_elements_merged_into_it(call_tool: ToolCaller) -> None:
    """
    Arrange: orders_old is merged into orders.
    Act: look up orders.
    Assert: a line names orders_old as merged into it, and the derivation of orders_old counts for orders.
    """
    text = call_tool("atlas_about", {"key": "dataset:dw/orders"})

    assert text.splitlines()[0] == "merged into dataset:dw/orders: dataset:dw/orders_old"
    assert "dataset:dw/orders_old <- dataset:dw/raw_orders (identity)" in text


@pytest.mark.usefixtures("merged_atlas")
def test_a_statement_about_the_merged_element_counts_for_the_kept_element_in_a_trace(call_tool: ToolCaller) -> None:
    """
    Arrange: only orders_old has a derivation.
    Act: trace orders upstream.
    Assert: the trace reaches raw_orders.
    """
    text = call_tool("atlas_upstream", {"key": "dataset:dw/orders"})

    assert "step 1: dataset:dw/orders_old <- dataset:dw/raw_orders (identity)" in text


@pytest.mark.usefixtures("merged_atlas")
def test_a_rule_scope_on_the_merged_element_applies_to_the_kept_element(call_tool: ToolCaller) -> None:
    """
    Arrange: only orders_old has the rule live.
    Act: ask for the rules of orders.
    Assert: live is required.
    """
    text = call_tool("atlas_rules", {"key": "dataset:dw/orders"})

    assert "rule:live required" in text


@pytest.mark.usefixtures("merged_atlas")
def test_a_search_shows_the_kept_element_once_with_the_key_that_matched(call_tool: ToolCaller) -> None:
    """
    Arrange: orders_old is merged into orders.
    Act: find 'orders_old'.
    Assert: the line gives orders as the key and names orders_old.
    """
    text = call_tool("atlas_find", {"text": "orders_old", "kind": "dataset"})

    assert text.splitlines()[0].startswith("dataset:dw/orders | dataset:dw/orders_old is merged into it: ")


@pytest.mark.usefixtures("merged_atlas")
def test_a_user_merge_of_concepts_shows_the_meaning_of_the_merged_concept_on_the_kept_one(
    call_tool: ToolCaller,
) -> None:
    """
    Arrange: the user merges buyer into customer; only buyer is stored in orders_old.
    Act: look up the concept buyer.
    Assert: the answer is about customer and lists orders_old under stored in.
    """
    text = call_tool("atlas_concept", {"key": "concept:buyer"})

    assert text.splitlines()[0].startswith("concept:buyer is merged into concept:customer")
    assert "dataset:dw/orders_old" in text.split("stored in:")[1]


def test_a_rejected_merge_has_no_effect(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: the merge of orders_old into orders, rejected by a person.
    Act: look up orders_old.
    Assert: it answers for itself and names no merge.
    """
    claims = build_merged_atlas()
    merge_claim = next(claim for claim in claims if claim.statement.kind == "same_as")
    rejection = Rejected(
        outcome="rejected",
        claim=merge_claim.id,
        producer=Person(kind="person", name="jane"),
        recorded=at(10),
        reason=Reason.wrong_thing,
    )
    fill(data_dir, claims=claims, verdicts=[rejection])

    text = call_tool("atlas_about", {"key": "dataset:dw/orders_old"})

    assert "merged into" not in text
    assert "Orders before 2020." in text
    assert "One row per order." not in text


def test_each_key_stays_in_the_store_after_a_merge(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: orders_old merged into orders.
    Act: look up each key, then declare the merge again through atlas_declare.
    Assert: both keys answer, the store keeps both declarations, and a second same statement adds no claim.
    """
    fill(data_dir, claims=build_merged_atlas())
    for key in ("dataset:dw/orders", "dataset:dw/orders_old"):
        assert call_tool("atlas_about", {"key": key}).count("dataset:dw/orders_old") >= 1
    project = call_tool("atlas_locate", {"working_dir": str(data_dir)})

    text = call_tool(
        "atlas_declare",
        {
            "project": project,
            "statements": [same_as(dataset("dw", "orders_old"), dataset("dw", "orders"))],
            "origin": "user",
            "content": "orders_old is orders",
            "agent": "atlas",
            "model": "test",
        },
    )

    assert "1" in text.splitlines()[0]
    after = call_tool("atlas_about", {"key": "dataset:dw/orders_old"})
    assert after.splitlines()[0].startswith("dataset:dw/orders_old is merged into dataset:dw/orders")


def merged_export() -> tuple[AtlasExport, list[StoredClaim]]:
    """The merged atlas with a field of the merged table, exported."""
    claims = [
        held(claim)
        for claim in [
            *build_merged_atlas(),
            stated({"kind": "field", "ref": field("dw", "orders_old", "id"), "data_type": "int"}),
        ]
    ]
    return exported(*claims), claims


def test_the_export_writes_one_entity_for_the_kept_element_and_lists_the_merge_as_merged() -> None:
    """
    Arrange: orders_old merged into orders, and buyer merged into customer by the user.
    Act: export.
    Assert: no entity for orders_old or buyer; the same-as claims and the declarations of the merged elements are
    not exported with the reason merged, and no other claim has that reason.
    """
    export, claims = merged_export()

    names = {str(entity.attributes["qualifiedName"]) for entity in export.entities}
    assert {"dataset:dw/orders", "concept:customer"} <= names
    assert not {"dataset:dw/orders_old", "concept:buyer"} & names
    merged = {claim for claim, reason in reasons(export).items() if reason is NotExportedReason.merged}
    expected = {
        stored.claim.id
        for stored in claims
        if stored.claim.statement.kind == "same_as"
        or stored.claim.statement == parse({"kind": "dataset", "ref": dataset("dw", "orders_old")})
        or (stored.claim.statement.kind == "concept" and "buyer" in str(stored.claim.statement))
    }
    assert merged == expected


def test_a_statement_about_the_merged_element_is_exported_on_the_kept_element() -> None:
    """
    Arrange: a field of orders_old, and a rule scope on orders_old.
    Act: export and validate.
    Assert: the field is a column of the orders entity, the name of orders_old is a name of orders, and the export
    passes validation.
    """
    export, _ = merged_export()

    column = entity(export, "field:dw/orders_old/id")
    assert column.type_name == CustomEntity.field
    assert ("dataset:dw/orders", "field:dw/orders_old/id") in {
        ends(link) for link in relationships(export, CustomRelation.dataset_fields)
    }
    assert "orders_old" in json.loads(entity(export, "dataset:dw/orders").custom_attributes["names"])
    assert validate(export.entities, export.relationships, registry(), CustomAttributeLimits()) == ()


def test_the_export_keeps_the_element_that_the_lookups_keep() -> None:
    """
    Arrange: the merged atlas, where more statements mention orders.
    Act: export.
    Assert: the description of orders_old competes with those of orders on the orders entity: one value, and the
    other descriptions are in conflict.
    """
    export, _ = merged_export()

    assert entity(export, "dataset:dw/orders").attributes["description"] == "One row per order."
    assert sum(reason is NotExportedReason.conflict for reason in reasons(export).values()) == 2


def test_a_cycle_of_merges_is_named_in_the_gap_report() -> None:
    """
    Arrange: the user merges a into b, and later b into a.
    Act: export and build the gap report.
    Assert: the report names the cycle once; the export still holds one term.
    """
    claims = [
        held(claim)
        for claim in [
            stated({"kind": "concept", "ref": concept("a")}),
            stated({"kind": "concept", "ref": concept("b")}),
            stated(same_as(concept("a"), concept("b")), minutes=1, origin="user"),
            stated(same_as(concept("b"), concept("a")), minutes=2, origin="user"),
        ]
    ]
    export = exported(*claims)

    report = gap_report(export, (), claims, (), ())

    assert report.merge_cycles == (("concept:a", "concept:b"),)
    assert [
        entity.attributes["qualifiedName"] for entity in export.entities if entity.type_name == "AtlasGlossaryTerm"
    ] == ["concept:b"]


def test_a_stale_merge_is_exported_as_a_relation_of_the_kind_same_as() -> None:
    """
    Arrange: a same-as claim that is stale.
    Act: export.
    Assert: both elements keep their entities, and an open relation of the kind same_as links them.
    """
    claims = [
        held(stated({"kind": "concept", "ref": concept("a")})),
        held(stated({"kind": "concept", "ref": concept("b")})),
        held(stated(same_as(concept("a"), concept("b"))), State.stale),
    ]

    export = exported(*claims)

    relation = entity(export, "open_relation:concept:a#same_as@concept:b")
    assert relation.attributes["kind"] == "same_as"
    assert {"concept:a", "concept:b"} <= {str(entity.attributes["qualifiedName"]) for entity in export.entities}
