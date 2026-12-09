from collections.abc import Iterable
from pathlib import Path

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import (
    Claim,
    Inference,
    InferenceMethod,
    InferenceMethodName,
    Person,
    Reason,
    Rejected,
    Script,
)
from agent_skills_mcp.atlas.merge_rules import MergeFacts, same_as_by_rules
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import SameAs
from tests.atlas_db import build_test_project, fill, records_by
from tests.atlas_payloads import Payload, concept, dataset, field, system
from tests.conftest import ToolCaller
from tests.test_atlas_merges import at, same_as, stated


def facts_of(claims: Iterable[Claim], rejected: Iterable[Claim] = ()) -> MergeFacts:
    claims = list(claims)
    return MergeFacts(
        declarations=[
            claim
            for claim in claims
            if claim.statement.kind in {"concept", "person", "namespace", "dataset", "field", "open_element"}
        ],
        glossaries=[claim for claim in claims if claim.statement.kind == "concept_glossary"],
        default_glossary="glossary:default",
        rejected=list(rejected),
    )


def merges_by_rules(claims: Iterable[Claim], rejected: Iterable[Claim] = ()) -> list[Claim]:
    return same_as_by_rules(facts_of(claims, rejected), Script(kind="script", name="same-as"), at(30))


def ends_of(claims: Iterable[Claim]) -> list[tuple[str, str]]:
    ends: list[tuple[str, str]] = []
    for claim in claims:
        match claim.statement:
            case SameAs(merged=merged, kept=kept):
                ends.append((key_of(merged), key_of(kept)))
            case _:
                raise TypeError(f"{claim.id} is not a same-as claim")
    return ends


def method_of(claim: Claim) -> InferenceMethodName:
    match claim.evidence:
        case Inference(method=method):
            return method
        case _:
            raise TypeError(f"{claim.id} is not inferred")


def person(key: str, name: str) -> Payload:
    return {"kind": "person", "ref": f"person:{key}", "name": name}


def concepts_with_a_shared_name() -> list[Claim]:
    """Order value, and a total whose declaration names it 'Order_Value'."""
    return [
        stated({"kind": "concept", "ref": concept("order-value"), "definition": "What an order is worth."}),
        stated(
            {
                "kind": "concept",
                "ref": concept("order-total"),
                "name": "Order_Value",
                "definition": "The sum of an order.",
            },
            1,
        ),
    ]


def test_two_concepts_of_one_glossary_with_a_name_equal_in_key_form_are_merged() -> None:
    """
    Arrange: order-total is declared with the name 'Order_Value'; order-value is declared with that key.
    Act: apply the exact merge rules.
    Assert: one same-as claim, by the method same_concept_name, resting on both declarations.
    """
    claims = concepts_with_a_shared_name()

    (merge,) = merges_by_rules(claims)

    assert ends_of([merge]) == [("concept:order-value", "concept:order-total")]
    assert method_of(merge) == InferenceMethod.same_concept_name
    assert isinstance(merge.evidence, Inference)
    assert set(merge.evidence.rests_on) == {claim.id for claim in claims}


def test_two_concepts_of_two_glossaries_are_not_merged_by_a_shared_name() -> None:
    """
    Arrange: the concepts of the shared name, order-total in the glossary sales.
    Act: apply the exact merge rules.
    Assert: no claim.
    """
    claims = [
        *concepts_with_a_shared_name(),
        stated({"kind": "concept_glossary", "concept": concept("order-total"), "glossary": "glossary:sales"}),
    ]

    assert merges_by_rules(claims) == []


def test_two_persons_whose_names_differ_in_case_punctuation_and_runs_of_blanks_are_merged() -> None:
    """
    Arrange: the persons 'Dr. Ng' and 'dr  ng', and 'Dr Nguyen'.
    Act: apply the exact merge rules.
    Assert: one same-as claim by the method same_person_name, of the first two.
    """
    claims = [
        stated(person("dr.-ng", "Dr. Ng")),
        stated(person("dr-ng", "dr  ng")),
        stated(person("dr-nguyen", "Dr Nguyen")),
    ]

    (merge,) = merges_by_rules(claims)

    assert ends_of([merge]) == [("person:dr.-ng", "person:dr-ng")]
    assert method_of(merge) == InferenceMethod.same_person_name


def test_two_persons_whose_names_differ_in_a_blank_are_not_merged() -> None:
    """
    Arrange: the persons 'Ed Ward' and 'Edward'.
    Act: apply the exact merge rules.
    Assert: no claim: a blank stays.
    """
    claims = [stated(person("ed-ward", "Ed Ward")), stated(person("edward", "Edward"))]

    assert merges_by_rules(claims) == []


def test_a_name_statement_about_a_person_shows_nothing_to_the_rule() -> None:
    """
    Arrange: Robert King and Robert Smith, each with the name statement 'Bob'.
    Act: apply the exact merge rules.
    Assert: no claim.
    """
    claims = [
        stated(person("robert-king", "Robert King")),
        stated(person("robert-smith", "Robert Smith")),
        stated({"kind": "name", "subject": "person:robert-king", "name": "Bob"}),
        stated({"kind": "name", "subject": "person:robert-smith", "name": "Bob"}),
    ]

    assert merges_by_rules(claims) == []


def test_two_concepts_that_share_an_acronym_by_name_statements_are_not_merged() -> None:
    """
    Arrange: accounts receivable and annual revenue, each with the name statement 'AR'.
    Act: apply the exact merge rules.
    Assert: no claim.
    """
    claims = [
        stated({"kind": "concept", "ref": concept("accounts-receivable"), "definition": "Money owed to us."}),
        stated({"kind": "concept", "ref": concept("annual-revenue"), "definition": "Revenue of a year."}),
        stated({"kind": "name", "subject": concept("accounts-receivable"), "name": "AR"}),
        stated({"kind": "name", "subject": concept("annual-revenue"), "name": "AR"}),
    ]

    assert merges_by_rules(claims) == []


def test_an_open_element_of_a_known_word_merges_into_the_element_of_its_key_path() -> None:
    """
    Arrange: the dataset dw/sales/orders, the open elements TABLE dw/Sales/Orders and widget dw/sales/orders, and the
    open element column dw/sales/orders/id with the field of that path.
    Act: apply the exact merge rules.
    Assert: the table merges into the dataset and the column into the field, by the method same_key_path; the widget
    merges into nothing.
    """
    claims = [
        stated({"kind": "system", "ref": system("dw")}),
        stated({"kind": "dataset", "ref": dataset("dw", "sales", "orders")}),
        stated({"kind": "field", "ref": field("dw", "sales", "orders", "id")}),
        stated({"kind": "open_element", "ref": "table:dw%2FSales%2FOrders", "name": "dw/Sales/Orders"}),
        stated({"kind": "open_element", "ref": "widget:dw%2Fsales%2Forders", "name": "dw/sales/orders"}),
        stated({"kind": "open_element", "ref": "column:dw%2Fsales%2Forders%2Fid", "name": "dw/sales/orders/id"}),
    ]

    merges = merges_by_rules(claims)

    assert sorted(ends_of(merges)) == [
        ("column:dw%2Fsales%2Forders%2Fid", "field:dw/sales/orders/id"),
        ("table:dw%2Fsales%2Forders", "dataset:dw/sales/orders"),
    ]
    assert {method_of(merge) for merge in merges} == {InferenceMethod.same_key_path}


def test_a_rejected_merge_is_never_stated_again() -> None:
    """
    Arrange: the concepts of the shared name, and a rejected same-as claim of the pair in the other direction.
    Act: apply the exact merge rules.
    Assert: no claim.
    """
    rejected = stated(same_as(concept("order-total"), concept("order-value")))

    assert merges_by_rules(concepts_with_a_shared_name(), [rejected]) == []


def test_one_store_gives_one_result_in_any_order() -> None:
    """
    Arrange: the concepts of the shared name and two persons of one name.
    Act: apply the exact merge rules to the claims and to the claims in reverse order.
    Assert: the same claims.
    """
    claims = [
        *concepts_with_a_shared_name(),
        stated(person("ann-lee", "Ann Lee")),
        stated(person("ann-lee.", "Ann Lee.")),
    ]

    assert merges_by_rules(claims) == merges_by_rules(list(reversed(claims)))


def test_atlas_infer_states_a_merge_once_and_never_again_after_a_rejection(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the concepts of the shared name in the store.
    Act: run atlas_infer, look up the merged concept, run atlas_infer again, reject the merge, and run it a third time.
    Assert: the first run states one merge and the lookup answers for the kept concept with the method; the second
    run restates it; the third states nothing and the merge is gone from the lookup.
    """
    fill(data_dir, claims=concepts_with_a_shared_name())
    project = build_test_project().id

    first = call_tool("atlas_infer", {"project": project})
    (record,) = records_by(data_dir, orm.Claim, "same-as")
    merge = Claim.model_validate_json(record)
    about = call_tool("atlas_about", {"key": "concept:order-total"})
    second = call_tool("atlas_infer", {"project": project})
    rejection = Rejected(
        outcome="rejected",
        claim=merge.id,
        producer=Person(kind="person", name="jane"),
        recorded=at(40),
        reason=Reason.wrong_thing,
    )
    fill(data_dir, verdicts=[rejection])
    third = call_tool("atlas_infer", {"project": project})
    after = call_tool("atlas_about", {"key": "concept:order-total"})

    assert "Stated 1 new merges by exact rules. 0 earlier ones still follow and 0 no longer follow." in first
    assert about.splitlines()[0].startswith("concept:order-total is merged into concept:order-value")
    assert f"{merge.id} unverified by script same-as, inferred by same_concept_name" in about
    assert "Stated 0 new merges by exact rules. 1 earlier ones still follow and 0 no longer follow." in second
    assert "Stated 0 new merges by exact rules. 0 earlier ones still follow and 0 no longer follow." in third
    assert "merged into" not in after


def test_an_open_element_whose_key_path_two_known_elements_share_merges_into_neither() -> None:
    """
    Arrange: the datasets dw/Orders and dw/orders, whose key paths are equal in key form, and the open element
    table dw/orders.
    Act: apply the exact merge rules.
    Assert: no claim.
    """
    claims = [
        stated({"kind": "dataset", "ref": dataset("dw", "Orders")}),
        stated({"kind": "dataset", "ref": dataset("dw", "orders")}),
        stated({"kind": "open_element", "ref": "table:dw%2Forders", "name": "dw/orders"}),
    ]

    assert merges_by_rules(claims) == []


def test_an_abbreviation_is_not_a_name_that_merges_two_concepts(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the concepts gross-margin, with the abbreviation GM, and gm.
    Act: run atlas_infer.
    Assert: it states no merge.
    """
    fill(
        data_dir,
        claims=[
            stated({"kind": "concept", "ref": concept("gross-margin"), "definition": "Revenue less cost."}),
            stated({"kind": "abbreviation", "concept": concept("gross-margin"), "text": "GM"}),
            stated({"kind": "concept", "ref": concept("gm"), "definition": "General manager."}),
        ],
    )

    answer = call_tool("atlas_infer", {"project": build_test_project().id})

    assert "Stated 0 new merges by exact rules." in answer
