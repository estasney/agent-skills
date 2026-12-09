from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import Connection, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.apache.validate import CustomAttributeLimits, validate
from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Inference,
    InferenceMethod,
    Method,
    Passage,
    Person,
    Reason,
    Rejected,
    Report,
    Script,
    State,
    Upheld,
)
from agent_skills_mcp.atlas.index import add_records, describe_dataset, mark_inferences, remove_extracted_claims
from agent_skills_mcp.atlas.precedence import Precedence, Step
from agent_skills_mcp.atlas.sources import DocumentRevision, SourceKind, SourceOrder
from agent_skills_mcp.atlas.support import CitedInference, HeldClaim, Support, UnreadBasis, supports_of
from tests.atlas_db import Atlases, build_test_project, fill
from tests.atlas_payloads import Payload, dataset, field, parse, system
from tests.conftest import ToolCaller
from tests.test_atlas_export import entity, exported, held, registry
from tests.test_atlas_lookup_tools import claims_of, lines_with, recorded


def catalog_claim(payload: Payload, line: int = 1) -> Claim:
    """A claim that the catalog import read in one line of the rows file of the shop."""
    return Claim.record(
        parse(payload),
        Passage(
            kind="passage",
            document="catalog/shop/rows.jsonl",
            revision="0123456789abcdef",
            first_line=line,
            last_line=line,
            quote=f"row {line}",
        ),
        Script(kind="script", name="catalog-import"),
        recorded(),
    )


def reported_claim(payload: Payload) -> Claim:
    return Claim.record(
        parse(payload),
        Report(kind="report", origin="the data team", content="stated in a meeting"),
        Script(kind="script", name="test"),
        recorded(),
    )


def inferred(payload: Payload, rests_on: Sequence[Claim], method: str = "names_and_use", minutes: int = 0) -> Claim:
    """A claim that the reasoner inferred from the claims."""
    return Claim.record(
        parse(payload),
        Inference(
            kind="inference",
            rests_on=tuple(claim.id for claim in rests_on),
            method=InferenceMethod(method),
            reason="the names and the use show it",
        ),
        Agent(kind="agent", name="atlas-reasoner", model="mid"),
        recorded() + timedelta(minutes=minutes),
    )


def shop_claims() -> list[Claim]:
    """A shop system with an orders table, a customers table and their keys, as a catalog states them."""
    return [
        reported_claim({"kind": "system", "ref": system("shop")}),
        catalog_claim({"kind": "dataset", "ref": dataset("shop", "orders")}, 1),
        catalog_claim({"kind": "dataset", "ref": dataset("shop", "customers")}, 2),
        catalog_claim({"kind": "field", "ref": field("shop", "orders", "customer_id"), "data_type": "int"}, 3),
        catalog_claim({"kind": "field", "ref": field("shop", "customers", "customer_id"), "data_type": "int"}, 4),
        catalog_claim({"kind": "primary_key", "fields": [field("shop", "customers", "customer_id")]}, 5),
    ]


def description_of_orders(text: str) -> Payload:
    return {"kind": "description", "subject": dataset("shop", "orders"), "text": text}


def test_an_inference_rests_on_at_least_one_claim_each_once_in_one_order() -> None:
    """
    Arrange: the ids of two claims, in two orders, and an empty list.
    Act: parse inference evidence with each.
    Assert: both orders give one evidence with the ids in order; an empty list and a repeated id are refused.
    """
    first, second = ClaimId("c-0000000000000001"), ClaimId("c-0000000000000002")

    def evidence(rests_on: Sequence[str]) -> Inference:
        return Inference.model_validate(
            {"kind": "inference", "rests_on": list(rests_on), "method": "Names and use", "reason": "shown"}
        )

    assert evidence([second, first]) == evidence([first, second])
    assert evidence([second, first]).rests_on == (first, second)
    assert evidence([first]).method is InferenceMethod.names_and_use
    with pytest.raises(ValidationError):
        evidence([])
    with pytest.raises(ValidationError):
        evidence([first, first])


@pytest.mark.parametrize("order", list(SourceOrder))
def test_an_inference_comes_after_every_source_kind_in_each_order(order: SourceOrder) -> None:
    """
    Arrange: a description of a source of a kind that no order names, and an inferred description that rests on it.
    Act: compare the two by the single-value choice of each source order.
    Assert: the source comes first, decided at the source step.
    """
    written = Claim.record(
        parse(description_of_orders("Orders of customers.")),
        Passage(kind="passage", document="wiki/orders", revision="r1", first_line=1, last_line=1, quote="Orders"),
        Agent(kind="agent", name="atlas-extractor", model="small"),
        recorded() + timedelta(minutes=5),
    )
    guess = inferred(description_of_orders("One row per order."), [written])
    supports = supports_of(
        {claim.id: HeldClaim(claim, State.unverified, ()) for claim in (written, guess)},
        {DocumentRevision("wiki/orders", "r1"): "wiki"},
        (),
        {},
    )

    first, second = Precedence.of(supports[written.id], order), Precedence.of(supports[guess.id], order)

    assert first.steps < second.steps
    assert first.deciding_step(second) is Step.source


def test_the_support_of_an_inference_holds_the_support_of_each_claim_it_rests_on() -> None:
    """
    Arrange: a catalog field, an inference that rests on it and on a claim that the store does not hold.
    Act: build the supports.
    Assert: the inference cites its method, its reason, the support of the field and an unread basis.
    """
    column = shop_claims()[3]
    missing = ClaimId("c-0000000000000000")
    guess = Claim.record(
        parse(description_of_orders("One row per order.")),
        Inference(kind="inference", rests_on=(column.id, missing), method=InferenceMethod.names_and_use, reason="r"),
        Agent(kind="agent", name="atlas-reasoner", model="mid"),
        recorded(),
    )

    supports = supports_of(
        {claim.id: HeldClaim(claim, State.unverified, ()) for claim in (column, guess)},
        {DocumentRevision("catalog/shop/rows.jsonl", "0123456789abcdef"): SourceKind.catalog},
        (),
        {},
    )

    evidence = supports[guess.id].evidence
    assert isinstance(evidence, CitedInference)
    assert (evidence.method, evidence.reason) == (InferenceMethod.names_and_use, "r")
    assert [basis.claim for basis in evidence.rests_on] == [missing, column]
    assert isinstance(evidence.rests_on[1], Support)
    assert isinstance(evidence.rests_on[0], UnreadBasis)


def test_a_lookup_shows_a_written_description_before_an_inferred_one_and_what_the_inference_rests_on(
    call_tool: ToolCaller, data_dir: Path
) -> None:
    """
    Arrange: a table with a description from a document and an earlier inferred description that rests on its
    field declaration.
    Act: ask about the table.
    Assert: the written description comes first; the inferred one names its method, its reason and the field
    declaration with its state and its citation, which leaves out the revision that an earlier line gave.
    """
    shop = shop_claims()
    written = Claim.record(
        parse(description_of_orders("Orders that customers placed.")),
        Report(kind="report", origin="the data team", content="orders are placed by customers"),
        Script(kind="script", name="test"),
        recorded() + timedelta(minutes=5),
    )
    guess = inferred(description_of_orders("One row per order of a customer."), [shop[3]])
    fill(data_dir, claims=[*shop, guess, written])

    text = call_tool("atlas_about", {"key": "dataset:shop/orders"})

    described = lines_with(text, "dataset:shop/orders: ")
    assert [line.split(" | ")[0] for line in described] == [
        "dataset:shop/orders: Orders that customers placed.",
        "dataset:shop/orders: One row per order of a customer.",
    ]
    assert claims_of(described[1]) == [
        f"{guess.id} unverified by agent atlas-reasoner, inferred by names_and_use: "
        f'"the names and the use show it", resting on ({shop[3].id} unverified by script catalog-import, '
        f'catalog/shop/rows.jsonl#L3-L3 (code) "row 3")'
    ]


def test_a_lookup_shows_a_written_join_before_an_inferred_join(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: an inferred join of orders to customers recorded first, then a join that a document states of the
    same orders field to another field.
    Act: ask about the orders table.
    Assert: the written join line comes first.
    """
    shop = shop_claims()
    other = catalog_claim({"kind": "field", "ref": field("shop", "customers", "id"), "data_type": "int"}, 6)
    guess = inferred(
        {
            "kind": "relationship",
            "left": [field("shop", "orders", "customer_id")],
            "right": [field("shop", "customers", "customer_id")],
            "cardinality": "many_to_one",
        },
        [shop[3], shop[5]],
        method="key_name",
    )
    written = Claim.record(
        parse(
            {
                "kind": "relationship",
                "left": [field("shop", "orders", "customer_id")],
                "right": [field("shop", "customers", "id")],
                "cardinality": "many_to_one",
            }
        ),
        Report(kind="report", origin="the data team", content="orders join customers by id"),
        Script(kind="script", name="test"),
        recorded() + timedelta(minutes=5),
    )
    fill(data_dir, claims=[*shop, other, guess, written])

    text = call_tool("atlas_about", {"key": "dataset:shop/orders"})

    assert [line.split(" | ")[0] for line in lines_with(text, "join ")] == [
        "join field:shop/orders/customer_id = field:shop/customers/id (many_to_one)",
        "join field:shop/orders/customer_id = field:shop/customers/customer_id (many_to_one)",
    ]


def test_the_export_writes_the_form_the_method_the_reason_and_the_claims_of_an_inference() -> None:
    """
    Arrange: the shop and an inferred description of the orders table.
    Act: export.
    Assert: the evidence of the inference has its form, its method, its reason and the ids of the claims that it
    rests on, it links to no source, and the export passes validation.
    """
    shop = shop_claims()
    guess = inferred(description_of_orders("One row per order."), [shop[3], shop[1]])

    export = exported(*(held(claim) for claim in [*shop, guess]))

    evidence = entity(export, guess.id)
    assert {
        name: evidence.attributes.get(name) for name in ("evidence_kind", "method", "reason", "rests_on", "quote")
    } == {
        "evidence_kind": "inference",
        "method": "names_and_use",
        "reason": "the names and the use show it",
        "rests_on": sorted([shop[3].id, shop[1].id]),
        "quote": None,
    }
    assert entity(export, "dataset:shop/orders").attributes["description"] == "One row per order."
    assert validate(export.entities, export.relationships, registry(), CustomAttributeLimits()) == ()


def test_a_rendering_leaves_out_an_inferred_description(data_dir: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: the shop with an inferred description of the orders table and a description that the data team gave.
    Act: describe the orders table for its rendering.
    Assert: only the description of the data team shows, so that a rendering never turns an inference into a
    passage.
    """
    shop = shop_claims()
    written = reported_claim(description_of_orders("Orders that customers placed."))
    fill(data_dir, claims=[*shop, written, inferred(description_of_orders("One row per order."), [shop[3]])])

    with atlas_databases.open(data_dir).reader.connect() as connection:
        described = describe_dataset(connection, "dataset:shop/orders")

    assert described.descriptions == ("Orders that customers placed.",)


def person_verdict(claim: Claim, outcome: str, minutes: int) -> Upheld | Rejected:
    """A verdict of the user on the claim at the minute."""
    user = Person(kind="person", name="user")
    match outcome:
        case "upheld":
            return Upheld(
                outcome="upheld",
                claim=claim.id,
                producer=user,
                recorded=recorded() + timedelta(minutes=minutes),
                method=Method.stated,
            )
        case "rejected":
            return Rejected(
                outcome="rejected",
                claim=claim.id,
                producer=user,
                recorded=recorded() + timedelta(minutes=minutes),
                reason=Reason.not_stated,
            )
        case _:
            raise ValueError(f"no outcome {outcome}")


def states_of(connection: Connection, *claims: Claim) -> list[str | None]:
    return [connection.scalar(select(orm.Claim.state).where(orm.Claim.id == claim.id)) for claim in claims]


def test_an_inferred_claim_leaves_force_with_a_claim_it_rests_on_and_comes_back_only_by_a_new_run(
    data_dir: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop, an inferred description that rests on a field declaration, and an inferred description
    that rests on the first inference.
    Act: the user rejects the field declaration, then upholds it again, then an inference run states the first
    inference again.
    Assert: both inferences go stale with the rejection; the field declaration back in force leaves them stale;
    the run brings back the one it states, and the one that rests on it follows only once a run states it too.
    """
    shop = shop_claims()
    column = shop[3]
    first = inferred(description_of_orders("One row per order."), [column])
    second = inferred({**description_of_orders("Orders."), "text": "Orders of customers."}, [first], minutes=1)
    fill(data_dir, claims=[*shop, first, second])
    project = build_test_project().id

    with atlas_databases.open(data_dir).writer.begin() as connection:
        add_records(connection, project, verdicts=[person_verdict(column, "rejected", 2)])
        rejected = states_of(connection, column, first, second)
        add_records(connection, project, verdicts=[person_verdict(column, "upheld", 3)])
        upheld_again = states_of(connection, column, first, second)
        mark_inferences(connection, [first.id], [])
        restated_first = states_of(connection, column, first, second)
        mark_inferences(connection, [second.id], [])
        restated_both = states_of(connection, column, first, second)

    assert rejected == ["rejected", "stale", "stale"]
    assert upheld_again == ["upheld", "stale", "stale"]
    assert restated_first == ["upheld", "unverified", "stale"]
    assert restated_both == ["upheld", "unverified", "unverified"]


def test_a_run_that_no_longer_derives_an_inferred_claim_makes_it_stale(
    data_dir: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop and an inferred description of the orders table.
    Act: a run withdraws it.
    Assert: it is stale and the lookup tables no longer hold its description.
    """
    shop = shop_claims()
    guess = inferred(description_of_orders("One row per order."), [shop[3]])
    fill(data_dir, claims=[*shop, guess])

    with atlas_databases.open(data_dir).writer.begin() as connection:
        changed = mark_inferences(connection, [], [guess.id])
        state = states_of(connection, guess)
        descriptions = connection.scalars(select(orm.Description.text)).all()

    assert (changed, state, descriptions) == ([guess.id], ["stale"], [])


def test_an_inferred_value_that_a_person_upheld_comes_before_a_written_value(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a description of the orders table that an agent read in a document, and an inferred description
    that the user upheld.
    Act: ask about the table.
    Assert: the upheld inferred description is the selected value, by the person step.
    """
    shop = shop_claims()
    written = Claim.record(
        parse(description_of_orders("Orders that customers placed.")),
        Passage(kind="passage", document="wiki/orders.md", revision="r1", first_line=1, last_line=1, quote="Orders"),
        Agent(kind="agent", name="atlas-extractor", model="small"),
        recorded(),
    )
    guess = inferred(description_of_orders("One row per order."), [shop[3]], minutes=1)
    fill(data_dir, claims=[*shop, written, guess], verdicts=[person_verdict(guess, "upheld", 2)])

    text = call_tool("atlas_about", {"key": "dataset:shop/orders"})

    assert [line.split(" | ")[0] for line in lines_with(text, "dataset:shop/orders: ")] == [
        "dataset:shop/orders: One row per order.",
        "dataset:shop/orders: Orders that customers placed.",
    ]


def test_a_reset_removes_the_inferred_claims_of_agents_and_each_claim_that_rests_on_a_removed_claim(
    data_dir: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop, a field that an agent read in code, an inferred description of an agent that rests on it,
    and an inferred join of a script that rests on the catalog field.
    Act: remove the claims of the agents, as a reset of the build does.
    Assert: the read field, the inferred description and the claims that rest on the read field are gone; the
    catalog claims and the inferred join of the script stay, with the row of what it rests on.
    """
    shop = shop_claims()
    read = Claim.record(
        parse({"kind": "field", "ref": field("shop", "orders", "placed_at")}),
        Passage(kind="passage", document="etl/load.sql", revision="r1", first_line=1, last_line=1, quote="placed_at"),
        Agent(kind="agent", name="atlas-extractor", model="small"),
        recorded(),
    )
    described = inferred(description_of_orders("Orders with the time they were placed."), [read])
    joined = Claim.record(
        parse(
            {
                "kind": "relationship",
                "left": [field("shop", "orders", "customer_id")],
                "right": [field("shop", "customers", "customer_id")],
                "cardinality": "many_to_one",
            }
        ),
        Inference(
            kind="inference", rests_on=(shop[3].id, shop[5].id), method=InferenceMethod.key_name, reason="same name"
        ),
        Script(kind="script", name="infer"),
        recorded(),
    )
    fill(data_dir, claims=[*shop, read, described, joined])

    with atlas_databases.open(data_dir).writer.begin() as connection:
        removed = remove_extracted_claims(connection, build_test_project().id)
        left = set(connection.scalars(select(orm.Claim.id)))
        resting = connection.execute(select(orm.RestsOn.claim, orm.RestsOn.basis)).all()

    assert removed.claims == 2
    assert {claim.id for claim in [*shop, joined]} <= left
    assert not {read.id, described.id} & left
    assert sorted(resting) == sorted((joined.id, basis) for basis in (shop[3].id, shop[5].id))
