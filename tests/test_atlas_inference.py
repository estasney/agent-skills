from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import Connection, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.apache.mapping import NotExportedReason, build_export
from agent_skills_mcp.atlas.apache.store import read_snapshot
from agent_skills_mcp.atlas.apache.typedefs import AtlasRelease
from agent_skills_mcp.atlas.apache.validate import CustomAttributeLimits, validate
from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Found,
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
    basis_of,
)
from agent_skills_mcp.atlas.index import (
    add_records,
    describe_dataset,
    mark_inferences,
    read_merges,
    remove_extracted_claims,
    subjects_of,
    upstream_trace_stops,
)
from agent_skills_mcp.atlas.inference import (
    ExactFacts,
    InferredFinding,
    TraceStop,
    accept_inferences,
    exact_joins,
    key_name_joins,
    name_words,
    same_word,
    trace_stops,
)
from agent_skills_mcp.atlas.ledger import TaskKind
from agent_skills_mcp.atlas.merges import no_merges
from agent_skills_mcp.atlas.precedence import Precedence, Step
from agent_skills_mcp.atlas.projects import Project, add_project
from agent_skills_mcp.atlas.readers import ReaderVersions
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.service import AtlasService
from agent_skills_mcp.atlas.sources import DocumentRevision, SourceKind, SourceOrder
from agent_skills_mcp.atlas.statements import Cardinality, Derivation, Relationship
from agent_skills_mcp.atlas.support import CitedInference, HeldClaim, Support, UnreadBasis, supports_of
from agent_skills_mcp.settings import AtlasSettings
from tests.atlas_db import Atlases, build_test_project, fill
from tests.atlas_payloads import Payload, dataset, field, parse, process, system
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import refusal, task_id_of, task_record
from tests.test_atlas_export import entity, exported, held, reasons, registry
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
        {},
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
        {},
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


def test_an_inferred_claim_follows_the_force_of_the_claims_it_rests_on(
    data_dir: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop, an inferred description that rests on a field declaration, and an inferred description
    that rests on the first inference.
    Act: the user rejects the field declaration, then upholds it again.
    Assert: both inferences go stale with the rejection, and both are in force again once the field declaration
    is, without a run; no mark is written.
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
        marks = connection.scalars(select(orm.InferenceMark.mark)).all()

    assert rejected == ["rejected", "stale", "stale"]
    assert upheld_again == ["upheld", "unverified", "unverified"]
    assert marks == []


def test_an_exact_run_while_a_basis_is_out_of_force_leaves_the_join_to_follow_its_basis(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop and the join that the exact inference states.
    Act: the user rejects the orders field declaration, the exact inference runs, the user upholds it again.
    Assert: the run withdraws nothing, and the join is in force again with the declaration, with no mark.
    """
    shop = shop_claims()
    fill(data_dir, claims=shop)
    base = {"project": build_test_project().id}
    call_tool("atlas_infer", base)
    project = build_test_project().id
    with atlas_databases.open(data_dir).writer.begin() as connection:
        join = connection.scalar(select(orm.Claim.id).where(orm.Claim.producer_name == "infer"))
        field_declaration = shop[3]
        add_records(connection, project, verdicts=[person_verdict(field_declaration, "rejected", 2)])

    during = call_tool("atlas_infer", base)
    with atlas_databases.open(data_dir).writer.begin() as connection:
        add_records(connection, project, verdicts=[person_verdict(field_declaration, "upheld", 3)])
        state = connection.scalar(select(orm.Claim.state).where(orm.Claim.id == join))
        marks = connection.scalars(select(orm.InferenceMark.mark)).all()

    assert during.startswith("Stated 0 new inferred joins. 0 earlier ones still follow and 0 no longer follow.")
    assert (state, marks) == ("unverified", [])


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


def facts_of(claims: Sequence[Claim]) -> ExactFacts:
    """The claims as the exact inference reads them, each in force."""
    found = [Found(claim, State.unverified) for claim in claims]
    return ExactFacts(
        declarations=[held for held in found if held.claim.statement.kind == "field"],
        primary_keys=[held for held in found if held.claim.statement.kind == "primary_key"],
        joins=[held for held in found if held.claim.statement.kind in {"relationship", "foreign_key"}],
        indexes=[held for held in found if held.claim.statement.kind == "index"],
        rejected_joins=[],
    )


def infer_script() -> Script:
    return Script(kind="script", name="infer")


def joins_of(claims: Sequence[Claim]) -> list[tuple[str, str, str]]:
    """Each inferred join as its left field, its right field and its method."""
    found: list[tuple[str, str, str]] = []
    for claim in claims:
        match claim.statement, claim.evidence:
            case Relationship(left=(left,), right=(right,)), Inference(method=method):
                found.append((key_of(left), key_of(right), str(method)))
            case _:
                raise ValueError(f"{claim.id} is not an inferred join of one pair")
    return found


def join_payload(left: Payload, right: Payload) -> Payload:
    return {"kind": "relationship", "left": [left], "right": [right], "cardinality": "many_to_one"}


def test_a_field_named_as_the_primary_key_of_another_dataset_joins_it_many_to_one() -> None:
    """
    Arrange: the shop, whose orders table has a field named as the single field of the primary key of customers.
    Act: run the exact inference.
    Assert: one many-to-one join from the field to the key, by the method of equal names, resting on both field
    declarations and the primary key; the key field itself joins nothing.
    """
    shop = shop_claims()

    joins = key_name_joins(facts_of(shop), infer_script(), recorded())

    assert joins_of(joins) == [("field:shop/orders/customer_id", "field:shop/customers/customer_id", "key_name")]
    assert basis_of(joins[0].evidence) == tuple(sorted(claim.id for claim in (shop[3], shop[4], shop[5])))
    match joins[0].statement:
        case Relationship(cardinality=cardinality):
            assert cardinality is Cardinality.many_to_one
        case _:
            pytest.fail("not a join")


def test_a_field_whose_name_ends_with_the_words_of_a_key_name_joins_it_by_its_own_method() -> None:
    """
    Arrange: the shop and a field of orders whose name ends with the words of the name of the customers key.
    Act: run the exact inference.
    Assert: the field joins the key by the method of a name that ends with the key's name.
    """
    billing = catalog_claim(
        {"kind": "field", "ref": field("shop", "orders", "Billing Customer-ID"), "data_type": "bigint"}, 6
    )

    joins = key_name_joins(facts_of([*shop_claims(), billing]), infer_script(), recorded())

    assert joins_of(joins) == [
        ("field:shop/orders/Billing Customer-ID", "field:shop/customers/customer_id", "key_name_ending"),
        ("field:shop/orders/customer_id", "field:shop/customers/customer_id", "key_name"),
    ]


@pytest.mark.parametrize(
    ("data_type", "count"),
    [("varchar(20)", 0), ("uuid", 0), ("numeric(10, 0)", 1), ("geography", 1)],
)
def test_two_known_data_types_must_be_of_one_family(data_type: str, count: int) -> None:
    """
    Arrange: the shop with the orders field of a data type against the integer key of customers.
    Act: run the exact inference.
    Assert: a join only when the types are of one family or one of them is unknown to the inference.
    """
    shop = shop_claims()
    shop[3] = catalog_claim({"kind": "field", "ref": field("shop", "orders", "customer_id"), "data_type": data_type}, 3)

    joins = key_name_joins(facts_of(shop), infer_script(), recorded())

    assert len(joins) == count


def test_a_generic_key_name_is_matched_with_the_name_of_its_dataset_and_only_inside_its_system() -> None:
    """
    Arrange: orders with the fields customer_id, billing_customer_id and product_id; customers and products whose
    keys are named id; and a table of another system whose key is named customer_id.
    Act: run the exact inference.
    Assert: customer_id joins the key of customers by its name, billing_customer_id by the ending, product_id the
    key of products, and no field joins the key of another dataset's generic name or of the other system.
    """
    claims = [
        catalog_claim({"kind": "field", "ref": field("shop", "orders", "customer_id"), "data_type": "int"}, 1),
        catalog_claim({"kind": "field", "ref": field("shop", "orders", "billing_customer_id"), "data_type": "int"}, 2),
        catalog_claim({"kind": "field", "ref": field("shop", "orders", "product_id"), "data_type": "int"}, 3),
        catalog_claim({"kind": "field", "ref": field("shop", "customers", "id"), "data_type": "int"}, 4),
        catalog_claim({"kind": "primary_key", "fields": [field("shop", "customers", "id")]}, 5),
        catalog_claim({"kind": "field", "ref": field("shop", "products", "id"), "data_type": "int"}, 6),
        catalog_claim({"kind": "primary_key", "fields": [field("shop", "products", "id")]}, 7),
        catalog_claim({"kind": "field", "ref": field("crm", "clients", "customer_id"), "data_type": "int"}, 8),
        catalog_claim({"kind": "primary_key", "fields": [field("crm", "clients", "customer_id")]}, 9),
    ]

    joins = key_name_joins(facts_of(claims), infer_script(), recorded())

    assert joins_of(joins) == [
        ("field:shop/orders/billing_customer_id", "field:shop/customers/id", "key_name_ending"),
        ("field:shop/orders/customer_id", "field:shop/customers/id", "key_name"),
        ("field:shop/orders/product_id", "field:shop/products/id", "key_name"),
    ]


def test_the_words_of_a_name_split_at_camel_case_and_compare_without_a_plural_ending() -> None:
    """
    Arrange: names in camel case, with a run of capitals, and in snake case.
    Act: split them into words, and compare words with and without a plural ending.
    Assert: each splits at its borders, and a plural equals its singular.
    """
    assert name_words("ShippingZoneID") == ("shipping", "zone", "id")
    assert name_words("TicketIDList") == ("ticket", "id", "list")
    assert name_words("billing_customer id") == ("billing", "customer", "id")
    assert [same_word("cities", "city"), same_word("addresses", "address"), same_word("types", "type")] == [
        True,
        True,
        True,
    ]
    assert same_word("order", "orders") and not same_word("order", "item")


def key_claims(system_name: str, dataset_name: str, key: str, line: int) -> list[Claim]:
    """A dataset's field and the primary key on it, as the catalog states them."""
    return [
        catalog_claim({"kind": "field", "ref": field(system_name, dataset_name, key), "data_type": "int"}, line),
        catalog_claim({"kind": "primary_key", "fields": [field(system_name, dataset_name, key)]}, line + 1),
    ]


def test_a_field_joins_the_key_of_the_home_of_its_name_only_and_a_key_field_joins_its_home_one_to_one() -> None:
    """
    Arrange: Parts keyed by PartID, PartStocks keyed by PartID too, a table type TicketIDList keyed by TicketID,
    Tickets keyed by TicketID with a field ParentTicketID, and TicketLines with the fields PartID and TicketID.
    Act: run the exact inference.
    Assert: the ticket line fields join Parts and Tickets, the homes of their names, and not the part stocks or
    the table type; ParentTicketID joins the key of its own table; the keys of the part stocks and of the table
    type join the keys of Parts and Tickets one to one; no key field joins itself.
    """
    claims = [
        *key_claims("wh", "Parts", "PartID", 1),
        *key_claims("wh", "PartStocks", "PartID", 3),
        *key_claims("wh", "TicketIDList", "TicketID", 5),
        *key_claims("wh", "Tickets", "TicketID", 7),
        catalog_claim({"kind": "field", "ref": field("wh", "Tickets", "ParentTicketID"), "data_type": "int"}, 9),
        catalog_claim({"kind": "field", "ref": field("wh", "TicketLines", "PartID"), "data_type": "int"}, 10),
        catalog_claim({"kind": "field", "ref": field("wh", "TicketLines", "TicketID"), "data_type": "int"}, 11),
    ]

    joins = key_name_joins(facts_of(claims), infer_script(), recorded())

    assert joins_of(joins) == [
        ("field:wh/PartStocks/PartID", "field:wh/Parts/PartID", "key_name"),
        ("field:wh/TicketIDList/TicketID", "field:wh/Tickets/TicketID", "key_name"),
        ("field:wh/TicketLines/PartID", "field:wh/Parts/PartID", "key_name"),
        ("field:wh/TicketLines/TicketID", "field:wh/Tickets/TicketID", "key_name"),
        ("field:wh/Tickets/ParentTicketID", "field:wh/Tickets/TicketID", "key_name_ending"),
    ]
    assert [str(join.statement.cardinality) for join in joins if isinstance(join.statement, Relationship)] == [
        "one_to_one",
        "one_to_one",
        "many_to_one",
        "many_to_one",
        "many_to_one",
    ]


def test_without_a_home_each_key_of_the_name_is_joined_and_the_reason_counts_them() -> None:
    """
    Arrange: two tables, neither the home of the key name customer_code, each keyed by it, and a field with that
    name.
    Act: run the exact inference.
    Assert: the field joins both keys, and each reason says that two datasets have a key with that name.
    """
    claims = [
        *key_claims("shop", "customer_codes_old", "customer_code", 1),
        *key_claims("shop", "customer_code_map", "customer_code", 3),
        catalog_claim({"kind": "field", "ref": field("shop", "invoices", "customer_code"), "data_type": "int"}, 5),
    ]

    joins = [
        join
        for join in key_name_joins(facts_of(claims), infer_script(), recorded())
        if "invoices" in join.statement.model_dump_json()
    ]

    assert len(joins) == 2
    assert all(
        isinstance(join.evidence, Inference)
        and join.evidence.reason.endswith("2 datasets of the system have a key with that name")
        for join in joins
    )


def test_a_field_named_for_a_whole_key_name_does_not_join_a_key_named_for_its_last_words() -> None:
    """
    Arrange: Tickets keyed by TicketID, RepairTickets keyed by RepairTicketID, and fields RepairTicketID and
    FollowUpTicketID of a line table.
    Act: run the exact inference.
    Assert: RepairTicketID joins only RepairTickets, its whole name; FollowUpTicketID joins Tickets by the ending.
    """
    claims = [
        *key_claims("wh", "Tickets", "TicketID", 1),
        *key_claims("wh", "RepairTickets", "RepairTicketID", 3),
        catalog_claim({"kind": "field", "ref": field("wh", "Lines", "RepairTicketID"), "data_type": "int"}, 5),
        catalog_claim({"kind": "field", "ref": field("wh", "Lines", "FollowUpTicketID"), "data_type": "int"}, 6),
    ]

    joins = key_name_joins(facts_of(claims), infer_script(), recorded())

    assert joins_of(joins) == [
        ("field:wh/Lines/FollowUpTicketID", "field:wh/Tickets/TicketID", "key_name_ending"),
        ("field:wh/Lines/RepairTicketID", "field:wh/RepairTickets/RepairTicketID", "key_name"),
    ]


def test_a_source_join_or_foreign_key_on_the_pair_stops_the_inference_and_an_inferred_join_does_not() -> None:
    """
    Arrange: the shop with a join that a source states on the pair, then with a foreign key a source states on it,
    then with only an inferred join on it.
    Act: run the exact inference on each.
    Assert: no join with a source join or a foreign key; the join with only an inferred one.
    """
    shop = shop_claims()
    orders_customer, customer_key = field("shop", "orders", "customer_id"), field("shop", "customers", "customer_id")
    source_join = reported_claim(join_payload(customer_key, orders_customer))
    foreign_key = reported_claim({"kind": "foreign_key", "fields": [orders_customer], "references": [customer_key]})
    guess = inferred(join_payload(orders_customer, customer_key), [shop[3]])

    found = [
        key_name_joins(facts_of([*shop, extra]), infer_script(), recorded())
        for extra in (source_join, foreign_key, guess)
    ]

    assert [len(joins) for joins in found] == [0, 0, 1]


def test_only_a_stated_primary_key_is_a_target() -> None:
    """
    Arrange: the shop without its primary key claim, with a unique index on the customers field instead.
    Act: run the exact inference.
    Assert: no join.
    """
    shop = shop_claims()[:5]
    index = catalog_claim(
        {
            "kind": "index",
            "fields": [field("shop", "customers", "customer_id")],
            "name": "customers_customer_id",
            "unique": True,
        },
        6,
    )

    assert key_name_joins(facts_of([*shop, index]), infer_script(), recorded()) == []


def test_the_exact_inference_gives_one_result_for_one_set_of_claims_in_any_order() -> None:
    """
    Arrange: the shop with two candidate fields, in two orders.
    Act: run the exact inference on each order.
    Assert: equal claims in equal order.
    """
    claims = [
        *shop_claims(),
        catalog_claim({"kind": "field", "ref": field("shop", "invoices", "customer_id"), "data_type": "int"}, 7),
    ]

    first = key_name_joins(facts_of(claims), infer_script(), recorded())
    second = key_name_joins(facts_of(list(reversed(claims))), infer_script(), recorded())

    assert first == second
    assert len(first) == 2


def test_a_second_run_adds_nothing_and_a_run_withdraws_a_join_that_no_longer_follows(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop in the atlas.
    Act: run atlas_infer twice, then add a foreign key that a source states on the pair and run it again.
    Assert: the first run states the join, the second adds nothing, and the third withdraws the join, which goes
    stale; the lookup shows the join with its method while it is in force.
    """
    shop = shop_claims()
    fill(data_dir, claims=shop)
    (join,) = key_name_joins(facts_of(shop), infer_script(), recorded())

    first = call_tool("atlas_infer", {"project": build_test_project().id})
    about = call_tool("atlas_about", {"key": "dataset:shop/orders"})
    second = call_tool("atlas_infer", {"project": build_test_project().id})
    foreign_key = reported_claim(
        {
            "kind": "foreign_key",
            "fields": [field("shop", "orders", "customer_id")],
            "references": [field("shop", "customers", "customer_id")],
        }
    )
    fill(data_dir, claims=[foreign_key])
    third = call_tool("atlas_infer", {"project": build_test_project().id})
    with atlas_databases.open(data_dir).reader.connect() as connection:
        state = states_of(connection, join)

    assert first.startswith("Stated 1 new inferred joins. 0 earlier ones still follow and 0 no longer follow.")
    assert f"{join.id} unverified by script infer, inferred by key_name" in about
    assert second.startswith("Stated 0 new inferred joins. 1 earlier ones still follow and 0 no longer follow.")
    assert third.startswith("Stated 0 new inferred joins. 0 earlier ones still follow and 1 no longer follow.")
    assert state == ["stale"]


def description_finding(text: str, rests_on: Sequence[str]) -> dict[str, object]:
    return {
        "statement": description_of_orders(text),
        "rests_on": list(rests_on),
        "method": "names_and_use",
        "reason": "the fields show it",
    }


def test_an_inferred_finding_is_refused_only_for_a_claim_that_is_missing_or_out_of_force() -> None:
    """
    Arrange: three findings: one resting on a claim in force, one on a claim that the atlas does not hold, and one
    on a stale claim.
    Act: accept them.
    Assert: the first becomes an inferred claim of the reasoner; each other one is refused, naming its claim.
    """
    shop = shop_claims()
    missing = ClaimId("c-ffffffffffffffff")
    findings = {
        position: InferredFinding.model_validate(description_finding(text, rests_on))
        for position, (text, rests_on) in enumerate(
            [("Orders.", [shop[3].id]), ("Orders of shops.", [missing]), ("Orders of people.", [shop[4].id])]
        )
    }
    reasoner = Agent(kind="agent", name="atlas-reasoner", model="mid")

    checked = accept_inferences(
        findings, {shop[3].id: State.unverified, shop[4].id: State.stale}, [], [], reasoner, recorded()
    )

    assert [basis_of(claim.evidence) for claim in checked.claims] == [(shop[3].id,)]
    assert checked.refused == (1, 2)
    assert checked.problems == (
        f"findings.1: claim {missing} does not exist: copy each id from the task or from a lookup line, as written",
        f"findings.2: claim {shop[4].id} is stale, not in force: remove that id and rest on claims that the task "
        "lists, or drop the finding",
    )


def derivation(target: Payload, source: Payload) -> Derivation:
    return Derivation.model_validate(
        {"kind": "derivation", "target": target, "source": source, "transformation": "identity"}
    )


def test_a_dataset_is_fed_by_a_dataset_level_derivation_or_one_for_each_declared_field() -> None:
    """
    Arrange: a fact staging table with the declared fields date_key and amount, and derivations: none, one for
    date_key alone, one for each field, one for the whole table.
    Act: find where its trace stops with each set.
    Assert: it stops at itself without a derivation; with date_key alone it stops at itself and names amount;
    with each field or the whole table derived it does not stop.
    """
    stage = "dataset:dw/sales_stage"
    datasets = {stage: ["field:dw/sales_stage/amount", "field:dw/sales_stage/date_key"]}
    date_key = derivation(field("dw", "sales_stage", "date_key"), field("dw", "dates", "date_key"))
    amount = derivation(field("dw", "sales_stage", "amount"), field("dw", "orders", "amount"))
    whole = derivation(dataset("dw", "sales_stage"), dataset("dw", "orders"))

    assert trace_stops(datasets, [], no_merges()) == [TraceStop(stage, ())]
    assert trace_stops(datasets, [date_key], no_merges()) == [TraceStop(stage, ("field:dw/sales_stage/amount",))]
    assert trace_stops(datasets, [date_key, amount], no_merges()) == []
    assert trace_stops(datasets, [whole], no_merges()) == []


def test_the_upstream_trace_stops_at_each_dataset_that_it_reaches_and_no_derivation_feeds(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a sales staging table with the fields date_key and amount, whose date_key a dimension of dates feeds,
    rendered, with its infer tasks planned.
    Act: claim the infer task of the staging table; trace it upstream.
    Assert: the task names the staging table as a stop with amount, the field that no derivation gives, and the
    dimension as a stop with its own task; the upstream lookup of the staging table names the same stops, without
    the mark.
    """
    stage, dates = dataset("dw", "sales_stage"), dataset("dw", "dates")
    fill(
        data_dir,
        claims=[
            reported_claim({"kind": "system", "ref": system("dw")}),
            catalog_claim({"kind": "dataset", "ref": stage}, 1),
            catalog_claim({"kind": "dataset", "ref": dates}, 2),
            catalog_claim({"kind": "field", "ref": field("dw", "sales_stage", "date_key"), "data_type": "int"}, 3),
            catalog_claim({"kind": "field", "ref": field("dw", "sales_stage", "amount"), "data_type": "int"}, 4),
            catalog_claim({"kind": "field", "ref": field("dw", "dates", "date_key"), "data_type": "int"}, 5),
            read_claim(
                {
                    "kind": "derivation",
                    "target": field("dw", "sales_stage", "date_key"),
                    "source": field("dw", "dates", "date_key"),
                    "transformation": "identity",
                },
                "etl/load_sales.sql",
                1,
            ),
        ],
    )
    base = {"project": build_test_project().id}
    call_tool("atlas_add_datasets", {**base, "system": "system:dw"})
    call_tool("atlas_plan_inference", base)
    claimed = [claim_infer_task(call_tool, "system:dw", model) for model in ("mid", "top")]
    upstream = call_tool("atlas_upstream", {"key": "dataset:dw/sales_stage"})

    stops = "dataset:dw/sales_stage (no derivation gives field:dw/sales_stage/amount)"
    (task,) = [text for text in claimed if text.splitlines()[0].endswith(": dataset:dw/sales_stage")]
    assert task.splitlines()[-1] == f"upstream trace stops at: dataset:dw/dates (has its own task), {stops}"
    assert upstream.splitlines()[-1] == f"upstream trace stops at: dataset:dw/dates, {stops}"


def test_a_reasoner_infers_from_the_claims_of_a_rendered_dataset_and_a_plan_names_each_rendering_once(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop in the atlas, rendered.
    Act: plan inference twice; claim the infer tasks of customers and of orders; submit a finding on the field declaration and one
    on a missing claim; submit nothing more; submit findings to the done task.
    Assert: one batch for the system with a task per dataset, and none the second time; the task lists the claims
    in force with their ids and where the trace stops; the first submission keeps one finding and names the
    missing claim; the second ends the task; the lookup shows the inferred description.
    """
    shop = shop_claims()
    fill(data_dir, claims=shop)
    base = {"project": build_test_project().id}
    call_tool("atlas_add_datasets", {**base, "system": "system:shop"})

    first_plan = call_tool("atlas_plan_inference", base)
    second_plan = call_tool("atlas_plan_inference", base)
    arguments = {**base, "kind": "infer", "batch": "system:shop", "agent": "atlas-reasoner", "model": "mid"}
    customers = call_tool("atlas_claim_task", arguments)
    claimed = call_tool("atlas_claim_task", {**arguments, "model": "top"})
    task = task_id_of(claimed)
    missing = "c-ffffffffffffffff"
    refused = refusal(
        call_tool,
        "atlas_submit_inferences",
        {
            **base,
            "task_id": task,
            "findings": [
                description_finding("One row per order.", [shop[3].id]),
                description_finding("Orders of shops.", [missing]),
            ],
        },
    )
    done = call_tool("atlas_submit_inferences", {**base, "task_id": task, "findings": []})
    about = call_tool("atlas_about", {"key": "dataset:shop/orders"})

    assert first_plan.startswith("Planned 2 infer tasks in 1 batches.")
    assert second_plan.startswith("Planned 0 infer tasks in 0 batches.")
    assert customers.splitlines()[0].endswith(": dataset:shop/customers")
    assert claimed.splitlines()[0] == f"task {task}: dataset:shop/orders"
    assert f"{shop[3].id} declared field:shop/orders/customer_id (int)" in claimed.splitlines()
    assert claimed.splitlines()[-1] == "upstream trace stops at: dataset:shop/orders"
    assert refused.startswith("Accepted 1 finding, of which the atlas held 0 already, and refused the findings below.")
    assert f"findings.1: claim {missing} does not exist" in refused
    assert done.startswith("Accepted 0 new claims and 0 findings that the atlas held already.")
    assert "dataset:shop/orders: One row per order. | " in about


def test_an_infer_task_takes_no_findings_and_an_extract_task_takes_no_inferences(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop in the atlas, rendered, with its infer tasks planned.
    Act: claim an infer task and submit findings to it.
    Assert: the tool names the tool that the task takes.
    """
    fill(data_dir, claims=shop_claims())
    base = {"project": build_test_project().id}
    call_tool("atlas_add_datasets", {**base, "system": "system:shop"})
    call_tool("atlas_plan_inference", base)
    claimed = call_tool(
        "atlas_claim_task",
        {**base, "kind": "infer", "batch": "system:shop", "agent": "atlas-reasoner", "model": "mid"},
    )

    answer = refusal(call_tool, "atlas_submit_findings", {**base, "task_id": task_id_of(claimed), "findings": []})

    assert answer == f"Task {task_id_of(claimed)} is an infer task. Call atlas_submit_inferences."


def read_claim(payload: Payload, document: str, line: int, minutes: int = 0) -> Claim:
    """A claim that the extractor read in one line of a document."""
    return Claim.record(
        parse(payload),
        Passage(kind="passage", document=document, revision="r1", first_line=line, last_line=line, quote="read"),
        Agent(kind="agent", name="atlas-extractor", model="small"),
        recorded() + timedelta(minutes=minutes),
    )


def test_lookup_and_export_agree_on_each_inferred_fact_of_two_systems(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: a crm system with customers and orders and the customers key, a warehouse with a staging table, a
    dimension and its key, a routine that reads the staging table and writes the dimension, a document that says
    an application enters the customers and describes the dimension, and the reasoner's inferences: the source of
    the dimension, the gap of the customers and a description of the dimension.
    Act: run the exact inference, ask about each thing that an inferred claim mentions, and export.
    Assert: each inferred claim of the atlas shows in the lookup with its method, its reason and each claim that it
    rests on, and its evidence in the export has the same form, method, reason and claims, unless the lookup
    shows it after the selected value of a field with one value, which the export leaves out as a conflict; the
    written description of the dimension shows before the inferred one, and the export writes it.
    """
    routine = process(system("dw"), "load_customer_dim")
    stage, dimension = dataset("dw", "customer_stage"), dataset("dw", "customer_dim")
    declared = [
        reported_claim({"kind": "system", "ref": system("crm")}),
        reported_claim({"kind": "system", "ref": system("dw")}),
        catalog_claim({"kind": "dataset", "ref": dataset("crm", "customers")}, 1),
        catalog_claim({"kind": "dataset", "ref": dataset("crm", "orders")}, 2),
        catalog_claim({"kind": "field", "ref": field("crm", "customers", "customer_id"), "data_type": "int"}, 3),
        catalog_claim({"kind": "field", "ref": field("crm", "orders", "customer_id"), "data_type": "bigint"}, 4),
        catalog_claim({"kind": "primary_key", "fields": [field("crm", "customers", "customer_id")]}, 5),
        catalog_claim({"kind": "dataset", "ref": stage}, 6),
        catalog_claim({"kind": "dataset", "ref": dimension}, 7),
        catalog_claim({"kind": "field", "ref": field("dw", "customer_stage", "customer_id"), "data_type": "int"}, 8),
        catalog_claim({"kind": "field", "ref": field("dw", "customer_dim", "customer_id"), "data_type": "int"}, 9),
        catalog_claim({"kind": "primary_key", "fields": [field("dw", "customer_dim", "customer_id")]}, 10),
        read_claim({"kind": "process", "ref": routine}, "dw/load_customer_dim.sql", 1),
        read_claim(
            {"kind": "access", "process": routine, "asset": stage, "mode": "read"}, "dw/load_customer_dim.sql", 2
        ),
        read_claim(
            {"kind": "access", "process": routine, "asset": dimension, "mode": "write"}, "dw/load_customer_dim.sql", 3
        ),
        read_claim(
            {"kind": "description", "subject": dataset("crm", "customers"), "text": "Entered by the sales app."},
            "wiki/customers.md",
            1,
        ),
        read_claim(
            {"kind": "description", "subject": dimension, "text": "The customer dimension."}, "wiki/customers.md", 2, 5
        ),
    ]
    reads, writes, entered = declared[13], declared[14], declared[15]
    reasoned = [
        inferred(
            {
                "kind": "derivation",
                "target": dimension,
                "source": stage,
                "transformation": "identity",
                "process": routine,
            },
            [reads, writes],
            method="source_trace",
        ),
        inferred(
            {
                "kind": "gap",
                "subject": dataset("crm", "customers"),
                "missing": "derivation",
                "cause": "entered by application",
            },
            [entered],
            method="source_trace",
        ),
        inferred({"kind": "description", "subject": dimension, "text": "One row per customer."}, [declared[10]]),
    ]
    fill(data_dir, claims=[*declared, *reasoned])

    call_tool("atlas_infer", {"project": build_test_project().id})
    with atlas_databases.open(data_dir).reader.connect() as connection:
        inferred_claims = [
            Claim.model_validate_json(record)
            for record in connection.scalars(
                select(orm.Claim.record).where(orm.Claim.evidence_kind == "inference").order_by(orm.Claim.id)
            )
        ]
        export = build_export(read_snapshot(connection), AtlasRelease())
    lookups = {
        key: call_tool("atlas_about", {"key": key})
        for key in sorted({key for claim in inferred_claims for key in subjects_of(claim)})
    }

    assert len(inferred_claims) == 5
    for claim in inferred_claims:
        match claim.evidence:
            case Inference(method=method, reason=reason, rests_on=rests_on):
                pass
            case _:
                pytest.fail(f"{claim.id} is not inferred")
        shown = [
            line
            for key in subjects_of(claim)
            for line in lookups[key].splitlines()
            if f"{claim.id} " in line and f'inferred by {method}: "{reason}"' in line
        ]
        assert shown, claim.id
        assert all(basis in shown[0] for basis in rests_on), claim.id
        if claim.id in reasons(export):
            # A value that the lookup does not select is left out of the single value that the export writes.
            assert reasons(export)[claim.id] is NotExportedReason.conflict, claim.id
            continue
        evidence = entity(export, claim.id).attributes
        assert (evidence["evidence_kind"], evidence["method"], evidence["reason"], evidence["rests_on"]) == (
            "inference",
            str(method),
            reason,
            list(rests_on),
        ), claim.id
    assert entity(export, "dataset:dw/customer_dim").attributes["description"] == "The customer dimension."
    assert [
        line.split(" | ")[0] for line in lines_with(lookups["dataset:dw/customer_dim"], "dataset:dw/customer_dim: ")
    ] == [
        "dataset:dw/customer_dim: The customer dimension.",
        "dataset:dw/customer_dim: One row per customer.",
    ]


def test_the_review_plan_leaves_out_an_inferred_claim_of_an_agent(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop and an unverified inferred description of the reasoner.
    Act: plan reviews.
    Assert: no review task: the verifier never reviews an inferred claim.
    """
    shop = shop_claims()
    fill(data_dir, claims=[*shop, inferred(description_of_orders("One row per order."), [shop[3]])])

    answer = call_tool("atlas_plan_reviews", {"project": build_test_project().id})

    assert answer == "Planned 0 review tasks."


def test_a_join_rests_on_the_earliest_declaration_of_the_field_that_gives_a_data_type() -> None:
    """
    Arrange: the shop with an earlier declaration of the orders field without a data type, and a later one of
    text type next to the integer one.
    Act: run the exact inference.
    Assert: the join rests on the earliest declaration that gives a data type, the integer one.
    """
    shop = shop_claims()
    bare = Claim.record(
        parse({"kind": "field", "ref": field("shop", "orders", "customer_id")}),
        Report(kind="report", origin="the data team", content="orders hold the customer"),
        Script(kind="script", name="test"),
        recorded() - timedelta(minutes=1),
    )
    text = Claim.record(
        parse({"kind": "field", "ref": field("shop", "orders", "customer_id"), "data_type": "varchar"}),
        Report(kind="report", origin="the data team", content="the customer is a text"),
        Script(kind="script", name="test"),
        recorded() + timedelta(minutes=1),
    )

    (join,) = key_name_joins(facts_of([bare, *shop, text]), infer_script(), recorded())

    assert shop[3].id in basis_of(join.evidence)
    assert not {bare.id, text.id} & set(basis_of(join.evidence))


def test_the_infer_tasks_of_the_datasets_of_one_namespace_form_one_batch(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a shop with a dataset in each of two namespaces and one outside namespaces, rendered.
    Act: plan inference and read the progress.
    Assert: one batch for each namespace and one for the system.
    """
    fill(
        data_dir,
        claims=[
            reported_claim({"kind": "system", "ref": system("shop")}),
            catalog_claim({"kind": "dataset", "ref": dataset("shop", "sales", "orders")}, 1),
            catalog_claim({"kind": "dataset", "ref": dataset("shop", "crm", "customers")}, 2),
            catalog_claim({"kind": "dataset", "ref": dataset("shop", "events")}, 3),
        ],
    )
    base = {"project": build_test_project().id}
    call_tool("atlas_add_datasets", {**base, "system": "system:shop"})

    planned = call_tool("atlas_plan_inference", base)
    progress = call_tool("atlas_progress", base)

    assert planned.startswith("Planned 3 infer tasks in 3 batches.")
    assert [line for line in progress.splitlines() if line.startswith("open infer batch")] == [
        "open infer batch namespace:shop/crm: 1",
        "open infer batch namespace:shop/sales: 1",
        "open infer batch system:shop: 1",
    ]


def test_a_reset_removes_a_join_of_the_script_that_rests_on_a_claim_of_an_agent(
    data_dir: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop, whose orders field an agent read in code, and a join of the script that rests on that
    reading.
    Act: remove the claims of the agents, as a reset of the build does.
    Assert: the join is gone with its rows, so no inferred claim stays in force without its basis.
    """
    shop = shop_claims()
    read = Claim.record(
        parse({"kind": "field", "ref": field("shop", "orders", "customer_id"), "data_type": "int"}),
        Passage(kind="passage", document="etl/load.sql", revision="r1", first_line=1, last_line=1, quote="customer"),
        Agent(kind="agent", name="atlas-extractor", model="small"),
        recorded(),
    )
    joined = Claim.record(
        parse(join_payload(field("shop", "orders", "customer_id"), field("shop", "customers", "customer_id"))),
        Inference(kind="inference", rests_on=(read.id, shop[5].id), method=InferenceMethod.key_name, reason="named"),
        infer_script(),
        recorded(),
    )
    fill(data_dir, claims=[*shop, read, joined])

    with atlas_databases.open(data_dir).writer.begin() as connection:
        removed = remove_extracted_claims(connection, build_test_project().id)
        left = set(connection.scalars(select(orm.Claim.id)))
        joins = connection.scalars(select(orm.Relationship.claim)).all()
        resting = connection.scalars(select(orm.RestsOn.claim)).all()

    assert removed.claims == 2
    assert not {read.id, joined.id} & left
    assert (joins, resting) == ([], [])


def claim_infer_task(call_tool: ToolCaller, batch: str, model: str = "mid") -> str:
    """Claim an infer task as a reasoner of `model`. A reasoner that holds a task gets that task again."""
    project = build_test_project().id
    return call_tool(
        "atlas_claim_task",
        {"project": project, "kind": "infer", "batch": batch, "agent": "atlas-reasoner", "model": model},
    )


def test_a_new_reasoner_version_plans_again_and_a_later_infer_task_replaces_an_earlier_one(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop, rendered, with a done infer task of orders that described it.
    Act: plan inference with the same reasoner version, then with a new one; run the new task of orders with
    another description.
    Assert: the same version plans nothing; the new version plans each rendering again; the earlier description is withdrawn and the new one is in force.
    """
    shop = shop_claims()
    fill(data_dir, claims=shop)
    base = {"project": build_test_project().id}
    call_tool("atlas_add_datasets", {**base, "system": "system:shop"})
    call_tool("atlas_plan_inference", base)
    claim_infer_task(call_tool, "system:shop")
    first_task = task_id_of(claim_infer_task(call_tool, "system:shop", "top"))
    call_tool(
        "atlas_submit_inferences",
        {**base, "task_id": first_task, "findings": [description_finding("One row per order.", [shop[3].id])]},
    )
    newer = AtlasService(
        atlas_databases.open(data_dir).writer,
        AtlasSettings(lease=timedelta(minutes=10), max_attempts=2),
        build_test_project().id,
        ReaderVersions(reasoner=ReaderVersions().reasoner + 1),
    )

    same = call_tool("atlas_plan_inference", base)
    again = newer.plan_inference()
    newer.claim_task(TaskKind.infer, "system:shop", Agent(kind="agent", name="atlas-reasoner", model="mid"), recorded())
    second = newer.claim_task(
        TaskKind.infer, "system:shop", Agent(kind="agent", name="atlas-reasoner", model="top"), recorded()
    )
    if second is None:
        pytest.fail("no second infer task")
    newer.submit_inferences(
        second.task.lease,
        [InferredFinding.model_validate(description_finding("Each order of a customer.", [shop[3].id]))],
        recorded(),
    )
    with atlas_databases.open(data_dir).writer.connect() as connection:
        states = connection.scalars(
            select(orm.Claim.state)
            .where(orm.Claim.id.in_(select(orm.InferredIn.claim).distinct()))
            .order_by(orm.Claim.state)
        ).all()
        descriptions = connection.scalars(select(orm.Description.text)).all()

    assert same.startswith("Planned 0 infer tasks")
    assert (again.tasks, again.batches) == (2, 1)
    assert states == ["stale", "unverified"]
    assert "Each order of a customer." in descriptions
    assert "One row per order." not in descriptions


def test_the_exact_inference_reads_and_states_within_its_project(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop in the test project, and a second project without claims.
    Act: run the exact inference twice for the second project.
    Assert: it states nothing either time.
    """
    fill(data_dir, claims=shop_claims())
    other = Project(id="other-0000", origin="example.com/acme/other")
    with atlas_databases.open(data_dir).writer.begin() as connection:
        add_project(connection, other, recorded())

    answers = [call_tool("atlas_infer", {"project": other.id}) for _ in range(2)]

    assert all(answer.startswith("Stated 0 new inferred joins.") for answer in answers)


def test_an_inference_submission_of_a_wrong_shape_keeps_the_good_findings_and_costs_an_attempt(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop, rendered, with an infer task of customers claimed.
    Act: submit one good finding and one without a method.
    Assert: the good finding is kept, the other is refused with its problem, and one of three attempts is used.
    """
    shop = shop_claims()
    fill(data_dir, claims=shop)
    base = {"project": build_test_project().id}
    added = call_tool("atlas_add_datasets", {**base, "system": "system:shop"})
    call_tool("atlas_plan_inference", base)
    task = task_id_of(claim_infer_task(call_tool, "system:shop"))
    broken = description_finding("Customers.", [shop[4].id])
    del broken["method"]

    answer = refusal(
        call_tool,
        "atlas_submit_inferences",
        {**base, "task_id": task, "findings": [description_finding("Customers.", [shop[4].id]), broken]},
    )

    assert answer.startswith("Accepted 1 finding, of which the atlas held 0 already, and refused the findings below.")
    assert "Attempts left: 2." in answer
    assert "findings.1.method" in answer
    assert added.endswith("In the infer step, call atlas_plan_inference.")


def rendered_shop(data_dir: Path, call_tool: ToolCaller) -> list[Claim]:
    """The shop, rendered, with an infer task planned for each of its two datasets."""
    shop = shop_claims()
    fill(data_dir, claims=shop)
    base = {"project": build_test_project().id}
    call_tool("atlas_add_datasets", {**base, "system": "system:shop"})
    call_tool("atlas_plan_inference", base)
    return shop


def submit_inferences(call_tool: ToolCaller, claimed: str, findings: Sequence[dict[str, object]]) -> str:
    return call_tool(
        "atlas_submit_inferences",
        {"project": build_test_project().id, "task_id": task_id_of(claimed), "findings": list(findings)},
    )


def render_orders_again(data_dir: Path, call_tool: ToolCaller) -> str:
    """A new field of orders gives its rendering a new revision; the plan pends its infer task again. Returns the
    claim-task result of that task."""
    placed = catalog_claim({"kind": "field", "ref": field("shop", "orders", "placed_at"), "data_type": "date"}, 6)
    fill(data_dir, claims=[placed])
    base = {"project": build_test_project().id}
    call_tool("atlas_add_datasets", {**base, "system": "system:shop"})
    call_tool("atlas_plan_inference", base)
    return claim_infer_task(call_tool, "system:shop")


def inferred_descriptions_of_orders(data_dir: Path, atlas_databases: Atlases) -> list[str]:
    """The texts of the inferred descriptions of orders in force."""
    with atlas_databases.open(data_dir).writer.connect() as connection:
        return list(
            connection.scalars(
                select(orm.Description.text)
                .join(orm.Claim, orm.Claim.id == orm.Description.claim)
                .where(orm.Description.subject == "dataset:shop/orders", orm.Claim.evidence_kind == "inference")
                .order_by(orm.Description.text)
            )
        )


def test_a_second_run_of_an_infer_task_does_not_see_what_the_first_run_stated_and_states_the_dataset_anew(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop, rendered; the infer task of orders describes it.
    Act: a new field of orders renders it again; the second run of its infer task states another description.
    Assert: the second claim-task result does not list the first description, and orders has one inferred
    description in force, the second.
    """
    shop = rendered_shop(data_dir, call_tool)
    submit_inferences(call_tool, claim_infer_task(call_tool, "system:shop"), [])
    first = claim_infer_task(call_tool, "system:shop")
    submit_inferences(call_tool, first, [description_finding("One row per order.", [shop[3].id])])

    second = render_orders_again(data_dir, call_tool)
    submit_inferences(call_tool, second, [description_finding("Each order of a customer.", [shop[3].id])])

    assert "dataset:shop/orders" in first and "dataset:shop/orders" in second
    assert "One row per order." not in second
    assert inferred_descriptions_of_orders(data_dir, atlas_databases) == ["Each order of a customer."]


def test_an_ignored_argument_with_content_keeps_an_infer_task_open_and_withdraws_nothing(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop, rendered; an earlier infer task of orders described it; a new field renders orders again and
    its infer task is claimed.
    Act: submit an empty findings list with the findings under the misnamed argument `finding`; then submit the
    findings in `findings`.
    Assert: the first call records nothing, says so on its first line, and leaves the earlier description in force
    and the task claimed with the same attempts and lease time; the second call ends the task, and the new
    description replaces the earlier one.
    """
    shop = rendered_shop(data_dir, call_tool)
    submit_inferences(call_tool, claim_infer_task(call_tool, "system:shop"), [])
    submit_inferences(
        call_tool, claim_infer_task(call_tool, "system:shop"), [description_finding("One row per order.", [shop[3].id])]
    )
    claimed = render_orders_again(data_dir, call_tool)
    task = task_id_of(claimed)
    claimed_task = task_record(data_dir, task)
    findings = [description_finding("Each order of a customer.", [shop[3].id])]

    misnamed = call_tool(
        "atlas_submit_inferences",
        {"project": build_test_project().id, "task_id": task, "findings": [], "finding": findings},
    )
    held = task_record(data_dir, task)
    held_descriptions = inferred_descriptions_of_orders(data_dir, atlas_databases)
    done = submit_inferences(call_tool, claimed, findings)

    assert misnamed.splitlines() == [
        "The task is still open, and this call used no attempt. No finding was recorded: the findings of an infer "
        "task are recorded as one complete set.",
        "note: finding is not an argument of atlas_submit_inferences, so it was ignored: use findings.",
        "Submit all findings in findings, or submit an empty findings list to end the task.",
    ]
    assert held_descriptions == ["One row per order."]
    assert (held.state, held.attempts, held.leased_at) == ("claimed", claimed_task.attempts, claimed_task.leased_at)
    assert done.endswith("Task done.")
    assert inferred_descriptions_of_orders(data_dir, atlas_databases) == ["Each order of a customer."]


def test_a_later_infer_task_keeps_and_lists_a_description_that_a_person_upheld(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop, rendered; the infer task of orders describes it, and the user upholds that description.
    Act: a new field of orders renders it again; the second run states another description.
    Assert: the second claim-task result lists the upheld description, and both descriptions are in force.
    """
    shop = rendered_shop(data_dir, call_tool)
    submit_inferences(call_tool, claim_infer_task(call_tool, "system:shop"), [])
    submit_inferences(
        call_tool,
        claim_infer_task(call_tool, "system:shop"),
        [description_finding("One row per order.", [shop[3].id])],
    )
    with atlas_databases.open(data_dir).writer.begin() as connection:
        upheld = connection.scalar(select(orm.InferredIn.claim))
    call_tool(
        "atlas_record_verdicts",
        {
            "project": build_test_project().id,
            "judgments": [{"outcome": "upheld", "claim": upheld, "method": "stated"}],
            "person": "user",
        },
    )

    second = render_orders_again(data_dir, call_tool)
    submit_inferences(call_tool, second, [description_finding("Each order of a customer.", [shop[3].id])])

    assert "One row per order." in second
    assert inferred_descriptions_of_orders(data_dir, atlas_databases) == [
        "Each order of a customer.",
        "One row per order.",
    ]


def test_an_exact_run_that_no_longer_derives_a_join_that_a_person_upheld_leaves_it_in_force(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop and the join that the exact inference states, which the user upholds.
    Act: a source states a foreign key on the same pair, and the exact inference runs again.
    Assert: the run withdraws the join, and it stays upheld.
    """
    shop = shop_claims()
    fill(data_dir, claims=shop)
    base = {"project": build_test_project().id}
    call_tool("atlas_infer", base)
    with atlas_databases.open(data_dir).writer.begin() as connection:
        join = connection.scalar(select(orm.Claim.id).where(orm.Claim.producer_name == "infer"))
    call_tool(
        "atlas_record_verdicts",
        {**base, "judgments": [{"outcome": "upheld", "claim": join, "method": "stated"}], "person": "user"},
    )
    foreign_key = reported_claim(
        {
            "kind": "foreign_key",
            "fields": [field("shop", "orders", "customer_id")],
            "references": [field("shop", "customers", "customer_id")],
        }
    )
    fill(data_dir, claims=[foreign_key])

    answer = call_tool("atlas_infer", base)
    with atlas_databases.open(data_dir).writer.connect() as connection:
        state = connection.scalar(select(orm.Claim.state).where(orm.Claim.id == join))

    assert answer.startswith("Stated 0 new inferred joins. 0 earlier ones still follow and 1 no longer follow.")
    assert state == "upheld"


def test_two_runs_that_state_one_join_on_the_same_claims_keep_one_claim_and_what_rests_on_it(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop, rendered; the infer task of orders states a join, and the infer task of customers states a
    description that rests on that join.
    Act: a new field of orders renders it again; the second run states the join on the same claims with another
    reason.
    Assert: the store holds one claim for the join, in force with its first reason, and the description of
    customers stays in force.
    """
    shop = rendered_shop(data_dir, call_tool)
    customers = claim_infer_task(call_tool, "system:shop")
    orders = claim_infer_task(call_tool, "system:shop", "top")
    basis = [shop[3].id, shop[5].id]
    join = join_payload(field("shop", "orders", "customer_id"), field("shop", "customers", "customer_id"))

    def join_finding(reason: str) -> dict[str, object]:
        return {"statement": join, "rests_on": basis, "method": "names_and_use", "reason": reason}

    submit_inferences(call_tool, orders, [join_finding("the names agree")])
    with atlas_databases.open(data_dir).writer.connect() as connection:
        join_id = connection.scalar(select(orm.Claim.id).where(orm.Claim.kind == "relationship"))
    if join_id is None:
        pytest.fail("the first run stated no join")
    described: dict[str, object] = {
        "statement": {"kind": "description", "subject": dataset("shop", "customers"), "text": "Buyers of orders."},
        "rests_on": [join_id],
        "method": "names_and_use",
        "reason": "orders join it",
    }
    submit_inferences(call_tool, customers, [described])

    submit_inferences(call_tool, render_orders_again(data_dir, call_tool), [join_finding("the key names match")])
    with atlas_databases.open(data_dir).writer.connect() as connection:
        joins = connection.execute(select(orm.Claim.id, orm.Claim.state).where(orm.Claim.kind == "relationship")).all()
        description_state = connection.scalar(
            select(orm.Claim.state).where(orm.Claim.kind == "description", orm.Claim.producer_name == "atlas-reasoner")
        )
        reason = connection.scalar(select(orm.Claim.record).where(orm.Claim.id == join_id))

    assert [tuple(row) for row in joins] == [(join_id, "unverified")]
    assert description_state == "unverified"
    assert reason is not None and "the names agree" in reason


def test_a_second_run_sees_the_trace_stop_that_the_first_run_filled_and_keeps_one_derivation(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop, rendered; the trace of orders stops at orders, and the first run of its infer task states a
    derivation of orders from customers.
    Act: a new field of orders renders it again; the second run states the derivation again on the same claims.
    Assert: the second claim-task result names orders as a stop again, and one derivation claim is in force.
    """
    shop = rendered_shop(data_dir, call_tool)
    submit_inferences(call_tool, claim_infer_task(call_tool, "system:shop"), [])
    first = claim_infer_task(call_tool, "system:shop")
    source: dict[str, object] = {
        "statement": {
            "kind": "derivation",
            "target": dataset("shop", "orders"),
            "source": dataset("shop", "customers"),
            "transformation": "copy",
        },
        "rests_on": [shop[1].id, shop[2].id],
        "method": "source_trace",
        "reason": "the names show it",
    }
    submit_inferences(call_tool, first, [source])

    second = render_orders_again(data_dir, call_tool)
    submit_inferences(call_tool, second, [source])
    with atlas_databases.open(data_dir).writer.connect() as connection:
        derivations = connection.scalars(select(orm.Claim.state).where(orm.Claim.kind == "derivation")).all()

    assert first.splitlines()[-1] == "upstream trace stops at: dataset:shop/orders"
    assert second.splitlines()[-1] == "upstream trace stops at: dataset:shop/orders"
    assert derivations == ["unverified"]


def test_an_infer_task_lists_each_writer_of_the_dataset_with_its_access_claims_and_one_that_reads_nothing(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop, rendered, with a routine that reads customers and writes orders, a routine that reads only
    a field of orders and writes orders, and an open relation that lets a login insert into orders.
    Act: claim the infer task of orders.
    Assert: the task lists each writer with each of its access claims, its read of customers included, oldest
    claim first; it marks the writer whose only read is of orders itself as one that reads no other dataset; it
    lists the open relation with the claims about orders.
    """
    loader, entry = process(system("shop"), "load_orders"), process(system("shop"), "enter_order")
    accesses = [
        read_claim({"kind": "process", "ref": loader}, "shop/load_orders.sql", 1),
        read_claim({"kind": "process", "ref": entry}, "shop/enter_order.sql", 1),
        read_claim(
            {"kind": "access", "process": loader, "asset": dataset("shop", "customers"), "mode": "read"},
            "shop/load_orders.sql",
            2,
        ),
        read_claim(
            {"kind": "access", "process": loader, "asset": dataset("shop", "orders"), "mode": "write"},
            "shop/load_orders.sql",
            3,
            1,
        ),
        read_claim(
            {"kind": "access", "process": entry, "asset": dataset("shop", "orders"), "mode": "write"},
            "shop/enter_order.sql",
            2,
        ),
        read_claim(
            {"kind": "access", "process": entry, "asset": field("shop", "orders", "customer_id"), "mode": "read"},
            "shop/enter_order.sql",
            3,
            1,
        ),
    ]
    login = "login:order_app"
    permission = read_claim(
        {"kind": "open_relation", "subject": login, "relation": "may insert into", "other": dataset("shop", "orders")},
        "shop/grants.sql",
        1,
    )
    fill(
        data_dir,
        claims=[*shop_claims(), *accesses, read_claim({"kind": "open_element", "ref": login}, "shop/grants.sql", 1)],
    )
    fill(data_dir, claims=[permission])
    base = {"project": build_test_project().id}
    call_tool("atlas_add_datasets", {**base, "system": "system:shop"})
    call_tool("atlas_plan_inference", base)
    claimed = [claim_infer_task(call_tool, "system:shop", model) for model in ("mid", "top")]

    (task,) = [text for text in claimed if text.splitlines()[0].endswith(": dataset:shop/orders")]
    lines = task.splitlines()
    start = lines.index("processes that write the dataset or its fields, each with its access claims in force:")
    assert any(line.startswith(f"{permission.id} ") for line in lines[:start])
    assert lines[start + 1 : start + 7] == [
        "process:system:shop/enter_order (reads no other dataset):",
        f"  {accesses[4].id} process:system:shop/enter_order writes dataset:shop/orders",
        f"  {accesses[5].id} process:system:shop/enter_order reads field:shop/orders/customer_id",
        "process:system:shop/load_orders:",
        f"  {accesses[2].id} process:system:shop/load_orders reads dataset:shop/customers",
        f"  {accesses[3].id} process:system:shop/load_orders writes dataset:shop/orders",
    ]


def fk_index(system_name: str, dataset_name: str, key: str, line: int, name: str | None = None) -> Claim:
    """An index on one field, named as a foreign key, as the catalog states it."""
    return catalog_claim(
        {
            "kind": "index",
            "fields": [field(system_name, dataset_name, key)],
            "name": name or f"FK_{dataset_name}_{key}",
            "unique": False,
        },
        line,
    )


def warehouse_claims() -> list[Claim]:
    """
    A warehouse with a dimension Date keyed by the field Date, a dimension Customer keyed by Customer Key, and a
    fact Order with the field Order Date Key, which an index named as a foreign key covers.
    """
    return [
        *key_claims("dw", "Date", "Date", 1),
        *key_claims("dw", "Customer", "Customer Key", 3),
        catalog_claim({"kind": "field", "ref": field("dw", "Order", "Order Date Key"), "data_type": "int"}, 5),
        fk_index("dw", "Order", "Order Date Key", 6),
    ]


def test_a_field_of_an_index_named_as_a_foreign_key_joins_the_key_of_the_dataset_that_its_name_holds() -> None:
    """
    Arrange: the warehouse, whose fact field Order Date Key is the single field of the index FK_Order_Order Date
    Key, and whose name holds the name of the dimension Date.
    Act: run the exact inference.
    Assert: one many-to-one join to the key of Date by the index name, resting on the index, both declarations and
    the primary key, with a reason that names the index and the dataset.
    """
    claims = warehouse_claims()

    (join,) = exact_joins(facts_of(claims), infer_script(), recorded())

    assert joins_of([join]) == [("field:dw/Order/Order Date Key", "field:dw/Date/Date", "index_name")]
    assert basis_of(join.evidence) == tuple(sorted(claim.id for claim in (claims[0], claims[1], claims[4], claims[5])))
    match join.statement, join.evidence:
        case Relationship(cardinality=cardinality), Inference(reason=reason):
            assert cardinality is Cardinality.many_to_one
            assert reason == (
                "the name of the index FK_Order_Order Date Key on Order Date Key marks a foreign key, and Order "
                "Date Key holds the name of the dataset dataset:dw/Date"
            )
        case _:
            pytest.fail("not an inferred join")


@pytest.mark.parametrize(
    ("extra", "joined"),
    [
        pytest.param([], ["field:dw/Date/Date"], id="the index alone"),
        pytest.param([*key_claims("dw", "Order Date", "Id", 7)], ["field:dw/Order Date/Id"], id="most words win"),
        pytest.param([*key_claims("dw", "Order", "Code", 7)], ["field:dw/Date/Date"], id="own dataset ignored"),
        pytest.param([*key_claims("dw", "Orders", "Code", 7)], [], id="a tie joins nothing"),
        pytest.param([*key_claims("other", "Day", "Date", 7)], ["field:dw/Date/Date"], id="other system ignored"),
    ],
)
def test_the_dataset_with_the_most_name_words_wins_and_a_tie_joins_nothing(
    extra: list[Claim], joined: list[str]
) -> None:
    """
    Arrange: the warehouse with another dataset and its key: none, Order Date, the fact Order itself, Orders, or a
    dataset of another system.
    Act: run the exact inference.
    Assert: Order Date Key joins the key of the matching dataset with the most name words of its system, not of
    its own, and nothing when two such datasets have as many.
    """
    joins = exact_joins(facts_of([*warehouse_claims(), *extra]), infer_script(), recorded())

    assert [right for left, right, _ in joins_of(joins) if left == "field:dw/Order/Order Date Key"] == joined


@pytest.mark.parametrize(
    ("index_name", "count"),
    [("FK_Order_Date", 1), ("fkOrderDate", 1), ("IX_Order_Date", 0), ("FKey_Order_Date", 0)],
)
def test_only_an_index_whose_name_starts_with_the_word_fk_marks_a_foreign_key(index_name: str, count: int) -> None:
    """
    Arrange: the warehouse with the index of the fact field named in several ways.
    Act: run the exact inference.
    Assert: a join only when the first word of the index name is FK.
    """
    claims = warehouse_claims()
    claims[5] = fk_index("dw", "Order", "Order Date Key", 6, index_name)

    assert len(exact_joins(facts_of(claims), infer_script(), recorded())) == count


def test_an_index_on_two_fields_or_a_join_in_force_or_by_a_key_name_stops_the_index_join() -> None:
    """
    Arrange: the warehouse three times: with the index on two fields; with a foreign key that a source states on
    the fact field; with a dimension Ship Date keyed by Ship Date Key and a fact field Ship Date Key, which the key
    name joins and an index named as a foreign key covers.
    Act: run the exact inference on each.
    Assert: no join by the index in the first two; in the third, Ship Date Key joins only by its key name.
    """
    claims = warehouse_claims()
    pair = catalog_claim(
        {
            "kind": "index",
            "fields": [field("dw", "Order", "Order Date Key"), field("dw", "Order", "Customer Key")],
            "name": "FK_Order_Date",
            "unique": False,
        },
        6,
    )
    stated = reported_claim(
        {
            "kind": "foreign_key",
            "fields": [field("dw", "Order", "Order Date Key")],
            "references": [field("dw", "Date", "Date")],
        }
    )
    ship_date = [
        *key_claims("dw", "Ship Date", "Ship Date Key", 7),
        catalog_claim({"kind": "field", "ref": field("dw", "Order", "Ship Date Key"), "data_type": "int"}, 9),
        fk_index("dw", "Order", "Ship Date Key", 10),
    ]

    two_fields = exact_joins(facts_of([*claims[:5], pair]), infer_script(), recorded())
    in_force = exact_joins(facts_of([*claims, stated]), infer_script(), recorded())
    by_name = exact_joins(facts_of([*claims, *ship_date]), infer_script(), recorded())

    assert (two_fields, in_force) == ([], [])
    assert sorted(joins_of(by_name)) == [
        ("field:dw/Order/Order Date Key", "field:dw/Date/Date", "index_name"),
        ("field:dw/Order/Ship Date Key", "field:dw/Ship Date/Ship Date Key", "key_name"),
    ]


@pytest.mark.parametrize(("data_type", "count"), [("int", 1), ("varchar(8)", 0), ("geography", 1)])
def test_an_index_join_needs_data_types_of_one_family(data_type: str, count: int) -> None:
    """
    Arrange: the warehouse with the fact field of a data type against the integer key of Date.
    Act: run the exact inference.
    Assert: a join only when the types are of one family or one of them is unknown to the inference.
    """
    claims = warehouse_claims()
    claims[4] = catalog_claim(
        {"kind": "field", "ref": field("dw", "Order", "Order Date Key"), "data_type": data_type}, 5
    )

    assert len(exact_joins(facts_of(claims), infer_script(), recorded())) == count


def test_a_second_run_adds_no_index_join_and_a_run_withdraws_one_that_no_longer_follows(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the warehouse in the atlas.
    Act: run atlas_infer twice, then add a foreign key that a source states on the fact field and run it again.
    Assert: the first run states the index join, the second adds nothing and restates it, and the third
    withdraws it, which goes stale.
    """
    claims = warehouse_claims()
    fill(data_dir, claims=claims)
    (join,) = exact_joins(facts_of(claims), infer_script(), recorded())
    project = {"project": build_test_project().id}

    first = call_tool("atlas_infer", project)
    second = call_tool("atlas_infer", project)
    fill(
        data_dir,
        claims=[
            reported_claim(
                {
                    "kind": "foreign_key",
                    "fields": [field("dw", "Order", "Order Date Key")],
                    "references": [field("dw", "Date", "Date")],
                }
            )
        ],
    )
    third = call_tool("atlas_infer", project)
    with atlas_databases.open(data_dir).reader.connect() as connection:
        state = states_of(connection, join)

    assert first.startswith("Stated 1 new inferred joins. 0 earlier ones still follow and 0 no longer follow.")
    assert second.startswith("Stated 0 new inferred joins. 1 earlier ones still follow and 0 no longer follow.")
    assert third.startswith("Stated 0 new inferred joins. 0 earlier ones still follow and 1 no longer follow.")
    assert state == ["stale"]


def test_a_join_of_the_reasoner_neither_blocks_nor_follows_the_index_join_over_runs(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the warehouse in the atlas with its index join, and a join of the reasoner on the same field that
    rests on the index join.
    Act: run atlas_infer four times.
    Assert: each run restates the index join, and both joins stay unverified.
    """
    claims = warehouse_claims()
    fill(data_dir, claims=claims)
    (join,) = exact_joins(facts_of(claims), infer_script(), recorded())
    project = {"project": build_test_project().id}
    call_tool("atlas_infer", project)
    reasoned = inferred(
        join_payload(field("dw", "Order", "Order Date Key"), field("dw", "Date", "Date")), [join], minutes=5
    )
    fill(data_dir, claims=[reasoned])

    answers: list[str] = []
    states: list[list[str | None]] = []
    for _ in range(4):
        answers.append(call_tool("atlas_infer", project))
        with atlas_databases.open(data_dir).reader.connect() as connection:
            states.append(states_of(connection, join, reasoned))

    assert all(answer.startswith("Stated 0 new inferred joins. 1 earlier ones still follow") for answer in answers)
    assert states == [["unverified", "unverified"]] * 4


def test_a_field_referenced_by_others_still_joins_by_its_index_and_a_source_join_to_any_target_blocks_it() -> None:
    """
    Arrange: the warehouse with a foreign key of a line table that references the fact field; then with a join that
    a source states from the fact field to a calendar table.
    Act: run the exact inference on each.
    Assert: the referenced field joins Date by its index; the field with its own source join gets no index join.
    """
    claims = warehouse_claims()
    referenced = reported_claim(
        {
            "kind": "foreign_key",
            "fields": [field("dw", "Line", "Order Date Key")],
            "references": [field("dw", "Order", "Order Date Key")],
        }
    )
    elsewhere = reported_claim(join_payload(field("dw", "Order", "Order Date Key"), field("dw", "Calendar", "Day")))

    right_side = exact_joins(facts_of([*claims, referenced]), infer_script(), recorded())
    left_side = exact_joins(facts_of([*claims, elsewhere]), infer_script(), recorded())

    assert joins_of(right_side) == [("field:dw/Order/Order Date Key", "field:dw/Date/Date", "index_name")]
    assert left_side == []


def test_the_trace_reaches_the_fields_of_a_dataset_it_reaches_and_a_closed_cycle_has_no_stop(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: a, which b feeds at dataset level; a field of b that a field of c feeds; c fed by nothing. Then two
    datasets d and e whose fields feed each other.
    Act: find where the traces of a and of d stop.
    Assert: the trace of a stops at c; the trace of d has no stop, and its infer task says none.
    """
    systems = [reported_claim({"kind": "system", "ref": system("dw")})]
    declared = [
        catalog_claim({"kind": "dataset", "ref": dataset("dw", name)}, line)
        for line, name in enumerate(["a", "b", "c", "d", "e"], start=1)
    ]
    fields = [
        catalog_claim({"kind": "field", "ref": field("dw", name, "x"), "data_type": "int"}, line)
        for line, name in enumerate(["b", "c", "d", "e"], start=6)
    ]
    derivations = [
        read_claim(derivation_payload(dataset("dw", "a"), dataset("dw", "b")), "etl/a.sql", 1),
        read_claim(derivation_payload(field("dw", "b", "x"), field("dw", "c", "x")), "etl/b.sql", 1),
        read_claim(derivation_payload(field("dw", "d", "x"), field("dw", "e", "x")), "etl/d.sql", 1),
        read_claim(derivation_payload(field("dw", "e", "x"), field("dw", "d", "x")), "etl/e.sql", 1),
    ]
    fill(data_dir, claims=[*systems, *declared, *fields, *derivations])
    base = {"project": build_test_project().id}
    call_tool("atlas_add_datasets", {**base, "system": "system:dw"})
    call_tool("atlas_plan_inference", base)
    tasks = [claim_infer_task(call_tool, "system:dw", f"reasoner {number}") for number in range(5)]
    with atlas_databases.open(data_dir).reader.connect() as connection:
        far = upstream_trace_stops(connection, "dataset:dw/a", frozenset(), read_merges(connection))

    (task_of_d,) = [text for text in tasks if text.splitlines()[0].endswith(": dataset:dw/d")]
    assert far == [TraceStop("dataset:dw/c", ())]
    assert task_of_d.splitlines()[-1] == "upstream trace stops at: none; each dataset of the trace is fed"


def derivation_payload(target: Payload, source: Payload) -> Payload:
    return {"kind": "derivation", "target": target, "source": source, "transformation": "identity"}


def test_a_second_run_sees_the_stop_and_the_writers_without_what_the_first_run_stated_and_the_lookup_sees_it(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop, rendered, and a routine that the code declares; run 1 of the infer task of orders states
    that customers feeds orders and that the routine writes orders.
    Act: orders is rendered again and run 2 of its infer task is claimed; orders is traced upstream.
    Assert: run 2 names orders as a stop again and lists no writer; the lookup shows the store as it is, with
    customers as the only stop.
    """
    shop = rendered_shop(data_dir, call_tool)
    loader = process(system("shop"), "load_orders")
    declared = read_claim({"kind": "process", "ref": loader}, "shop/load_orders.sql", 1)
    fill(data_dir, claims=[declared])
    submit_inferences(call_tool, claim_infer_task(call_tool, "system:shop"), [])
    first = claim_infer_task(call_tool, "system:shop")
    fed: dict[str, object] = {
        "statement": derivation_payload(dataset("shop", "orders"), dataset("shop", "customers")),
        "rests_on": [shop[3].id, shop[4].id],
        "method": "source_trace",
        "reason": "the orders hold the customers",
    }
    written: dict[str, object] = {
        "statement": {"kind": "access", "process": loader, "asset": dataset("shop", "orders"), "mode": "write"},
        "rests_on": [declared.id],
        "method": "source_trace",
        "reason": "the routine is named for the orders",
    }
    submit_inferences(call_tool, first, [fed, written])

    second = render_orders_again(data_dir, call_tool)
    upstream = call_tool("atlas_upstream", {"key": "dataset:shop/orders"})

    lines = second.splitlines()
    start = lines.index("processes that write the dataset or its fields, each with its access claims in force:")
    assert first.splitlines()[-1] == "upstream trace stops at: dataset:shop/orders"
    assert lines[start + 1] == "(none)"
    assert lines[-1] == "upstream trace stops at: dataset:shop/orders"
    assert "load_orders" not in second
    assert upstream.splitlines()[-1] == "upstream trace stops at: dataset:shop/customers"


def test_a_source_join_written_with_the_key_on_the_left_stops_the_index_join_on_that_pair() -> None:
    """
    Arrange: the warehouse with a join that a source states from the key of Date to the fact field Order Date Key,
    the key on the left side, and the index named as a foreign key on the fact field.
    Act: run the exact inference.
    Assert: no inferred join, as the source join holds the pair.
    """
    stated = reported_claim(join_payload(field("dw", "Date", "Date"), field("dw", "Order", "Order Date Key")))

    assert exact_joins(facts_of([*warehouse_claims(), stated]), infer_script(), recorded()) == []
