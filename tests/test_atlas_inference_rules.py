from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import Claim, Inference, InferenceMethod
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import Relationship
from tests.atlas_db import Atlases, build_test_project, fill
from tests.atlas_payloads import Payload, dataset, field, system
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import refusal, task_id_of
from tests.test_atlas_inference import (
    catalog_claim,
    claim_infer_task,
    derivation_payload,
    inferred,
    join_payload,
    person_verdict,
    read_claim,
    rendered_shop,
    reported_claim,
    states_of,
    submit_inferences,
)


@dataclass(frozen=True)
class Crm:
    """The claims of the crm system, with the declaration of each last_edited_by field by its dataset."""

    claims: list[Claim]
    editors: dict[str, Claim]


def crm(*others: str, data_types: Sequence[str] = ()) -> Crm:
    """
    The crm system: a people dataset with its key person_id and a last_edited_by field, a staff dataset with its key
    staff_id, and each of `others` as a dataset with a last_edited_by field. `data_types`: the data type of the
    last_edited_by field of people, then of each of `others`; int for each one that it does not give.
    """
    names = ["people", *others]
    types = [*data_types, *["int"] * (len(names) - len(data_types))]
    claims = [
        reported_claim({"kind": "system", "ref": system("crm")}),
        catalog_claim({"kind": "field", "ref": field("crm", "people", "person_id"), "data_type": "int"}, 1),
        catalog_claim({"kind": "primary_key", "fields": [field("crm", "people", "person_id")]}, 2),
        catalog_claim({"kind": "dataset", "ref": dataset("crm", "staff")}, 3),
        catalog_claim({"kind": "field", "ref": field("crm", "staff", "staff_id"), "data_type": "int"}, 4),
        catalog_claim({"kind": "primary_key", "fields": [field("crm", "staff", "staff_id")]}, 5),
    ]
    editors: dict[str, Claim] = {}
    for line, (name, data_type) in enumerate(zip(names, types, strict=True), start=3):
        editors[name] = catalog_claim(
            {"kind": "field", "ref": field("crm", name, "last_edited_by"), "data_type": data_type}, line * 2 + 1
        )
        claims.extend([catalog_claim({"kind": "dataset", "ref": dataset("crm", name)}, line * 2), editors[name]])
    return Crm(claims, editors)


def editor_join(world: Crm, name: str, target: Payload | None = None, method: str = "names_and_use") -> Claim:
    """
    A join of the reasoner from the last_edited_by field of the crm dataset to the key of people, or to `target`,
    resting on the declaration of the field.
    """
    right = field("crm", "people", "person_id") if target is None else target
    return inferred(join_payload(field("crm", name, "last_edited_by"), right), [world.editors[name]], method=method)


@dataclass(frozen=True)
class HeldJoin:
    """A join of the method same_name in the store."""

    claim: Claim
    pair: str
    state: str | None
    rests_on: frozenset[str]


def same_name_joins_held(atlas_databases: Atlases, data_dir: Path) -> list[HeldJoin]:
    """Each join of the method same_name that atlas_infer stated, in claim id order."""
    with atlas_databases.open(data_dir).reader.connect() as connection:
        rows = connection.execute(
            select(orm.Claim.record, orm.Claim.state)
            .where(orm.Claim.producer_name == "same-name")
            .order_by(orm.Claim.id)
        ).all()
    held: list[HeldJoin] = []
    for record, state in rows:
        claim = Claim.model_validate_json(record)
        match claim.statement, claim.evidence:
            case Relationship(left=(left,), right=(right,)), Inference(
                method=InferenceMethod.same_name, rests_on=rests_on
            ):
                held.append(HeldJoin(claim, f"{key_of(left)} -> {key_of(right)}", state, frozenset(rests_on)))
            case _:
                raise ValueError(f"{claim.id} is not a join of the method same_name")
    return held


def infer(call_tool: ToolCaller) -> str:
    return call_tool("atlas_infer", {"project": build_test_project().id})


NOTES = "field:crm/notes/last_edited_by -> field:crm/people/person_id"
PEOPLE = "field:crm/people/last_edited_by -> field:crm/people/person_id"


def test_fields_of_one_name_in_two_datasets_give_their_join_to_each_other_field_of_that_name(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the crm with orders, invoices and notes, and joins of the reasoner from the last_edited_by fields of
    orders and invoices to the key of people.
    Act: run atlas_infer; ask about notes.
    Assert: the last_edited_by fields of notes and of people join the key of people, the second inside one dataset,
    by the method same_name; each rests on the declaration of its field and on both joins; the lookup shows it.
    """
    world = crm("orders", "invoices", "notes")
    supports = [editor_join(world, "orders"), editor_join(world, "invoices")]
    fill(data_dir, claims=[*world.claims, *supports])

    answer = infer(call_tool)
    about = call_tool("atlas_about", {"key": "dataset:crm/notes"})

    held = same_name_joins_held(atlas_databases, data_dir)
    assert answer.startswith("Stated 2 new inferred joins. 0 earlier ones still follow and 0 no longer follow.")
    assert sorted((join.pair, join.state) for join in held) == [(NOTES, "unverified"), (PEOPLE, "unverified")]
    support_ids = {claim.id for claim in supports}
    assert {join.pair: join.rests_on for join in held} == {
        NOTES: frozenset({world.editors["notes"].id, *support_ids}),
        PEOPLE: frozenset({world.editors["people"].id, *support_ids}),
    }
    assert "inferred by same_name" in about


@pytest.mark.parametrize(
    ("case", "data_types"),
    [
        ("one support", ()),
        ("two targets", ()),
        ("another data type", ("int", "int", "int", "varchar(20)")),
        ("a data type of another family than the key", ("varchar(20)", "varchar(20)", "varchar(20)", "varchar(20)")),
        ("a support inside one dataset", ()),
    ],
)
def test_a_field_takes_no_join_of_its_name_without_two_datasets_one_target_and_agreeing_data_types(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases, case: str, data_types: tuple[str, ...]
) -> None:
    """
    Arrange: the crm with orders, invoices and notes, and joins from last_edited_by fields: of orders alone; of
    orders to people and of invoices to staff; of orders and invoices where notes has another data type; where
    each last_edited_by is text and the key of people is a number; of orders and a join of people inside people.
    Act: run atlas_infer.
    Assert: the last_edited_by field of notes takes no join.
    """
    world = crm("orders", "invoices", "notes", data_types=data_types)
    match case:
        case "one support":
            supports = [editor_join(world, "orders")]
        case "two targets":
            supports = [editor_join(world, "orders"), editor_join(world, "invoices", field("crm", "staff", "staff_id"))]
        case "another data type" | "a data type of another family than the key":
            supports = [editor_join(world, "orders"), editor_join(world, "invoices")]
        case "a support inside one dataset":
            supports = [editor_join(world, "orders"), editor_join(world, "people")]
        case _:
            raise ValueError(f"no case {case}")
    fill(data_dir, claims=[*world.claims, *supports])

    infer(call_tool)

    assert NOTES not in [join.pair for join in same_name_joins_held(atlas_databases, data_dir)]


def test_a_join_that_a_source_states_on_the_pair_or_a_rejection_by_a_person_blocks_the_pair(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the crm with orders, invoices, tasks and notes, joins of the reasoner from orders and invoices, and a
    one-to-one join that a source states between the key of people and the last_edited_by field of people.
    Act: run atlas_infer; a person rejects the join of notes; then a person rejects the join of orders, a join of
    tasks arrives, and atlas_infer runs again.
    Assert: people takes no join of its name; the second run states no other join for notes, from the supports
    that remain, while the rejected join stays rejected.
    """
    world = crm("orders", "invoices", "tasks", "notes")
    supports = [editor_join(world, "orders"), editor_join(world, "invoices")]
    stated = reported_claim(
        {
            "kind": "relationship",
            "left": [field("crm", "people", "person_id")],
            "right": [field("crm", "people", "last_edited_by")],
            "cardinality": "one_to_one",
        }
    )
    fill(data_dir, claims=[*world.claims, *supports, stated])
    infer(call_tool)
    (first,) = [join for join in same_name_joins_held(atlas_databases, data_dir) if join.pair == NOTES]
    fill(data_dir, verdicts=[person_verdict(first.claim, "rejected", 1)])
    fill(data_dir, claims=[editor_join(world, "tasks")], verdicts=[person_verdict(supports[0], "rejected", 2)])

    infer(call_tool)

    held = same_name_joins_held(atlas_databases, data_dir)
    assert PEOPLE not in [join.pair for join in held]
    assert [join.state for join in held if join.pair == NOTES] == ["rejected"]


def test_a_second_run_states_the_same_joins_and_adds_nothing(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the crm with orders, invoices and notes, and joins of the reasoner from orders and invoices.
    Act: run atlas_infer twice.
    Assert: the second run restates both joins of the name and adds none; the store holds the same joins.
    """
    world = crm("orders", "invoices", "notes")
    fill(data_dir, claims=[*world.claims, editor_join(world, "orders"), editor_join(world, "invoices")])

    infer(call_tool)
    first = same_name_joins_held(atlas_databases, data_dir)
    second_answer = infer(call_tool)

    assert second_answer.startswith("Stated 0 new inferred joins. 2 earlier ones still follow and 0 no longer follow.")
    assert same_name_joins_held(atlas_databases, data_dir) == first


def test_a_support_that_leaves_force_takes_the_join_with_it_and_the_next_run_states_it_from_the_others(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the crm with orders, invoices, tasks and notes, and joins of the reasoner from orders, invoices and
    tasks; atlas_infer has run.
    Act: a person rejects one of the two supports of the join of notes; atlas_infer runs.
    Assert: the join of notes goes stale with its support; the run states the join again, resting on the two
    supports that remain in force.
    """
    world = crm("orders", "invoices", "tasks", "notes")
    supports = [editor_join(world, name) for name in ("orders", "invoices", "tasks")]
    fill(data_dir, claims=[*world.claims, *supports])
    infer(call_tool)
    (first,) = [join for join in same_name_joins_held(atlas_databases, data_dir) if join.pair == NOTES]
    (gone, *_) = sorted(claim.id for claim in supports if claim.id in first.rests_on)
    fill(data_dir, verdicts=[person_verdict(next(claim for claim in supports if claim.id == gone), "rejected", 1)])

    answer = infer(call_tool)

    notes = [join for join in same_name_joins_held(atlas_databases, data_dir) if join.pair == NOTES]
    remaining = {claim.id for claim in supports if claim.id != gone}
    assert answer.startswith("Stated 2 new inferred joins. 0 earlier ones still follow and 0 no longer follow.")
    assert sorted((join.state, join.rests_on) for join in notes) == sorted(
        [
            ("stale", first.rests_on),
            ("unverified", frozenset({world.editors["notes"].id, *remaining})),
        ]
    )


def test_a_join_of_the_same_name_method_supports_no_other(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the crm with orders, invoices and notes, a join of the reasoner from orders, and a join of the method
    same_name from invoices.
    Act: run atlas_infer.
    Assert: notes and people take no join of their name, as one support alone is left.
    """
    world = crm("orders", "invoices", "notes")
    fill(
        data_dir,
        claims=[*world.claims, editor_join(world, "orders"), editor_join(world, "invoices", method="same_name")],
    )

    answer = infer(call_tool)

    assert answer.startswith("Stated 0 new inferred joins.")
    assert same_name_joins_held(atlas_databases, data_dir) == []


def gap_payload(subject: Payload, cause: str = "no_known_source") -> Payload:
    return {"kind": "gap", "subject": subject, "missing": "derivation", "cause": cause}


def test_an_inferred_gap_leaves_force_when_its_subject_is_no_longer_a_stop_and_a_source_gap_stays(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: a staging table with the fields a and b, a source table with the same fields, inferred gaps of the
    staging table and of each of its fields, and a gap of the staging table that a source states.
    Act: run atlas_infer; a derivation of a arrives; run it; a derivation of b arrives; run it; run it again.
    Assert: the first run withdraws nothing; the second withdraws the gap of a, as the stop lists b alone; the
    third withdraws the gaps of the table and of b, as the table is fed; the fourth withdraws nothing; the source
    gap stays in force.
    """
    stage = dataset("dw", "stage")
    declared = [
        reported_claim({"kind": "system", "ref": system("dw")}),
        catalog_claim({"kind": "dataset", "ref": stage}, 1),
        catalog_claim({"kind": "dataset", "ref": dataset("dw", "source")}, 2),
        *(
            catalog_claim({"kind": "field", "ref": field("dw", name, column), "data_type": "int"}, line)
            for line, (name, column) in enumerate(
                [("stage", "a"), ("stage", "b"), ("source", "a"), ("source", "b")], start=3
            )
        ),
    ]
    gaps = [
        inferred(gap_payload(stage), [declared[1]], method="source_trace"),
        inferred(gap_payload(field("dw", "stage", "a")), [declared[3]], method="source_trace"),
        inferred(gap_payload(field("dw", "stage", "b")), [declared[4]], method="source_trace"),
    ]
    stated = reported_claim(gap_payload(stage, "source_unavailable"))
    fill(data_dir, claims=[*declared, *gaps, stated])

    answers = [infer(call_tool)]
    for line, column in enumerate(["a", "b"], start=1):
        derived = derivation_payload(field("dw", "stage", column), field("dw", "source", column))
        fill(data_dir, claims=[read_claim(derived, "etl/stage.sql", line)])
        answers.append(infer(call_tool))
    answers.append(infer(call_tool))
    with atlas_databases.open(data_dir).reader.connect() as connection:
        states = states_of(connection, *gaps, stated)

    assert [answer.split(". ")[2] for answer in answers] == [
        f"{count} inferred gaps no longer follow" for count in (0, 1, 2, 0)
    ]
    assert states == ["stale", "stale", "stale", "unverified"]


def test_a_gap_with_the_subject_and_the_cause_of_an_inferred_gap_in_force_adds_no_claim(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the shop, rendered, with an inferred gap of orders that rests on the declaration of orders.
    Act: the infer task of orders states a gap with the same subject and cause, resting on a field declaration.
    Assert: the answer counts it as held already; the store holds one gap, in force.
    """
    shop = rendered_shop(data_dir, call_tool)
    held = inferred(gap_payload(dataset("shop", "orders")), [shop[1]], method="source_trace")
    fill(data_dir, claims=[held])
    claimed = [claim_infer_task(call_tool, "system:shop", model) for model in ("mid", "top")]
    (orders,) = [text for text in claimed if text.splitlines()[0].endswith(": dataset:shop/orders")]
    finding: dict[str, object] = {
        "statement": gap_payload(dataset("shop", "orders")),
        "rests_on": [shop[3].id],
        "method": "source_trace",
        "reason": "no claim says where the orders come from",
    }

    answer = submit_inferences(call_tool, orders, [finding])

    with atlas_databases.open(data_dir).reader.connect() as connection:
        gaps = connection.execute(select(orm.Claim.id, orm.Claim.state).where(orm.Claim.kind == "gap")).all()
    assert answer.startswith("Accepted 0 new claims and 1 finding that the atlas held already.")
    assert [tuple(row) for row in gaps] == [(held.id, "unverified")]


def cycle_claims() -> list[Claim]:
    """Datasets a and b that feed each other, and c, d and e, each fed by the next, e by c."""
    names = ["a", "b", "c", "d", "e"]
    feeds = [("a", "b"), ("b", "a"), ("c", "d"), ("d", "e"), ("e", "c")]
    return [
        reported_claim({"kind": "system", "ref": system("dw")}),
        *(catalog_claim({"kind": "dataset", "ref": dataset("dw", name)}, line) for line, name in enumerate(names, 1)),
        *(
            read_claim(derivation_payload(dataset("dw", target), dataset("dw", source)), f"etl/{target}.sql", 1)
            for target, source in feeds
        ),
    ]


@pytest.mark.parametrize(
    ("start", "cycle"),
    [("dataset:dw/a", "dataset:dw/a, dataset:dw/b"), ("dataset:dw/c", "dataset:dw/c, dataset:dw/d, dataset:dw/e")],
)
@pytest.mark.parametrize("tool", ["atlas_upstream", "atlas_downstream"])
def test_a_trace_ends_on_a_cycle_of_derivations_and_names_it_once(
    data_dir: Path, call_tool: ToolCaller, tool: str, start: str, cycle: str
) -> None:
    """
    Arrange: a cycle of two derivations and a cycle of three.
    Act: trace a dataset of each cycle each way.
    Assert: the trace ends with one step for each derivation of the cycle and names the cycle once.
    """
    fill(data_dir, claims=cycle_claims())

    text = call_tool(tool, {"key": start})

    lines = text.splitlines()
    assert len([line for line in lines if line.startswith("step ")]) == cycle.count(",") + 1
    assert [line for line in lines if "cycle" in line] == [f"derivations form a cycle through: {cycle}"]


def test_the_export_ends_on_cycles_of_derivations_and_its_gap_report_names_each_once(
    data_dir: Path, call_tool: ToolCaller, tmp_path: Path
) -> None:
    """
    Arrange: a cycle of two derivations and a cycle of three.
    Act: export the atlas; list its gaps.
    Assert: the export is written; the gap report names each cycle once.
    """
    fill(data_dir, claims=cycle_claims())

    written = call_tool("atlas_export", {"path": str(tmp_path / "atlas.zip")})
    report = call_tool("atlas_export_gaps", {})

    lines = report.splitlines()
    start = lines.index("cycles that the derivations form, each with the keys of its things:")
    assert written.startswith(f"wrote {tmp_path / 'atlas.zip'}")
    assert lines[start + 1 : start + 3] == [
        "  dataset:dw/a, dataset:dw/b",
        "  dataset:dw/c, dataset:dw/d, dataset:dw/e",
    ]
    assert report.count("dataset:dw/c, dataset:dw/d, dataset:dw/e") == 1


def test_a_reasoner_finding_of_the_same_name_method_is_refused(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop, rendered, with the infer task of customers claimed.
    Act: submit a description with the method same_name.
    Assert: the finding is refused, naming the method as one that atlas_infer states.
    """
    shop = rendered_shop(data_dir, call_tool)
    finding: dict[str, object] = {
        "statement": {"kind": "description", "subject": dataset("shop", "customers"), "text": "Customers."},
        "rests_on": [shop[4].id],
        "method": "same_name",
        "reason": "the names show it",
    }

    answer = refusal(
        call_tool,
        "atlas_submit_inferences",
        {
            "project": build_test_project().id,
            "task_id": task_id_of(claim_infer_task(call_tool, "system:shop")),
            "findings": [finding],
        },
    )

    assert "findings.0: the method same_name is for the joins that atlas_infer states: name another" in answer
