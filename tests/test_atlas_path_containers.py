import json
from pathlib import Path

from sqlalchemy import select

from agent_skills_mcp.atlas import orm
from tests.atlas_db import Atlases, locate_project, plan_all
from tests.atlas_payloads import Payload, dataset, field
from tests.conftest import ToolCaller, tool_caller
from tests.test_atlas_build_tools import refusal, task_id_of

ORDERS = "dataset:warehouse/dw/orders"
DW = "namespace:warehouse/dw"
WAREHOUSE = "system:warehouse"
LINE = "insert into dw.orders (amount, tax, total) select 1, 2, 3"


def loads(call_tool: ToolCaller, tmp_path: Path, files: int) -> dict[str, object]:
    """
    A codebase etl with `files` SQL files that each load dw.orders of the system warehouse, which nobody declared,
    each file planned as one extract task of the batch all.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [{"kind": "codebase", "ref": "codebase:etl"}],
            "origin": "user",
            "content": "etl loads the warehouse.",
            "agent": "claude",
            "model": "opus",
        },
    )
    root = tmp_path / "etl"
    root.mkdir()
    for number in range(files):
        (root / f"load_{number}.sql").write_text(f"{LINE}\n", encoding="utf-8")
    call_tool("atlas_add_sources", {**base, "home": "codebase:etl", "root": str(root), "patterns": ["*.sql"]})
    plan_all(call_tool, base)
    return base


def declared_field(name: str) -> Payload:
    return {
        "statement": {"kind": "field", "ref": field("warehouse", "dw", "orders", name)},
        "first_line": 1,
        "last_line": 1,
        "quote": LINE,
    }


def extract(call_tool: ToolCaller, base: dict[str, object], findings: list[Payload], model: str = "h") -> str:
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": model}
    )
    return call_tool("atlas_submit_findings", {**base, "task_id": task_id_of(claimed), "findings": findings})


def container_claims(directory: Path) -> dict[str, list[tuple[str, str | None, tuple[str, ...]]]]:
    """By the key that it declares, each path container claim: its id, its state and its basis, oldest first."""
    with Atlases() as atlases, atlases.open(directory).reader.connect() as connection:
        rows = connection.execute(
            select(orm.Claim.id, orm.Claim.state, orm.Claim.record)
            .where(orm.Claim.producer_name == "containers")
            .order_by(orm.Claim.recorded, orm.Claim.id)
        ).all()
    held: dict[str, list[tuple[str, str | None, tuple[str, ...]]]] = {}
    for claim_id, state, record in rows:
        parsed = json.loads(record)
        ref = parsed["statement"]["ref"]
        key = f"{ref['kind']}:{ref['system']}" + "".join(f"/{name}" for name in ref.get("path", []))
        held.setdefault(key, []).append((claim_id, state, tuple(parsed["evidence"]["rests_on"])))
    return held


def container_basis_rows(directory: Path) -> int:
    """The count of rows of `rests_on` that path container claims hold."""
    with Atlases() as atlases, atlases.open(directory).reader.connect() as connection:
        return len(
            connection.scalars(
                select(orm.RestsOn.basis)
                .join(orm.Claim, orm.Claim.id == orm.RestsOn.claim)
                .where(orm.Claim.producer_name == "containers")
            ).all()
        )


def judge(call_tool: ToolCaller, base: dict[str, object], claim_id: str, outcome: str) -> None:
    """A person upholds or rejects the claim."""
    grounds = {"reason": "not_stated"} if outcome == "rejected" else {"method": "stated"}
    judgment = {"outcome": outcome, "claim": claim_id, **grounds}
    call_tool("atlas_record_verdicts", {**base, "judgments": [judgment], "person": "jane-doe"})


def declared_keys(directory: Path) -> set[str]:
    with Atlases() as atlases, atlases.open(directory).reader.connect() as connection:
        return set(connection.scalars(select(orm.Thing.key)))


def element_ids(directory: Path) -> dict[str, str]:
    """The id of the declaration claim of each field, by its name."""
    with Atlases() as atlases, atlases.open(directory).reader.connect() as connection:
        rows = connection.execute(select(orm.Claim.id, orm.Claim.record).where(orm.Claim.kind == "field")).all()
    return {json.loads(record)["statement"]["ref"]["field"]: claim_id for claim_id, record in rows}


def test_one_submission_states_each_container_once_for_many_elements(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: one extract task of a file that loads a dataset whose system nobody declared.
    Act: submit two field declarations of that dataset.
    Assert: both are accepted; the dataset, its namespace and its system each get one claim in force that rests on
    the field with the smaller key and names it; the answer holds one note that names the three containers; each
    container is declared.
    """
    base = loads(call_tool, tmp_path, 1)

    answer = extract(call_tool, base, [declared_field("tax"), declared_field("amount")])

    witness = element_ids(tmp_path)["amount"]
    about = call_tool("atlas_about", {**base, "key": WAREHOUSE})
    assert answer.splitlines() == [
        "Accepted 2 new claims and 0 findings that the atlas held already. Task done.",
        f"note: no claim declared {ORDERS}, {DW}, {WAREHOUSE}, so the atlas stated each as an inferred claim that "
        "rests on the declaration of this submission with the smallest key that holds it on its path.",
    ]
    assert {
        key: [(state, rests) for _, state, rests in claims] for key, claims in container_claims(tmp_path).items()
    } == {
        ORDERS: [("unverified", (witness,))],
        DW: [("unverified", (witness,))],
        WAREHOUSE: [("unverified", (witness,))],
    }
    assert "the key of field:warehouse/dw/orders/amount puts it on its path" in about
    assert {ORDERS, DW, WAREHOUSE} <= declared_keys(tmp_path)


def test_many_submissions_below_one_container_give_one_claim_and_one_note(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: four extract tasks of files that load a dataset whose system nobody declared.
    Act: each task declares another field of the dataset.
    Assert: each container has one claim with one basis row; only the first answer holds a note; the progress
    counts no stale claim.
    """
    base = loads(call_tool, tmp_path, 4)

    answers = [extract(call_tool, base, [declared_field(name)]) for name in ("amount", "tax", "total", "net")]

    progress = call_tool("atlas_progress", base)
    assert [len(answer.splitlines()) for answer in answers] == [2, 1, 1, 1]
    assert {key: len(claims) for key, claims in container_claims(tmp_path).items()} == {
        ORDERS: 1,
        DW: 1,
        WAREHOUSE: 1,
    }
    assert container_basis_rows(tmp_path) == 3
    assert "stale 0" in progress


def test_a_mention_of_a_stated_container_is_accepted_and_an_access_alone_is_refused(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: two extract tasks of files that load a dataset whose system nobody declared.
    Act: submit an access to the dataset alone, then the same access with a field declaration of the dataset.
    Assert: the access alone is refused as a mention of an undeclared thing; with the field it is accepted.
    """
    base = loads(call_tool, tmp_path, 2)
    access: Payload = {
        "statement": {
            "kind": "access",
            "process": {"kind": "process", "home": "codebase:etl", "path": ["load_0.sql"]},
            "asset": dataset("warehouse", "dw", "orders"),
            "mode": "write",
        },
        "first_line": 1,
        "last_line": 1,
        "quote": LINE,
    }
    process: Payload = {
        "statement": {"kind": "process", "ref": "process:codebase:etl/load_0.sql"},
        "first_line": 1,
        "last_line": 1,
        "quote": LINE,
    }
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "h"}
    )
    task_id = task_id_of(claimed)

    alone = refusal(call_tool, "atlas_submit_findings", {**base, "task_id": task_id, "findings": [process, access]})
    together = call_tool(
        "atlas_submit_findings", {**base, "task_id": task_id, "findings": [access, declared_field("amount")]}
    )

    assert f"findings.1: {ORDERS} is not declared" in alone
    assert together.splitlines()[0] == "Accepted 2 new claims and 0 findings that the atlas held already. Task done."


def test_a_withdrawn_witness_makes_the_claim_stale_and_atlas_infer_states_it_on_another_element(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: two extract tasks; the first declares one field of an undeclared dataset, the second another field.
    Act: a person rejects the first field, the witness; atlas_infer runs twice; the person then upholds the first
    field.
    Assert: the second submission states nothing; the rejection makes each container claim stale; the first
    atlas_infer run states each container on the other field and names them; the second run changes nothing; the
    upheld witness brings the first claims back in force under their ids.
    """
    base = loads(call_tool, tmp_path, 2)
    extract(call_tool, base, [declared_field("amount")])
    second = extract(call_tool, base, [declared_field("tax")])
    ids = element_ids(tmp_path)
    first = container_claims(tmp_path)

    judge(call_tool, base, ids["amount"], "rejected")
    withdrawn = container_claims(tmp_path)
    run = call_tool("atlas_infer", base)
    after_run = container_claims(tmp_path)
    again = call_tool("atlas_infer", base)
    after_again = container_claims(tmp_path)
    judge(call_tool, base, ids["amount"], "upheld")
    back = container_claims(tmp_path)

    assert second.splitlines() == ["Accepted 1 new claim and 0 findings that the atlas held already. Task done."]
    assert {key: [state for _, state, _ in claims] for key, claims in withdrawn.items()} == {
        ORDERS: ["stale"],
        DW: ["stale"],
        WAREHOUSE: ["stale"],
    }
    assert f"Stated 3 containers that no claim declared: {ORDERS}, {DW}, {WAREHOUSE}." in run
    assert {key: [(state, rests) for _, state, rests in claims] for key, claims in after_run.items()} == {
        key: [("stale", (ids["amount"],)), ("unverified", (ids["tax"],))] for key in (ORDERS, DW, WAREHOUSE)
    }
    assert "containers" not in again
    assert after_again == after_run
    assert {key: [(claim_id, state) for claim_id, state, _ in claims[:1]] for key, claims in back.items()} == {
        key: [(claims[0][0], "unverified")] for key, claims in first.items()
    }


def test_the_only_element_withdrawn_makes_its_containers_stale(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: one field of an undeclared dataset, with the containers that the atlas stated for it.
    Act: a person rejects the field.
    Assert: each container claim is stale, and no container is declared.
    """
    base = loads(call_tool, tmp_path, 1)
    extract(call_tool, base, [declared_field("amount")])

    call_tool(
        "atlas_record_verdicts",
        {
            **base,
            "judgments": [{"outcome": "rejected", "claim": element_ids(tmp_path)["amount"], "reason": "not_stated"}],
            "person": "jane-doe",
        },
    )

    assert {key: [state for _, state, _ in claims] for key, claims in container_claims(tmp_path).items()} == {
        ORDERS: ["stale"],
        DW: ["stale"],
        WAREHOUSE: ["stale"],
    }
    assert not {ORDERS, DW, WAREHOUSE} & declared_keys(tmp_path)


def test_a_later_source_declaration_comes_first(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: three extract tasks; the first declares a field of an undeclared dataset.
    Act: the second declares the dataset itself from its source, the third another field of it.
    Assert: each container keeps its one claim in force on the first field; the later submissions state nothing;
    the lookup of the dataset shows the source declaration before the inferred one.
    """
    base = loads(call_tool, tmp_path, 3)
    extract(call_tool, base, [declared_field("amount")])
    source: Payload = {
        "statement": {"kind": "dataset", "ref": dataset("warehouse", "dw", "orders")},
        "first_line": 1,
        "last_line": 1,
        "quote": LINE,
    }

    sourced = extract(call_tool, base, [source])
    later = extract(call_tool, base, [declared_field("total")])

    ids = element_ids(tmp_path)
    about = call_tool("atlas_about", {**base, "key": ORDERS})
    assert {
        key: [(state, rests) for _, state, rests in claims] for key, claims in container_claims(tmp_path).items()
    } == {key: [("unverified", (ids["amount"],))] for key in (ORDERS, DW, WAREHOUSE)}
    assert [len(answer.splitlines()) for answer in (sourced, later)] == [1, 1]
    assert about.index("codebase:etl/load_1.sql") < about.index("inferred by path_container")


def test_two_runs_over_the_same_sources_give_equal_container_claims(tmp_path: Path) -> None:
    """
    Arrange: two data directories with the same codebase and the same two files.
    Act: in each, submit a field of the first file; in the second file's task, submit a field with an argument that
    the tool does not take, so the task stays open, then submit the same field again.
    Assert: the repeated field adds no container claim and is counted as held already; the container claims of
    both directories have equal ids, states and bases.
    """
    held: list[dict[str, list[tuple[str, str | None, tuple[str, ...]]]]] = []
    for name in ("first", "second"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "settings.yaml").write_text("vexicon: false\n")
        call_tool = tool_caller(directory)
        base = loads(call_tool, directory, 2)
        extract(call_tool, base, [declared_field("amount")])
        claimed = call_tool(
            "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "h"}
        )
        task = {**base, "task_id": task_id_of(claimed)}
        kept = call_tool(
            "atlas_submit_findings", {**task, "findings": [declared_field("tax")], "statements": [{"kind": "x"}]}
        )
        before = container_claims(directory)
        again = call_tool("atlas_submit_findings", {**task, "findings": [declared_field("tax")]})
        assert kept.splitlines()[0] == (
            "The task is still open, and this call used no attempt. Accepted 1 finding, of which the atlas held 0 "
            "already."
        )
        assert again.splitlines() == ["Accepted 0 new claims and 1 finding that the atlas held already. Task done."]
        assert container_claims(directory) == before
        held.append(before)

    assert held[0] == held[1]


def test_an_infer_run_leaves_the_container_claims_in_force(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a field of an undeclared dataset and the containers that the atlas stated for it.
    Act: run atlas_infer, render the datasets of the stated system, and run its infer task with no finding.
    Assert: each container claim is still in force with no mark, and atlas_infer states no container.
    """
    base = loads(call_tool, tmp_path, 1)
    extract(call_tool, base, [declared_field("amount")])
    before = container_claims(tmp_path)

    run = call_tool("atlas_infer", base)
    call_tool("atlas_add_datasets", {**base, "system": WAREHOUSE})
    call_tool("atlas_plan_inference", base)
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "infer", "batch": DW, "agent": "atlas-reasoner", "model": "m"}
    )
    done = call_tool("atlas_submit_inferences", {**base, "task_id": task_id_of(claimed), "findings": []})

    assert done.endswith("Task done.")
    assert "containers" not in run
    assert container_claims(tmp_path) == before
    with Atlases() as atlases, atlases.open(tmp_path).writer.connect() as connection:
        assert list(connection.scalars(select(orm.InferenceMark.mark))) == []


def test_the_reasoner_cannot_state_a_path_container(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a field of an undeclared dataset and its infer task.
    Act: the reasoner submits a finding with the method path_container.
    Assert: the finding is refused with a problem that names the method.
    """
    base = loads(call_tool, tmp_path, 1)
    extract(call_tool, base, [declared_field("amount")])
    call_tool("atlas_add_datasets", {**base, "system": WAREHOUSE})
    call_tool("atlas_plan_inference", base)
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "infer", "batch": DW, "agent": "atlas-reasoner", "model": "m"}
    )

    answer = refusal(
        call_tool,
        "atlas_submit_inferences",
        {
            **base,
            "task_id": task_id_of(claimed),
            "findings": [
                {
                    "statement": {"kind": "description", "subject": ORDERS, "text": "Orders."},
                    "rests_on": [element_ids(tmp_path)["amount"]],
                    "method": "path_container",
                    "reason": "the field holds it",
                }
            ],
        },
    )

    assert "the method path_container is for the containers that the atlas states" in answer


def test_a_rejected_container_claim_is_not_stated_again(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: two extract tasks; the first declares a field of an undeclared dataset.
    Act: a person rejects the container claim of the dataset; atlas_infer runs; the second task declares another
    field of the dataset.
    Assert: neither atlas_infer nor the second submission states the dataset again; the rejected claim is the only
    claim of the dataset.
    """
    base = loads(call_tool, tmp_path, 2)
    extract(call_tool, base, [declared_field("amount")])
    [(orders_claim, _, _)] = container_claims(tmp_path)[ORDERS]

    judge(call_tool, base, orders_claim, "rejected")
    run = call_tool("atlas_infer", base)
    later = extract(call_tool, base, [declared_field("total")])

    assert "containers" not in run
    assert later.splitlines() == ["Accepted 1 new claim and 0 findings that the atlas held already. Task done."]
    assert [(claim_id, state) for claim_id, state, _ in container_claims(tmp_path)[ORDERS]] == [
        (orders_claim, "rejected")
    ]
    assert ORDERS not in declared_keys(tmp_path)


def test_a_single_stated_container_is_named_as_it(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: two extract tasks; the first declares a field of an undeclared dataset, so its namespace and system
    are stated.
    Act: the second declares a field of another dataset of that namespace.
    Assert: the note names that dataset alone and says that the atlas stated it.
    """
    base = loads(call_tool, tmp_path, 2)
    extract(call_tool, base, [declared_field("amount")])
    returns: Payload = {
        "statement": {"kind": "field", "ref": field("warehouse", "dw", "returns", "x")},
        "first_line": 1,
        "last_line": 1,
        "quote": LINE,
    }

    answer = extract(call_tool, base, [returns])

    assert answer.splitlines()[1] == (
        "note: no claim declared dataset:warehouse/dw/returns, so the atlas stated it as an inferred claim that rests "
        "on the declaration of this submission with the smallest key that holds it on its path."
    )


def test_two_declarations_of_one_key_give_the_witness_with_the_smaller_claim_id(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an extract task of a file that loads a dataset whose system nobody declared.
    Act: submit two declarations of the same field, each with another quote.
    Assert: each container claim rests on the declaration with the smaller claim id.
    """
    base = loads(call_tool, tmp_path, 1)

    extract(call_tool, base, [declared_field("amount"), {**declared_field("amount"), "quote": "dw.orders (amount"}])

    with Atlases() as atlases, atlases.open(tmp_path).reader.connect() as connection:
        declarations = connection.scalars(select(orm.Claim.id).where(orm.Claim.kind == "field")).all()
    assert len(declarations) == 2
    assert {key: [rests for _, _, rests in claims] for key, claims in container_claims(tmp_path).items()} == {
        key: [(min(declarations),)] for key in (ORDERS, DW, WAREHOUSE)
    }


def test_a_finding_that_needs_a_rejected_declaration_is_refused_with_the_cause(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an extract task whose first call holds a field declaration of an undeclared dataset.
    Act: a person rejects the field; the task then submits the field again with a description of the dataset.
    Assert: the description is refused with a problem that names the field and the rejection.
    """
    base = loads(call_tool, tmp_path, 1)
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "h"}
    )
    task = {**base, "task_id": task_id_of(claimed)}
    call_tool("atlas_submit_findings", {**task, "findings": [declared_field("amount")], "statements": [{"kind": "x"}]})
    description: Payload = {
        "statement": {"kind": "description", "subject": ORDERS, "text": "Orders."},
        "first_line": 1,
        "last_line": 1,
        "quote": LINE,
    }

    judge(call_tool, base, element_ids(tmp_path)["amount"], "rejected")
    answer = refusal(call_tool, "atlas_submit_findings", {**task, "findings": [declared_field("amount"), description]})

    assert (
        f"findings.1: {ORDERS} is declared only by findings.0, whose statement stays out of force: a person rejected "
        "the claim that states it"
    ) in answer
    assert ORDERS not in declared_keys(tmp_path)


def review_task(call_tool: ToolCaller, base: dict[str, object]) -> dict[str, object]:
    """The arguments of a review task that a verifier claimed, after the reviews are planned."""
    call_tool("atlas_plan_reviews", base)
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "review", "batch": "all", "agent": "atlas-verifier", "model": "opus"}
    )
    return {**base, "task_id": task_id_of(claimed)}


def test_a_review_states_the_container_of_a_held_element(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an extract task declares the dataset from its source and a field of it; a person rejects the source
    declaration of the dataset.
    Act: a review task of the file submits the field again.
    Assert: the atlas states the dataset as a container on the field, and the dataset is declared again.
    """
    base = loads(call_tool, tmp_path, 1)
    source: Payload = {
        "statement": {"kind": "dataset", "ref": dataset("warehouse", "dw", "orders")},
        "first_line": 1,
        "last_line": 1,
        "quote": LINE,
    }
    extract(call_tool, base, [source, declared_field("amount")])
    with Atlases() as atlases, atlases.open(tmp_path).reader.connect() as connection:
        source_id = connection.scalars(select(orm.Claim.id).where(orm.Claim.kind == "dataset")).one()
    judge(call_tool, base, source_id, "rejected")
    task = review_task(call_tool, base)

    call_tool("atlas_submit_findings", {**task, "findings": [declared_field("amount")]})

    assert [(state, rests) for _, state, rests in container_claims(tmp_path)[ORDERS]] == [
        ("unverified", (element_ids(tmp_path)["amount"],))
    ]
    assert ORDERS in declared_keys(tmp_path)


def test_a_review_counts_its_held_declarations_as_declared(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a review task whose first call holds a field declaration of another undeclared dataset.
    Act: the second call of the task describes that dataset.
    Assert: the description is accepted with the held findings, and the task is done.
    """
    base = loads(call_tool, tmp_path, 1)
    extract(call_tool, base, [declared_field("amount")])
    returns: Payload = {
        "statement": {"kind": "field", "ref": field("warehouse", "stage", "returns", "x")},
        "first_line": 1,
        "last_line": 1,
        "quote": LINE,
    }
    description: Payload = {
        "statement": {"kind": "description", "subject": dataset("warehouse", "stage", "returns"), "text": "Returns."},
        "first_line": 1,
        "last_line": 1,
        "quote": LINE,
    }
    task = review_task(call_tool, base)
    call_tool(
        "atlas_submit_findings",
        {**task, "findings": [declared_field("amount"), returns], "statements": [{"kind": "x"}]},
    )

    answer = call_tool("atlas_submit_findings", {**task, "findings": [description]})

    assert answer.splitlines()[0] == "Upheld 1 claim and added 2. The atlas held 1 finding of yours already. Task done."
