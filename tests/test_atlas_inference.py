from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_skills_mcp.atlas.apache.validate import CustomAttributeLimits, validate
from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Inference,
    InferenceMethod,
    Passage,
    Report,
    Script,
    State,
)
from agent_skills_mcp.atlas.index import describe_dataset
from agent_skills_mcp.atlas.precedence import Precedence, Step
from agent_skills_mcp.atlas.sources import DocumentRevision, SourceKind, SourceOrder
from agent_skills_mcp.atlas.support import CitedInference, HeldClaim, Support, UnreadBasis, supports_of
from tests.atlas_db import Atlases, fill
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
