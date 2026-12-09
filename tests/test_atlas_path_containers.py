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
    both fields; the answer holds one note that names the three containers; each container is declared.
    """
    base = loads(call_tool, tmp_path, 1)

    answer = extract(call_tool, base, [declared_field("amount"), declared_field("tax")])

    ids = element_ids(tmp_path)
    basis = tuple(sorted([ids["amount"], ids["tax"]]))
    assert answer.splitlines() == [
        "Accepted 2 new claims and 0 findings that the atlas held already. Task done.",
        f"note: no claim declared {ORDERS}, {DW}, {WAREHOUSE}, so the atlas stated each as an inferred claim that "
        "rests on the declarations of this submission whose keys hold it on their path.",
    ]
    assert {
        key: [(state, rests) for _, state, rests in claims] for key, claims in container_claims(tmp_path).items()
    } == {
        ORDERS: [("unverified", basis)],
        DW: [("unverified", basis)],
        WAREHOUSE: [("unverified", basis)],
    }
    assert {ORDERS, DW, WAREHOUSE} <= declared_keys(tmp_path)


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


def test_a_later_element_grows_the_basis_and_the_withdrawal_of_every_element_makes_it_stale(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: two extract tasks; the first declares one field of an undeclared dataset, the second another field.
    Act: reject the first field, then the second, by a person's verdicts.
    Assert: the second submission states each container again on both fields and withdraws the first claim; the
    container stays in force while one field is in force, and is stale and no longer declared when none is.
    """
    base = loads(call_tool, tmp_path, 2)
    extract(call_tool, base, [declared_field("amount")])
    first = container_claims(tmp_path)[ORDERS]
    extract(call_tool, base, [declared_field("tax")])
    ids = element_ids(tmp_path)
    grown = container_claims(tmp_path)[ORDERS]

    def reject(claim_id: str) -> None:
        call_tool(
            "atlas_record_verdicts",
            {
                **base,
                "judgments": [{"outcome": "rejected", "claim": claim_id, "reason": "not_stated"}],
                "person": "jane-doe",
            },
        )

    reject(ids["amount"])
    one_left = container_claims(tmp_path)[ORDERS]
    reject(ids["tax"])
    none_left = container_claims(tmp_path)[ORDERS]

    assert [(state, rests) for _, state, rests in first] == [("unverified", (ids["amount"],))]
    assert [(state, rests) for _, state, rests in grown] == [
        ("stale", (ids["amount"],)),
        ("unverified", tuple(sorted([ids["amount"], ids["tax"]]))),
    ]
    assert [state for _, state, _ in one_left] == ["stale", "unverified"]
    assert [state for _, state, _ in none_left] == ["stale", "stale"]
    assert ORDERS not in declared_keys(tmp_path)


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


def test_a_later_source_declaration_comes_first_and_stops_the_growth(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: three extract tasks; the first declares a field of an undeclared dataset.
    Act: the second declares the dataset itself from its source, the third another field of it.
    Assert: the stated dataset claim stays in force and keeps its one basis; the lookup of the dataset shows the
    source declaration before the inferred one; the namespace and the system grow as before.
    """
    base = loads(call_tool, tmp_path, 3)
    extract(call_tool, base, [declared_field("amount")])
    source: Payload = {
        "statement": {"kind": "dataset", "ref": dataset("warehouse", "dw", "orders")},
        "first_line": 1,
        "last_line": 1,
        "quote": LINE,
    }

    extract(call_tool, base, [source])
    extract(call_tool, base, [declared_field("total")])

    ids = element_ids(tmp_path)
    held = container_claims(tmp_path)
    about = call_tool("atlas_about", {**base, "key": ORDERS})
    assert [(state, rests) for _, state, rests in held[ORDERS]] == [("unverified", (ids["amount"],))]
    assert [state for _, state, _ in held[WAREHOUSE]] == ["stale", "stale", "unverified"]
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
    Assert: each container claim is still in force with no mark.
    """
    base = loads(call_tool, tmp_path, 1)
    extract(call_tool, base, [declared_field("amount")])
    before = container_claims(tmp_path)

    call_tool("atlas_infer", base)
    call_tool("atlas_add_datasets", {**base, "system": WAREHOUSE})
    call_tool("atlas_plan_inference", base)
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "infer", "batch": DW, "agent": "atlas-reasoner", "model": "m"}
    )
    done = call_tool("atlas_submit_inferences", {**base, "task_id": task_id_of(claimed), "findings": []})

    assert done.endswith("Task done.")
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
