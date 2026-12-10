import zipfile
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import Agent, Claim, Passage, Person, Reason, Rejected
from tests.atlas_db import build_test_project, fill, records_by
from tests.atlas_payloads import Payload, concept, parse
from tests.conftest import ToolCaller, tool_caller
from tests.test_atlas_build_tools import refusal
from tests.test_atlas_export import shop
from tests.test_atlas_merge_rules import concepts_with_a_shared_name
from tests.test_atlas_merges import at, stated
from tests.test_atlas_open_lists import NOTE, tracked_notes


def declared(name: str, definition: str | None, minutes: int = 0) -> Claim:
    payload: Payload = {"kind": "concept", "ref": concept(name)}
    return stated(payload if definition is None else {**payload, "definition": definition}, minutes)


def customers() -> list[Claim]:
    """Customer, client, lost-customer and vip-customer, declared in that order."""
    return [
        declared("customer", "A party that buys from the company.", 0),
        declared("client", "A party that buys from the company.", 1),
        declared("lost-customer", "A customer who stopped buying.", 2),
        declared("vip-customer", "A customer who buys the most.", 3),
    ]


def judgment(subject: str, answer: str, other: str, reason: str = "The definitions say so.") -> Payload:
    return {"subject": f"concept:{subject}", "other": f"concept:{other}", "answer": answer, "reason": reason}


def submitted(call_tool: ToolCaller, judgments: Sequence[Payload]) -> str:
    return call_tool(
        "atlas_submit_matches",
        {
            "project": build_test_project().id,
            "judgments": list(judgments),
            "agent": "atlas-matcher",
            "model": "haiku",
        },
    )


def rejected(call_tool: ToolCaller, claim_id: str) -> str:
    return call_tool(
        "atlas_record_verdicts",
        {
            "project": build_test_project().id,
            "judgments": [{"outcome": "rejected", "claim": claim_id, "reason": "wrong_detail"}],
            "person": "jane-doe",
        },
    )


def rows(call_tool: ToolCaller, sql: str) -> list[str]:
    """The rows of a query, without its header line."""
    return call_tool("atlas_query", {"sql": sql}).splitlines()[1:]


def relation_rows(call_tool: ToolCaller) -> list[str]:
    return rows(call_tool, "select claim, subject, relation, other from concept_relation order by claim")


def judged_store(directory: Path, judgments: Sequence[Payload]) -> ToolCaller:
    """The tools of a fresh store of the customers, after the judgments."""
    directory.mkdir()
    (directory / "settings.yaml").write_text("vexicon: false\n")
    fill(directory, customers())
    call_tool = tool_caller(directory)
    submitted(call_tool, judgments)
    return call_tool


def relations_after(directory: Path, judgments: Sequence[Payload]) -> list[str]:
    """The concept relation rows of a fresh store of the customers after the judgments, without their claim ids."""
    return rows(judged_store(directory, judgments), "select subject, relation, other from concept_relation")


def test_a_same_judgment_merges_the_two_concepts_on_their_declarations(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the customers in the store.
    Act: the matcher judges client the same as customer, and look up each concept.
    Assert: the result counts one same and names the merge; each lookup shows one concept with the merge line, and
    the claim shows that it is inferred by concept_match and rests on the two declarations.
    """
    claims = customers()
    fill(data_dir, claims)

    result = submitted(call_tool, [judgment("client", "same", "customer")])
    kept = call_tool("atlas_concept", {"key": "concept:customer"})
    merged = call_tool("atlas_concept", {"key": "concept:client"})

    assert result.splitlines() == [
        "Recorded 1 judgments: 1 same",
        "merged: concept:client and concept:customer are one concept",
    ]
    assert merged.splitlines()[0].startswith("concept:client is merged into concept:customer")
    assert "concept:client" in kept.splitlines()[0]
    assert "inferred by concept_match" in merged
    assert claims[0].id in merged
    assert claims[1].id in merged


def test_narrower_and_broader_give_one_statement_for_swapped_ends(tmp_path: Path) -> None:
    """
    Arrange: two stores of the customers.
    Act: judge vip-customer narrower than customer in one, and customer broader than vip-customer in the other.
    Assert: both stores hold the one relation vip-customer narrower_than customer.
    """
    narrower = relations_after(tmp_path / "narrower", [judgment("vip-customer", "narrower", "customer")])
    broader = relations_after(tmp_path / "broader", [judgment("customer", "broader", "vip-customer")])

    assert narrower == broader == ["concept:vip-customer | narrower_than | concept:customer"]


@pytest.mark.parametrize(
    ("answer", "relation"),
    [
        pytest.param("related", "concept:customer | related_to | concept:lost-customer", id="related"),
        pytest.param("attribute", "concept:lost-customer | attribute_of | concept:customer", id="attribute"),
        pytest.param("distinct", "concept:customer | distinct_from | concept:lost-customer", id="distinct"),
    ],
)
def test_each_answer_gives_its_relation(tmp_path: Path, answer: str, relation: str) -> None:
    """
    Arrange: a store of the customers.
    Act: judge lost-customer against customer with the answer.
    Assert: the store holds the relation of the answer.
    """
    assert relations_after(tmp_path / answer, [judgment("lost-customer", answer, "customer")]) == [relation]


@pytest.mark.parametrize("answer", ["related", "distinct"])
def test_a_relation_without_a_direction_gives_one_claim_for_both_orders(tmp_path: Path, answer: str) -> None:
    """
    Arrange: two stores of the customers.
    Act: judge lost-customer against customer in one, and customer against lost-customer in the other.
    Assert: both stores hold the same claim.
    """
    forward = relation_rows(judged_store(tmp_path / "forward", [judgment("lost-customer", answer, "customer")]))
    backward = relation_rows(judged_store(tmp_path / "backward", [judgment("customer", answer, "lost-customer")]))

    assert forward == backward
    assert len(forward) == 1


def test_a_distinct_pair_is_no_longer_a_candidate(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: customer and lost-customer, which look alike by name.
    Act: compare the declared concepts, judge the pair distinct, and compare them again.
    Assert: the pair is listed before the judgment and not after it.
    """
    fill(data_dir, customers()[::2])

    before = call_tool("atlas_concept_matches", {})
    submitted(call_tool, [judgment("lost-customer", "distinct", "customer")])
    after = call_tool("atlas_concept_matches", {})

    assert "  concept:lost-customer | A customer who stopped buying. | name" in before.splitlines()
    assert after.splitlines()[0] == "No two declared concepts look alike."


def test_a_rejected_distinct_judgment_makes_the_pair_a_candidate_again(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: customer and lost-customer, judged distinct.
    Act: a person rejects the judgment, and compare the declared concepts.
    Assert: the pair is listed again.
    """
    fill(data_dir, customers()[::2])
    submitted(call_tool, [judgment("lost-customer", "distinct", "customer")])
    (row,) = relation_rows(call_tool)

    rejected(call_tool, row.split(" | ")[0])
    after = call_tool("atlas_concept_matches", {})

    assert "  concept:lost-customer | A customer who stopped buying. | name" in after.splitlines()


def from_note(name: str, definition: str, revision: str) -> Claim:
    passage = Passage(
        kind="passage", document=NOTE, revision=revision, first_line=1, last_line=1, quote=definition.rstrip(".")
    )
    payload: Payload = {"kind": "concept", "ref": concept(name), "definition": definition}
    return Claim.record(parse(payload), passage, Agent(kind="agent", name="atlas-extractor", model="haiku"), at(5))


def test_a_judgment_leaves_force_with_a_declaration_whose_definition_changed(
    tmp_path: Path, data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a tracked note that defines customer, customer declared from it, and lost-customer, judged distinct.
    Act: change the definition in the note, read it again, and declare customer from the new revision.
    Assert: the judgment is stale, and the pair is a candidate again.
    """
    base, note, revision = tracked_notes(tmp_path, call_tool)
    fill(data_dir, [from_note("customer", "A customer is a person who buys.", revision), customers()[2]])
    submitted(call_tool, [judgment("lost-customer", "distinct", "customer")])
    (row,) = relation_rows(call_tool)
    note.write_text("A customer is a party with a contract.\n", encoding="utf-8")

    call_tool("atlas_read_tracked", base)
    new_revision = call_tool(
        "atlas_query",
        {
            "sql": "select revision from document where document = :document order by rowid desc",
            "parameters": {"document": NOTE},
        },
    ).splitlines()[1]
    fill(data_dir, [from_note("customer", "A customer is a party with a contract.", new_revision)])
    state = call_tool(
        "atlas_query",
        {"sql": "select state from claim where id = :id", "parameters": {"id": row.split(" | ")[0]}},
    )
    after = call_tool("atlas_concept_matches", {})

    assert state.splitlines()[-1] == "stale"
    assert "  concept:lost-customer | A customer who stopped buying. | name" in after.splitlines()


def same_as_relation(subject: str, other: str) -> Claim:
    return stated(
        {"kind": "concept_relation", "subject": concept(subject), "relation": "same_as", "other": concept(other)}
    )


def related_relation(subject: str, other: str) -> Claim:
    return stated(
        {"kind": "concept_relation", "subject": concept(subject), "relation": "related_to", "other": concept(other)}
    )


@pytest.mark.parametrize(
    ("held", "judgments", "problem"),
    [
        pytest.param(
            [],
            [judgment("customer", "related", "prospect")],
            "- judgments.0: concept:prospect is not a declared concept",
            id="undeclared",
        ),
        pytest.param(
            [same_as_relation("client", "customer")],
            [judgment("customer", "distinct", "client")],
            "- judgments.0: concept:customer and concept:client are one concept already",
            id="merged",
        ),
        pytest.param(
            [related_relation("lost-customer", "customer")],
            [judgment("customer", "distinct", "lost-customer")],
            "- judgments.0: a relation links concept:customer and concept:lost-customer already: "
            f"{related_relation('lost-customer', 'customer').id}",
            id="related",
        ),
        pytest.param(
            [],
            [judgment("customer", "distinct", "lost-customer"), judgment("lost-customer", "related", "customer")],
            "- judgments.1: the pair concept:lost-customer and concept:customer repeats",
            id="repeated",
        ),
        pytest.param(
            [declared("prospect", None, 4)],
            [judgment("customer", "related", "prospect")],
            "- judgments.0: concept:prospect has no definition, so the pair cannot be judged: leave the pair out",
            id="no definition",
        ),
    ],
)
def test_each_check_refuses_the_whole_input(
    data_dir: Path, call_tool: ToolCaller, held: list[Claim], judgments: list[Payload], problem: str
) -> None:
    """
    Arrange: the customers, with the relation of the case.
    Act: submit the judgments of the case, then a good judgment of client and vip-customer.
    Assert: the answer is a refusal with the problem line of the check, and no judgment is recorded.
    """
    fill(data_dir, [*customers(), *held])
    before = relation_rows(call_tool)

    answer = refusal(
        call_tool,
        "atlas_submit_matches",
        {
            "project": build_test_project().id,
            "judgments": [*judgments, judgment("client", "related", "vip-customer")],
            "agent": "atlas-matcher",
            "model": "haiku",
        },
    )

    assert answer.splitlines()[0] == "Refused:"
    assert problem in answer.splitlines()
    assert relation_rows(call_tool) == before


def test_a_rejected_same_judgment_keeps_the_pair_apart(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: order-value and order-total, which share a declared name, judged the same.
    Act: a person rejects the judgment, look up order-total, and run atlas_infer.
    Assert: order-total is no longer merged, and atlas_infer states no merge of the pair by its exact rule.
    """
    fill(data_dir, concepts_with_a_shared_name())
    submitted(call_tool, [judgment("order-total", "same", "order-value")])
    (row,) = relation_rows(call_tool)

    rejected(call_tool, row.split(" | ")[0])
    about = call_tool("atlas_concept", {"key": "concept:order-total"})
    inferred = call_tool("atlas_infer", {"project": build_test_project().id})

    assert "merged" not in about.splitlines()[0]
    assert "Stated 0 new merges by exact rules." in inferred


def term_relation_kinds(archive: Path) -> list[str]:
    """The kind of each relationship of the type dataatlas_term_relation in the archive."""

    def walk(value: JsonValue) -> Iterator[str]:
        match value:
            case {"typeName": "dataatlas_term_relation", "attributes": {"kind": str() as kind}}:
                yield kind
            case dict():
                for item in value.values():
                    yield from walk(item)
            case list():
                for item in value:
                    yield from walk(item)
            case str() | int() | float() | bool() | None:
                return

    with zipfile.ZipFile(archive) as opened:
        return [
            kind
            for name in opened.namelist()
            for kind in walk(TypeAdapter[JsonValue](JsonValue).validate_json(opened.read(name)))
        ]


def test_the_export_holds_a_distinct_relation_with_its_kind(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop, whose customer and buyer the matcher judged distinct.
    Act: export the atlas.
    Assert: validation passes, and the archive holds a term relation of the kind distinct_from.
    """
    fill(data_dir, shop())
    submitted(call_tool, [judgment("customer", "distinct", "buyer")])
    archive = tmp_path / "atlas.zip"

    result = call_tool("atlas_export", {"path": str(archive)})

    assert result.splitlines()[-1] == "validation: passed"
    assert "distinct_from" in term_relation_kinds(archive)


def test_the_basis_is_the_oldest_declaration_that_gives_a_definition(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: customer declared three times: first without a definition, then with one, then with another; and
    lost-customer.
    Act: judge the pair related.
    Assert: the claim rests on the second declaration of customer and on the declaration of lost-customer.
    """
    claims = [
        declared("customer", None, 0),
        declared("customer", "A party that buys from the company.", 1),
        declared("customer", "A person who buys.", 2),
        declared("lost-customer", "A customer who stopped buying.", 3),
    ]
    fill(data_dir, claims)
    submitted(call_tool, [judgment("lost-customer", "related", "customer")])
    (row,) = relation_rows(call_tool)

    basis = call_tool(
        "atlas_query",
        {
            "sql": "select basis from rests_on where claim = :claim order by basis",
            "parameters": {"claim": row.split(" | ")[0]},
        },
    )

    assert basis.splitlines()[1:] == sorted([claims[1].id, claims[3].id])


def overruled(claim_id: str) -> str:
    return f"- judgments.0: a person rejected {claim_id}, which states this: give another answer or leave the pair out"


def test_a_judgment_that_a_person_rejected_is_not_stated_again(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the customers, with vip-customer judged narrower than customer, and a person who rejects the judgment.
    Act: submit the same judgment with another reason, then the answer related for the pair.
    Assert: the same judgment is refused with the claim that the person rejected, and records no claim; the answer
    related is accepted.
    """
    fill(data_dir, customers())
    submitted(call_tool, [judgment("vip-customer", "narrower", "customer")])
    (row,) = relation_rows(call_tool)
    rejected(call_tool, row.split(" | ")[0])

    answer = refusal(
        call_tool,
        "atlas_submit_matches",
        {
            "project": build_test_project().id,
            "judgments": [judgment("vip-customer", "narrower", "customer", "A top customer is a customer.")],
            "agent": "atlas-matcher",
            "model": "haiku",
        },
    )
    recorded = len(records_by(data_dir, orm.Claim, "atlas-matcher"))
    related = submitted(call_tool, [judgment("vip-customer", "related", "customer")])

    assert answer.splitlines() == ["Refused:", overruled(row.split(" | ")[0])]
    assert recorded == 1
    assert related == "Recorded 1 judgments: 1 related"


@pytest.mark.parametrize(
    ("subject", "other"),
    [pytest.param("client", "customer", id="as judged"), pytest.param("customer", "client", id="swapped")],
)
def test_a_same_judgment_that_a_person_rejected_holds_in_either_order(
    data_dir: Path, call_tool: ToolCaller, subject: str, other: str
) -> None:
    """
    Arrange: the customers, with client judged the same as customer, and a person who rejects the judgment.
    Act: submit same for the pair in the order of the case, then distinct.
    Assert: same is refused with the rejected claim; distinct is accepted.
    """
    fill(data_dir, customers())
    submitted(call_tool, [judgment("client", "same", "customer")])
    (row,) = relation_rows(call_tool)
    rejected(call_tool, row.split(" | ")[0])

    answer = refusal(
        call_tool,
        "atlas_submit_matches",
        {
            "project": build_test_project().id,
            "judgments": [judgment(subject, "same", other, "Both buy from the company.")],
            "agent": "atlas-matcher",
            "model": "haiku",
        },
    )
    distinct = submitted(call_tool, [judgment(subject, "distinct", other)])

    assert answer.splitlines() == ["Refused:", overruled(row.split(" | ")[0])]
    assert distinct == "Recorded 1 judgments: 1 distinct"


def test_a_rejection_by_an_agent_does_not_stop_a_judgment(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the customers, with vip-customer judged narrower than customer, and a verifier that rejects the
    judgment.
    Act: submit the same judgment with another reason.
    Assert: it is accepted.
    """
    fill(data_dir, customers())
    submitted(call_tool, [judgment("vip-customer", "narrower", "customer")])
    (row,) = relation_rows(call_tool)
    verdict = Rejected(
        outcome="rejected",
        claim=ClaimId(row.split(" | ")[0]),
        producer=Agent(kind="agent", name="atlas-verifier", model="opus"),
        recorded=at(60),
        reason=Reason.wrong_detail,
    )
    fill(data_dir, verdicts=[verdict])

    answer = submitted(call_tool, [judgment("vip-customer", "narrower", "customer", "A top customer is a customer.")])

    assert answer == "Recorded 1 judgments: 1 narrower"


def refused_matches(call_tool: ToolCaller, judgments: Sequence[Payload]) -> list[str]:
    return refusal(
        call_tool,
        "atlas_submit_matches",
        {"project": build_test_project().id, "judgments": list(judgments), "agent": "atlas-matcher", "model": "haiku"},
    ).splitlines()


def test_a_relation_without_a_direction_that_a_person_rejected_holds_in_the_other_order(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the customers, with lost-customer related_to customer, and a person who rejects it.
    Act: submit lost-customer related customer.
    Assert: it is refused with the rejected claim, and no claim of the matcher is recorded.
    """
    held = related_relation("lost-customer", "customer")
    fill(data_dir, [*customers(), held])
    rejected(call_tool, held.id)

    answer = refused_matches(call_tool, [judgment("lost-customer", "related", "customer")])

    assert answer == ["Refused:", overruled(held.id)]
    assert records_by(data_dir, orm.Claim, "atlas-matcher") == []


def test_a_rejection_by_a_person_stands_after_a_later_verdict_of_an_agent(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the customers, with customer related_to lost-customer, rejected by a person and later by a verifier.
    Act: submit lost-customer related customer.
    Assert: it is refused with the claim that the person rejected, and no claim of the matcher is recorded.
    """
    held = related_relation("customer", "lost-customer")
    verdicts = [
        Rejected(
            outcome="rejected",
            claim=ClaimId(held.id),
            producer=Person(kind="person", name="reviewer"),
            recorded=at(30),
            reason=Reason.wrong_detail,
        ),
        Rejected(
            outcome="rejected",
            claim=ClaimId(held.id),
            producer=Agent(kind="agent", name="atlas-verifier", model="opus"),
            recorded=at(60),
            reason=Reason.wrong_detail,
        ),
    ]
    fill(data_dir, [*customers(), held], verdicts=verdicts)

    answer = refused_matches(call_tool, [judgment("lost-customer", "related", "customer")])

    assert answer == ["Refused:", overruled(held.id)]
    assert records_by(data_dir, orm.Claim, "atlas-matcher") == []


def test_a_rejection_by_a_person_holds_for_a_key_merged_into_its_end(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the customers, with client merged into customer, and customer related_to lost-customer rejected by a
    person.
    Act: submit client related lost-customer.
    Assert: it is refused with the rejected claim, and no claim of the matcher is recorded.
    """
    held = related_relation("customer", "lost-customer")
    fill(data_dir, [*customers(), same_as_relation("client", "customer"), held])
    rejected(call_tool, held.id)

    answer = refused_matches(call_tool, [judgment("client", "related", "lost-customer")])

    assert answer == ["Refused:", overruled(held.id)]
    assert records_by(data_dir, orm.Claim, "atlas-matcher") == []


def test_a_relation_in_force_holds_for_a_key_merged_into_its_end(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the customers, with client merged into customer, and customer related_to lost-customer in force.
    Act: submit client related lost-customer.
    Assert: it is refused with the relation in force, and no claim of the matcher is recorded.
    """
    held = related_relation("customer", "lost-customer")
    fill(data_dir, [*customers(), same_as_relation("client", "customer"), held])

    answer = refused_matches(call_tool, [judgment("client", "related", "lost-customer")])

    assert answer == [
        "Refused:",
        f"- judgments.0: a relation links concept:client and concept:lost-customer already: {held.id}",
    ]
    assert records_by(data_dir, orm.Claim, "atlas-matcher") == []


def test_a_same_judgment_joins_its_groups_for_the_later_judgments_of_the_input(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the customers, with customer judged distinct from lost-customer.
    Act: submit client same customer and client same lost-customer in one input.
    Assert: the whole input is refused, the problem names the second judgment and the distinct relation, and no
    further claim of the matcher is recorded.
    """
    fill(data_dir, customers())
    submitted(call_tool, [judgment("customer", "distinct", "lost-customer")])
    (row,) = relation_rows(call_tool)

    answer = refused_matches(
        call_tool, [judgment("client", "same", "customer"), judgment("client", "same", "lost-customer")]
    )

    assert answer == [
        "Refused:",
        f"- judgments.1: a relation links concept:client and concept:lost-customer already: {row.split(' | ')[0]}",
    ]
    assert len(records_by(data_dir, orm.Claim, "atlas-matcher")) == 1
