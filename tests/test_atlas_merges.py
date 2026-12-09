import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_skills_mcp.atlas.apache.custom import CustomEntity, CustomRelation
from agent_skills_mcp.atlas.apache.gaps import gap_report
from agent_skills_mcp.atlas.apache.mapping import (
    AtlasExport,
    MergeWithoutEffect,
    NotExported,
    NotExportedReason,
    StoredClaim,
)
from agent_skills_mcp.atlas.apache.validate import CustomAttributeLimits, validate
from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import Agent, Claim, Person, Reason, Rejected, Report, Script, State
from agent_skills_mcp.atlas.merges import (
    Blocked,
    MergeBlock,
    MergedElement,
    MergeStatement,
    RejectedMerge,
    Undeclared,
    merges_among,
    resolve_merges,
)
from agent_skills_mcp.atlas.precedence import Precedence
from agent_skills_mcp.atlas.refs import key_of, stored_ref
from agent_skills_mcp.atlas.sources import SourceOrder, SourcePlace
from agent_skills_mcp.atlas.statements import AuthorityLevel
from tests.atlas_db import fill
from tests.atlas_payloads import Payload, concept, dataset, field, parse, rule, rule_scope, system
from tests.conftest import ToolCaller
from tests.test_atlas_export import causes, ends, entity, exported, held, reasons, registry, relationships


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


def same_as(merged: Payload | str, kept: Payload | str) -> Payload:
    return {"kind": "same_as", "merged": merged, "kept": kept}


def merge(claim: str, merged: str, kept: str, *, by_person: bool = False, minutes: int = 0) -> MergeStatement:
    return MergeStatement(
        claim=ClaimId(claim),
        merged=merged,
        kept=kept,
        precedence=Precedence(
            by_person=by_person,
            decided=at(minutes) if by_person else None,
            state=State.unverified,
            source=SourcePlace.of(None, SourceOrder.meaning),
            authority=AuthorityLevel.unknown,
            recorded=at(minutes),
            claim=ClaimId(claim),
        ),
    )


def precedence_of(claim: Claim) -> Precedence:
    """The place of a claim of no person, from no source, in the usual order."""
    return Precedence(
        by_person=False,
        decided=None,
        state=State.unverified,
        source=SourcePlace.of(None, SourceOrder.meaning),
        authority=AuthorityLevel.unknown,
        recorded=claim.recorded,
        claim=claim.id,
    )


def element(key: str, minutes: int = 0) -> MergedElement:
    return MergedElement(ref=stored_ref(key), declared=at(minutes))


def elements(*held: MergedElement) -> dict[str, MergedElement]:
    return {key_of(item.ref): item for item in held}


def rejected_pair(one: str, other: str, minutes: int = 0) -> RejectedMerge:
    return RejectedMerge(pair=frozenset((one, other)), rejected=at(minutes))


def test_a_chain_of_merges_leads_to_one_kept_element() -> None:
    """
    Arrange: a is the same as b, and b is the same as c; c was declared first.
    Act: resolve the merges.
    Assert: a and b are both merged into c, and the group lists c first.
    """
    merges = resolve_merges(
        [merge("c-1", "concept:a", "concept:b"), merge("c-2", "concept:b", "concept:c")],
        elements(element("concept:a", 2), element("concept:b", 1), element("concept:c")),
        [],
    )

    assert merges.kept_of == {"concept:a": "concept:c", "concept:b": "concept:c"}
    assert merges.group("concept:a") == ("concept:c", "concept:a", "concept:b")


def test_the_earliest_declaration_is_kept_whatever_the_direction_an_agent_wrote() -> None:
    """
    Arrange: a statement that no person stated merges ann-lee into ann; ann-lee was declared first.
    Act: resolve the merges.
    Assert: ann-lee is kept.
    """
    merges = resolve_merges(
        [merge("c-1", "person:ann-lee", "person:ann")],
        elements(element("person:ann", minutes=5), element("person:ann-lee", minutes=1)),
        [],
    )

    assert merges.kept("person:ann") == "person:ann-lee"


def test_more_statements_about_the_other_element_do_not_move_the_kept_element() -> None:
    """
    Arrange: orders declared first, orders_old later, merged by an agent; then many statements about orders_old.
    Act: read the merges from the claims, before and after those statements.
    Assert: orders is kept both times.
    """
    base = [
        stated({"kind": "system", "ref": system("dw")}),
        stated({"kind": "dataset", "ref": dataset("dw", "orders")}),
        stated({"kind": "dataset", "ref": dataset("dw", "orders_old")}, minutes=1),
        stated(same_as(dataset("dw", "orders"), dataset("dw", "orders_old")), minutes=2),
    ]
    more = [
        stated({"kind": "description", "subject": dataset("dw", "orders_old"), "text": text}, minutes=3)
        for text in ("One.", "Two.", "Three.")
    ]

    before = merges_among([(claim, precedence_of(claim)) for claim in base], [])
    after = merges_among([(claim, precedence_of(claim)) for claim in [*base, *more]], [])

    assert before.kept("dataset:dw/orders_old") == "dataset:dw/orders"
    assert after.kept("dataset:dw/orders_old") == "dataset:dw/orders"


def test_a_user_decision_decides_the_kept_element_first() -> None:
    """
    Arrange: the user merges buyer into customer; buyer was declared first.
    Act: resolve the merges.
    Assert: customer is kept.
    """
    merges = resolve_merges(
        [merge("c-1", "concept:buyer", "concept:customer", by_person=True)],
        elements(element("concept:buyer"), element("concept:customer", minutes=3)),
        [],
    )

    assert merges.kept("concept:buyer") == "concept:customer"


def test_of_two_user_merges_in_opposite_directions_the_later_decides() -> None:
    """
    Arrange: the user merges a into b, and later b into a.
    Act: resolve the merges.
    Assert: one group, and the later direction holds: a is kept.
    """
    merges = resolve_merges(
        [
            merge("c-2", "concept:b", "concept:a", by_person=True, minutes=1),
            merge("c-1", "concept:a", "concept:b", by_person=True),
        ],
        elements(element("concept:a"), element("concept:b")),
        [],
    )

    assert merges.kept_of == {"concept:b": "concept:a"}
    assert merges.joined_by == {"concept:a": ("c-1", "c-2")}


def test_an_open_element_merges_into_the_known_element_it_stands_for() -> None:
    """
    Arrange: an open element table:crm/customer is the same as the dataset; the open element was declared first.
    Act: resolve the merges.
    Assert: the dataset is kept, as a known element comes before an open one.
    """
    merges = resolve_merges(
        [merge("c-1", "dataset:crm/customer", "table:crm%2Fcustomer")],
        elements(element("dataset:crm/customer", 1), element("table:crm%2Fcustomer")),
        [],
    )

    assert merges.kept("table:crm%2Fcustomer") == "dataset:crm/customer"


def test_a_group_never_joins_two_known_kinds_through_an_open_element() -> None:
    """
    Arrange: an open element of another kind name is the same as a dataset, and later the same as a field.
    Act: resolve the merges.
    Assert: the dataset holds the open element; the field stays apart, and the second statement says why.
    """
    merges = resolve_merges(
        [
            merge("c-1", "table_type:customer", "dataset:crm/customer"),
            merge("c-2", "table_type:customer", "field:crm/customer/id", minutes=1),
        ],
        elements(element("table_type:customer"), element("dataset:crm/customer"), element("field:crm/customer/id")),
        [],
    )

    assert merges.kept_of == {"table_type:customer": "dataset:crm/customer"}
    assert merges.not_joined == {"c-2": Blocked(MergeBlock.two_known_kinds)}


@pytest.mark.parametrize(
    ("merged", "kept", "outcome"),
    [
        pytest.param("table:customer", "person:ann", "apart", id="a known word and another kind"),
        pytest.param("table:customer", "dataset:crm/customer", "one", id="a known word and its kind"),
        pytest.param("table:customer", "widget:customer", "one", id="a known word and an open element"),
        pytest.param("table_type:customer", "person:ann", "one", id="another kind name and any kind"),
    ],
)
def test_an_open_element_merges_by_the_kind_that_its_kind_name_stands_for(merged: str, kept: str, outcome: str) -> None:
    """
    Arrange: a same-as statement of an open element and another element.
    Act: resolve the merges.
    Assert: it joins when the kind name stands for no kind, or for the kind of the other element.
    """
    merges = resolve_merges([merge("c-1", merged, kept)], elements(element(merged), element(kept)), [])

    joins = outcome == "one"
    assert (merges.kept(merged) == merges.kept(kept)) is joins
    assert merges.not_joined == ({} if joins else {"c-1": Blocked(MergeBlock.known_word_of_another_kind)})


def test_a_merge_of_an_element_that_is_not_declared_has_no_effect() -> None:
    """
    Arrange: a statement names a concept that no declaration in force holds.
    Act: resolve the merges.
    Assert: no merge, and the statement names the missing element.
    """
    merges = resolve_merges(
        [merge("c-1", "concept:gone", "concept:customer")], elements(element("concept:customer")), []
    )

    assert merges.kept_of == {}
    assert merges.not_joined == {"c-1": Undeclared(("concept:gone",))}


def test_two_classifications_are_never_merged() -> None:
    """
    Arrange: a same-as statement of two classifications.
    Act: resolve the merges.
    Assert: no merge, with the cause classifications.
    """
    merges = resolve_merges(
        [merge("c-1", "classification:pii", "classification:personal")],
        elements(element("classification:pii"), element("classification:personal")),
        [],
    )

    assert merges.kept_of == {}
    assert merges.not_joined == {"c-1": Blocked(MergeBlock.classifications)}


@pytest.mark.parametrize("order", [(0, 1), (1, 0)], ids=["ann-a-nn first", "ann.-a-nn first"])
def test_a_rejected_pair_never_ends_in_one_group_through_a_third_element(order: tuple[int, int]) -> None:
    """
    Arrange: ann. and ann are a rejected pair; ann and a-nn, and ann. and a-nn, are each the same.
    Act: resolve the merges, in each order of the two statements.
    Assert: ann and ann. are in two groups; the later statement joins nothing, by the rejected merge.
    """
    statements = [merge("c-1", "person:ann", "person:a-nn"), merge("c-2", "person:ann.", "person:a-nn")]
    first, second = (statements[index] for index in order)
    merges = resolve_merges(
        [
            replace(first, precedence=replace(first.precedence, recorded=at(0))),
            replace(second, precedence=replace(second.precedence, recorded=at(1))),
        ],
        elements(element("person:ann"), element("person:ann."), element("person:a-nn")),
        [rejected_pair("person:ann.", "person:ann")],
    )

    assert merges.kept("person:ann") != merges.kept("person:ann.")
    assert merges.not_joined == {second.claim: Blocked(MergeBlock.rejected_merge)}


def test_a_merge_that_a_person_states_after_the_rejection_joins_the_pair() -> None:
    """
    Arrange: ann. and ann were rejected at minute 1; a person merges them at minute 2, and an agent at minute 3.
    Act: resolve the merges, and again with the rejection at minute 4.
    Assert: the person's later merge joins them; after the later rejection nothing joins them.
    """
    statements = [
        merge("c-1", "person:ann.", "person:ann", by_person=True, minutes=2),
        merge("c-2", "person:ann.", "person:ann", minutes=3),
    ]
    held = elements(element("person:ann"), element("person:ann."))

    joined = resolve_merges(statements, held, [rejected_pair("person:ann.", "person:ann", 1)])
    apart = resolve_merges(statements, held, [rejected_pair("person:ann.", "person:ann", 4)])

    assert joined.kept("person:ann.") == "person:ann"
    assert apart.kept("person:ann.") == "person:ann."


@pytest.mark.parametrize(
    ("merged", "kept"),
    [
        pytest.param(dataset("crm", "customer"), field("crm", "customer", "id"), id="a dataset and a field"),
        pytest.param(concept("buyer"), concept("buyer"), id="an element and itself"),
        pytest.param("table:customer", "person:ann", id="a known word and another kind"),
    ],
)
def test_a_same_as_of_two_known_kinds_or_of_one_element_does_not_parse(
    merged: Payload | str, kept: Payload | str
) -> None:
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
    Assert: a line names orders_old as merged into it, and the derivation of orders_old counts for orders, under the
    key of orders.
    """
    text = call_tool("atlas_about", {"key": "dataset:dw/orders"})

    assert text.splitlines()[0] == "merged into dataset:dw/orders: dataset:dw/orders_old"
    assert "dataset:dw/orders <- dataset:dw/raw_orders (identity)" in text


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
    Assert: the answer is about customer and lists orders, which orders_old is merged into, under stored in.
    """
    text = call_tool("atlas_concept", {"key": "concept:buyer"})

    assert text.splitlines()[0].startswith("concept:buyer is merged into concept:customer")
    assert "related dataset:dw/orders | " in text.split("stored in:")[1]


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
    Assert: the report names the cycle once; the export holds one term, a, by the later merge.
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
    ] == ["concept:a"]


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


def test_a_verifier_rejection_keeps_a_pair_apart_in_the_lookups(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: the persons ann, ann. and a-nn; ann. merged into ann, rejected by a verifier; then ann and ann. each
    merged into a-nn.
    Act: look up ann.
    Assert: ann. is not in the group of ann.
    """
    rejected = stated(same_as("person:ann.", "person:ann"))
    claims = [
        stated({"kind": "person", "ref": "person:ann", "name": "Ann"}),
        stated({"kind": "person", "ref": "person:ann.", "name": "Ann."}),
        stated({"kind": "person", "ref": "person:a-nn", "name": "A nn"}),
        rejected,
        stated(same_as("person:ann", "person:a-nn"), minutes=1),
        stated(same_as("person:ann.", "person:a-nn"), minutes=2),
    ]
    verdict = Rejected(
        outcome="rejected",
        claim=rejected.id,
        producer=Agent(kind="agent", name="atlas-verifier", model="test"),
        recorded=at(0),
        reason=Reason.wrong_thing,
    )
    fill(data_dir, claims=claims, verdicts=[verdict])

    alone = call_tool("atlas_about", {"key": "person:ann."})
    grouped = call_tool("atlas_about", {"key": "person:ann"})

    assert "merged into" not in alone.splitlines()[0]
    assert grouped.splitlines()[0] == "person:ann is merged into person:a-nn: the lines below are about person:a-nn"


def merged_facts_base() -> list[Claim]:
    """Orders and orders_old, merged, with their id fields merged too; the concepts c and c_old, merged."""
    return [
        stated({"kind": "system", "ref": system("dw")}),
        stated({"kind": "dataset", "ref": dataset("dw", "orders")}),
        stated({"kind": "dataset", "ref": dataset("dw", "orders_old")}, minutes=1),
        stated({"kind": "dataset", "ref": dataset("dw", "raw")}),
        stated({"kind": "field", "ref": field("dw", "orders", "id")}),
        stated({"kind": "field", "ref": field("dw", "orders_old", "id")}, minutes=1),
        stated({"kind": "field", "ref": field("dw", "raw", "id")}),
        stated({"kind": "concept", "ref": concept("c"), "definition": "C."}),
        stated({"kind": "concept", "ref": concept("c_old"), "definition": "C."}, minutes=1),
        stated({"kind": "rule", "ref": rule("live"), "description": "Live rows only."}),
        stated(same_as(dataset("dw", "orders_old"), dataset("dw", "orders")), minutes=2),
        stated(same_as(field("dw", "orders_old", "id"), field("dw", "orders", "id")), minutes=2),
        stated(same_as(concept("c_old"), concept("c")), minutes=2),
    ]


def fact_about(kind: str, ref: Payload) -> Payload:
    """One fact of the kind about the element."""
    match kind:
        case "open_field":
            return {"kind": kind, "element": ref, "field_name": "engine", "value": "x"}
        case "rule_scope":
            return rule_scope("live", ref, "required")
        case "gap":
            return {"kind": kind, "subject": ref, "missing": "meaning", "cause": "not_parsed"}
        case "open_relation":
            return {"kind": kind, "subject": ref, "relation": "feeds", "other": dataset("dw", "raw")}
        case _:
            raise ValueError(kind)


def fact_pair(kind: str, kept: Payload, merged: Payload) -> tuple[Payload, ...]:
    """One fact, stated once on the kept element and once on the merged element."""
    return fact_about(kind, kept), fact_about(kind, merged)


@pytest.mark.parametrize(
    ("facts", "prefix"),
    [
        pytest.param(
            fact_pair("open_field", dataset("dw", "orders"), dataset("dw", "orders_old")),
            "open_field:",
            id="open field value",
        ),
        pytest.param(
            fact_pair("rule_scope", dataset("dw", "orders"), dataset("dw", "orders_old")),
            "rule_scope:",
            id="rule scope",
        ),
        pytest.param(fact_pair("gap", dataset("dw", "orders"), dataset("dw", "orders_old")), "gap:", id="gap"),
        pytest.param(
            fact_pair("open_relation", dataset("dw", "orders"), dataset("dw", "orders_old")),
            "open_relation:",
            id="open relation",
        ),
        pytest.param(
            tuple({"kind": "primary_key", "fields": [field("dw", name, "id")]} for name in ("orders", "orders_old")),
            "primary_key:",
            id="primary key",
        ),
        pytest.param(
            tuple(
                {
                    "kind": "formula",
                    "concept": concept(name),
                    "expression": "count(id)",
                    "inputs": [field("dw", "orders", "id")],
                }
                for name in ("c", "c_old")
            ),
            "formula:",
            id="formula",
        ),
        pytest.param(
            tuple(
                {
                    "kind": "relationship",
                    "left": [field("dw", name, "id")],
                    "right": [field("dw", "raw", "id")],
                    "cardinality": "many_to_one",
                }
                for name in ("orders", "orders_old")
            ),
            "join:",
            id="join side",
        ),
        pytest.param(
            tuple(
                {"kind": "foreign_key", "fields": [field("dw", name, "id")], "references": [field("dw", "raw", "id")]}
                for name in ("orders", "orders_old")
            ),
            "foreign_key:",
            id="foreign key",
        ),
        pytest.param(
            tuple(
                {"kind": "index", "fields": [field("dw", name, "id")], "name": "ix", "unique": False}
                for name in ("orders", "orders_old")
            ),
            "index:",
            id="index",
        ),
        pytest.param(
            tuple(
                {
                    "kind": "derivation",
                    "target": dataset("dw", name),
                    "source": dataset("dw", "raw"),
                    "transformation": "identity",
                }
                for name in ("orders", "orders_old")
            ),
            "derivation:",
            id="derivation",
        ),
    ],
)
def test_a_fact_on_the_merged_and_on_the_kept_element_gives_one_entity(facts: tuple[Payload, ...], prefix: str) -> None:
    """
    Arrange: one fact stated on the kept element and on the merged element.
    Act: export.
    Assert: one entity of that fact, and both claims are exported as its support.
    """
    stated_facts = [stated(fact, minutes=3) for fact in facts]
    export = exported(*(held(claim) for claim in [*merged_facts_base(), *stated_facts]))

    names = [str(item.attributes["qualifiedName"]) for item in export.entities]
    assert len([name for name in names if name.startswith(prefix)]) == 1
    assert not {claim.id for claim in stated_facts} & set(reasons(export))


def test_a_primary_key_of_a_merged_table_marks_its_column() -> None:
    """
    Arrange: a relational system; a primary key on the id of orders_old, which is merged into orders.
    Act: export.
    Assert: the column orders_old/id is a primary key column, under the table orders.
    """
    claims = [
        *merged_facts_base()[:7],
        merged_facts_base()[10],
        stated({"kind": "system_kind", "subject": system("dw"), "system_kind": "relational_database"}),
        stated({"kind": "primary_key", "fields": [field("dw", "orders_old", "id")]}, minutes=3),
    ]
    export = exported(*(held(claim) for claim in claims))

    assert entity(export, "field:dw/orders_old/id").attributes["isPrimaryKey"] is True
    assert entity(export, "field:dw/orders/id").attributes["isPrimaryKey"] is False


def test_a_same_as_that_joins_nothing_is_listed_with_why() -> None:
    """
    Arrange: a same-as to a concept that is not declared; a same-as of two classifications; a same-as of a pair
    that a rejected merge keeps apart, through a third concept.
    Act: export, and build the gap report.
    Assert: the first is a container not in force with the missing concept; the second and third are conflicts with
    the cause merge without effect and why; the gap report names no cycle.
    """
    rejected = stated(same_as(concept("b"), concept("a")))
    ghost = stated(same_as(concept("a"), concept("ghost")), minutes=1)
    tags = stated(same_as("classification:pii", "classification:personal"), minutes=1)
    joins = stated(same_as(concept("a"), concept("c")), minutes=1)
    apart = stated(same_as(concept("b"), concept("c")), minutes=2)
    claims = [
        held(claim)
        for claim in [
            stated({"kind": "concept", "ref": concept("a")}),
            stated({"kind": "concept", "ref": concept("b")}),
            stated({"kind": "concept", "ref": concept("c")}),
            stated(
                {"kind": "classification", "ref": "classification:pii", "name": "PII", "description": "Personal data."}
            ),
            stated(
                {
                    "kind": "classification",
                    "ref": "classification:personal",
                    "name": "Personal",
                    "description": "Personal data.",
                }
            ),
            ghost,
            tags,
            joins,
            apart,
        ]
    ]
    rejection = Rejected(
        outcome="rejected",
        claim=rejected.id,
        producer=Person(kind="person", name="jane"),
        recorded=at(0),
        reason=Reason.wrong_thing,
    )
    export = exported(*claims, held(rejected, State.rejected, [rejection]))

    entries = {entry.claim: entry for entry in export.not_exported}
    assert entries[ghost.id] == NotExported(
        ghost.id, "same_as", NotExportedReason.container_not_in_force, ("concept:ghost",)
    )
    assert causes(export)[tags.id] == MergeWithoutEffect(MergeBlock.classifications)
    assert causes(export)[apart.id] == MergeWithoutEffect(MergeBlock.rejected_merge)
    assert reasons(export)[joins.id] is NotExportedReason.merged
    assert gap_report(export, (), claims, (), ()).merge_cycles == ()


def lookup_fixture() -> list[Claim]:
    """Orders_old merged into orders: one description and one meaning on each, a rule and a source on orders_old."""
    return [
        stated({"kind": "system", "ref": system("dw")}),
        stated({"kind": "dataset", "ref": dataset("dw", "orders")}),
        stated({"kind": "dataset", "ref": dataset("dw", "orders_old")}, minutes=1),
        stated({"kind": "dataset", "ref": dataset("dw", "raw")}),
        stated({"kind": "description", "subject": dataset("dw", "orders"), "text": "Same text."}),
        stated({"kind": "description", "subject": dataset("dw", "orders_old"), "text": "Same text."}),
        stated({"kind": "concept", "ref": concept("customer"), "definition": "A party that buys."}),
        *(
            stated(
                {"kind": "meaning", "asset": dataset("dw", name), "concept": concept("customer"), "match": "related"}
            )
            for name in ("orders", "orders_old")
        ),
        stated({"kind": "rule", "ref": rule("live"), "description": "Live rows only."}),
        stated(rule_scope("live", dataset("dw", "orders_old"), "required")),
        stated(
            {
                "kind": "derivation",
                "target": dataset("dw", "orders_old"),
                "source": dataset("dw", "raw"),
                "transformation": "identity",
            }
        ),
        stated(same_as(dataset("dw", "orders_old"), dataset("dw", "orders")), minutes=2),
    ]


def test_atlas_about_renders_the_kept_key_and_gives_equal_facts_one_line(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: orders and orders_old, merged, each with the description 'Same text.'.
    Act: look up orders.
    Assert: one description line, about orders, with both claims.
    """
    claims = lookup_fixture()
    fill(data_dir, claims=claims)

    text = call_tool("atlas_about", {"key": "dataset:dw/orders"})

    (line,) = [line for line in text.splitlines() if "Same text." in line]
    assert line.startswith("dataset:dw/orders: Same text. | ")
    assert claims[4].id in line
    assert claims[5].id in line


def test_a_list_of_contents_names_the_kept_element_once(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: orders_old merged into orders, both in the system dw.
    Act: look up dw.
    Assert: the contents list orders and raw, and not orders_old.
    """
    fill(data_dir, claims=lookup_fixture())

    text = call_tool("atlas_about", {"key": "system:dw"})

    assert text.split("contains:\n")[1].splitlines()[:2] == ["  dataset:dw/orders", "  dataset:dw/raw"]
    assert "dataset:dw/orders_old" not in text


def test_stored_in_of_a_concept_names_the_kept_element_once(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: customer stored in orders and in orders_old, which is merged into orders.
    Act: look up the concept.
    Assert: stored in holds one line, for orders, with both claims.
    """
    claims = lookup_fixture()
    fill(data_dir, claims=claims)

    text = call_tool("atlas_concept", {"key": "concept:customer"})

    stored = text.split("stored in:\n")[1].split("\nnot known:")[0].splitlines()
    assert len(stored) == 1
    assert stored[0].startswith("  related dataset:dw/orders | ")
    assert claims[7].id in stored[0]
    assert claims[8].id in stored[0]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        pytest.param("atlas_rules", {"key": "dataset:dw/orders_old"}, id="rules"),
        pytest.param("atlas_upstream", {"key": "dataset:dw/orders_old"}, id="upstream"),
        pytest.param("atlas_downstream", {"key": "dataset:dw/orders_old"}, id="downstream"),
        pytest.param("atlas_find", {"text": "orders_old", "kind": "dataset"}, id="find"),
        pytest.param("atlas_about", {"key": "dataset:dw/orders_old"}, id="about"),
    ],
)
def test_each_lookup_by_a_merged_key_shows_the_merge_with_its_support(
    tool: str, arguments: dict[str, object], call_tool: ToolCaller, data_dir: Path
) -> None:
    """
    Arrange: orders_old merged into orders, and a derivation from raw into orders_old so that each trace answers.
    Act: call the lookup with the merged key.
    Assert: the answer holds the same-as claim with its support.
    """
    claims = [
        *lookup_fixture(),
        stated(
            {
                "kind": "derivation",
                "target": dataset("dw", "raw"),
                "source": dataset("dw", "orders_old"),
                "transformation": "identity",
            }
        ),
    ]
    fill(data_dir, claims=claims)

    text = call_tool(tool, arguments)

    merge_claim = claims[12].id
    assert f"  dataset:dw/orders_old is the same as dataset:dw/orders | {merge_claim} " in text
