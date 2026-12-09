from pathlib import Path

from agent_skills_mcp.atlas.claims import Claim
from tests.atlas_db import Atlases, build_test_project, fill
from tests.atlas_payloads import Payload, dataset, field, process, system
from tests.conftest import ToolCaller
from tests.test_atlas_inference import (
    catalog_claim,
    claim_infer_task,
    derivation_payload,
    inferred,
    read_claim,
    reported_claim,
    states_of,
)
from tests.test_atlas_inference_rules import gap_payload, infer
from tests.test_atlas_merges import same_as, stated


def merged_by_user(merged: Payload, kept: Payload) -> Claim:
    """A merge that a person states, so its kept element is kept."""
    return stated(same_as(merged, kept), origin="user")


def declared_datasets(*names: str) -> list[Claim]:
    return [
        stated({"kind": "system", "ref": system("dw")}),
        *(stated({"kind": "dataset", "ref": dataset("dw", name)}) for name in names),
    ]


def derived(target: Payload, source: Payload) -> Claim:
    return stated(derivation_payload(target, source))


def stop_line(text: str) -> str:
    (line,) = [line for line in text.splitlines() if line.startswith("upstream trace stops at: ")]
    return line


def merged_source_atlas(data_dir: Path) -> None:
    """Dataset a is merged into dataset b, and only a has a derivation, from s."""
    fill(
        data_dir,
        claims=[
            *declared_datasets("a", "b", "s"),
            derived(dataset("dw", "a"), dataset("dw", "s")),
            merged_by_user(dataset("dw", "a"), dataset("dw", "b")),
        ],
    )


def test_a_derivation_of_a_merged_dataset_feeds_its_group_so_the_trace_of_the_kept_dataset_stops_at_the_source(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a is merged into b; a derivation gives a from s.
    Act: trace b upstream.
    Assert: the trace stops at s only, not at b.
    """
    merged_source_atlas(data_dir)

    text = call_tool("atlas_upstream", {"key": "dataset:dw/b"})

    assert stop_line(text) == "upstream trace stops at: dataset:dw/s"


def test_the_trace_of_the_merged_dataset_gives_the_stops_of_its_group(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a is merged into b; a derivation gives a from s.
    Act: trace a upstream.
    Assert: the stop line is the one of b.
    """
    merged_source_atlas(data_dir)

    text = call_tool("atlas_upstream", {"key": "dataset:dw/a"})

    assert stop_line(text) == "upstream trace stops at: dataset:dw/s"


def test_a_trace_that_reaches_a_merged_dataset_goes_on_from_its_kept_dataset(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a derivation gives b from a2; a2 is merged into k; a derivation gives k from s.
    Act: trace b upstream.
    Assert: the trace stops at s only, and a2 is no stop.
    """
    fill(
        data_dir,
        claims=[
            *declared_datasets("a2", "b", "k", "s"),
            derived(dataset("dw", "b"), dataset("dw", "a2")),
            derived(dataset("dw", "k"), dataset("dw", "s")),
            merged_by_user(dataset("dw", "a2"), dataset("dw", "k")),
        ],
    )

    text = call_tool("atlas_upstream", {"key": "dataset:dw/b"})

    assert stop_line(text) == "upstream trace stops at: dataset:dw/s"


def test_a_stop_is_named_by_the_kept_key_of_its_group(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a derivation gives b from s2; s2 is merged into s; nothing gives s or s2.
    Act: trace b upstream.
    Assert: the stop line names s.
    """
    fill(
        data_dir,
        claims=[
            *declared_datasets("b", "s", "s2"),
            derived(dataset("dw", "b"), dataset("dw", "s2")),
            merged_by_user(dataset("dw", "s2"), dataset("dw", "s")),
        ],
    )

    text = call_tool("atlas_upstream", {"key": "dataset:dw/b"})

    assert stop_line(text) == "upstream trace stops at: dataset:dw/s"


def test_the_declared_fields_of_a_group_are_the_fields_of_all_its_members_each_once_by_its_kept_key(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a has the fields x and y, b has the field x; a is merged into b, and the field x of a into the field x
    of b; a derivation gives the field x of b only, from the field x of s.
    Act: trace b upstream.
    Assert: the stop of b says once that no derivation gives the field y of a, and does not name x.
    """
    fill(
        data_dir,
        claims=[
            *declared_datasets("a", "b", "s"),
            *(
                stated({"kind": "field", "ref": field("dw", name, column), "data_type": "int"})
                for name, column in [("a", "x"), ("a", "y"), ("b", "x"), ("s", "x")]
            ),
            derived(field("dw", "b", "x"), field("dw", "s", "x")),
            merged_by_user(dataset("dw", "a"), dataset("dw", "b")),
            merged_by_user(field("dw", "a", "x"), field("dw", "b", "x")),
        ],
    )

    text = call_tool("atlas_upstream", {"key": "dataset:dw/b"})

    assert stop_line(text) == ("upstream trace stops at: dataset:dw/b (no derivation gives field:dw/a/y), dataset:dw/s")


def infer_tasks_of_dw(data_dir: Path, call_tool: ToolCaller, claims: list[Claim], count: int) -> list[str]:
    """Fill the claims, render the datasets of dw, plan inference and claim `count` infer tasks of dw."""
    fill(data_dir, claims=claims)
    base = {"project": build_test_project().id}
    call_tool("atlas_add_datasets", {**base, "system": "system:dw"})
    call_tool("atlas_plan_inference", base)
    return [claim_infer_task(call_tool, "system:dw", f"reasoner {number}") for number in range(count)]


def task_of(claimed: list[str], key: str) -> str:
    (task,) = [text for text in claimed if text.splitlines()[0].endswith(f": {key}")]
    return task


def test_an_infer_task_of_the_kept_dataset_sees_the_facts_the_writers_and_the_sources_of_a_merged_dataset(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a is merged into b; a derivation gives a from s; a description is stated on a; a routine writes a; the
    datasets of dw are rendered and their infer tasks planned.
    Act: claim the infer task of b.
    Assert: the task lists the description of a and the routine with its write of a, and its trace stops at s only.
    """
    loader = process(system("dw"), "load_a")
    description = read_claim(
        {"kind": "description", "subject": dataset("dw", "a"), "text": "Orders before 2020."}, "docs/a.md", 1
    )
    writes = read_claim(
        {"kind": "access", "process": loader, "asset": dataset("dw", "a"), "mode": "write"}, "dw/load_a.sql", 2
    )
    claims = [
        reported_claim({"kind": "system", "ref": system("dw")}),
        *(catalog_claim({"kind": "dataset", "ref": dataset("dw", name)}, line) for line, name in enumerate("abs", 1)),
        read_claim({"kind": "process", "ref": loader}, "dw/load_a.sql", 1),
        writes,
        description,
        read_claim(derivation_payload(dataset("dw", "a"), dataset("dw", "s")), "etl/a.sql", 1),
        merged_by_user(dataset("dw", "a"), dataset("dw", "b")),
    ]

    task = task_of(infer_tasks_of_dw(data_dir, call_tool, claims, 3), "dataset:dw/b")

    lines = task.splitlines()
    assert any(line.startswith(f"{description.id} ") for line in lines)
    assert "process:system:dw/load_a (reads no other dataset):" in lines
    assert any(line.startswith(f"  {writes.id} ") for line in lines)
    assert lines[-1] == "upstream trace stops at: dataset:dw/s (has its own task)"


def test_a_stop_has_its_own_task_when_a_member_of_its_group_other_than_the_kept_one_has_an_infer_task(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a derivation gives b of dw from k of a lake that is not rendered; m of dw is merged into k; the
    datasets of dw are rendered and their infer tasks planned, so m has an infer task and k has none.
    Act: claim the infer task of b.
    Assert: the stop at k carries the mark `has its own task`.
    """
    claims = [
        reported_claim({"kind": "system", "ref": system("dw")}),
        reported_claim({"kind": "system", "ref": system("lake")}),
        catalog_claim({"kind": "dataset", "ref": dataset("dw", "b")}, 1),
        catalog_claim({"kind": "dataset", "ref": dataset("dw", "m")}, 2),
        catalog_claim({"kind": "dataset", "ref": dataset("lake", "k")}, 3),
        read_claim(derivation_payload(dataset("dw", "b"), dataset("lake", "k")), "etl/b.sql", 1),
        merged_by_user(dataset("dw", "m"), dataset("lake", "k")),
    ]

    task = task_of(infer_tasks_of_dw(data_dir, call_tool, claims, 2), "dataset:dw/b")

    assert task.splitlines()[-1] == "upstream trace stops at: dataset:lake/k (has its own task)"


def test_an_inferred_gap_of_a_merged_dataset_is_withdrawn_when_a_derivation_gives_its_kept_dataset(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: an inferred gap of a missing derivation on a is in force; a is merged into b.
    Act: run atlas_infer; a derivation then gives b from s; run atlas_infer again.
    Assert: the first run withdraws nothing; the second withdraws the gap.
    """
    declared = [
        reported_claim({"kind": "system", "ref": system("dw")}),
        *(catalog_claim({"kind": "dataset", "ref": dataset("dw", name)}, line) for line, name in enumerate("abs", 1)),
    ]
    gap = inferred(gap_payload(dataset("dw", "a")), [declared[1]], method="source_trace")
    fill(data_dir, claims=[*declared, gap, merged_by_user(dataset("dw", "a"), dataset("dw", "b"))])

    before = infer(call_tool)
    fill(data_dir, claims=[read_claim(derivation_payload(dataset("dw", "b"), dataset("dw", "s")), "etl/b.sql", 1)])
    after = infer(call_tool)
    with atlas_databases.open(data_dir).reader.connect() as connection:
        states = states_of(connection, gap)

    assert [answer.split(". ")[4] for answer in (before, after)] == [
        f"{count} inferred gaps no longer follow" for count in (0, 1)
    ]
    assert states == ["stale"]


def test_without_merges_a_stop_lists_the_declared_fields_that_no_derivation_gives(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a staging table with the fields date_key and amount, whose date_key a dimension of dates gives; no
    merge.
    Act: trace the staging table upstream.
    Assert: the stop line names the dimension and the staging table with amount, as before merges counted.
    """
    fill(
        data_dir,
        claims=[
            *declared_datasets("sales_stage", "dates"),
            *(
                stated({"kind": "field", "ref": field("dw", name, column), "data_type": "int"})
                for name, column in [("sales_stage", "date_key"), ("sales_stage", "amount"), ("dates", "date_key")]
            ),
            derived(field("dw", "sales_stage", "date_key"), field("dw", "dates", "date_key")),
        ],
    )

    text = call_tool("atlas_upstream", {"key": "dataset:dw/sales_stage"})

    assert stop_line(text) == (
        "upstream trace stops at: dataset:dw/dates, "
        "dataset:dw/sales_stage (no derivation gives field:dw/sales_stage/amount)"
    )


def test_a_derivation_of_a_field_that_no_merge_holds_feeds_the_group_of_its_dataset(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a is merged into b; b declares no field; a has the field y, which no merge holds; a derivation gives y
    only, from the field y of s.
    Act: trace b upstream.
    Assert: the trace stops at s only, not at b.
    """
    fill(
        data_dir,
        claims=[
            *declared_datasets("a", "b", "s"),
            *(stated({"kind": "field", "ref": field("dw", name, "y"), "data_type": "int"}) for name in ("a", "s")),
            derived(field("dw", "a", "y"), field("dw", "s", "y")),
            merged_by_user(dataset("dw", "a"), dataset("dw", "b")),
        ],
    )

    text = call_tool("atlas_upstream", {"key": "dataset:dw/b"})

    assert stop_line(text) == "upstream trace stops at: dataset:dw/s"


def test_the_stop_of_a_group_lists_the_field_of_a_merged_dataset_that_no_derivation_gives(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a is merged into b; a has the fields x and y, which no merge holds; b declares no field; a derivation
    gives x only, from the field x of s.
    Act: trace b upstream.
    Assert: the stop of b lists y of a and does not list x.
    """
    fill(
        data_dir,
        claims=[
            *declared_datasets("a", "b", "s"),
            *(
                stated({"kind": "field", "ref": field("dw", name, column), "data_type": "int"})
                for name, column in [("a", "x"), ("a", "y"), ("s", "x")]
            ),
            derived(field("dw", "a", "x"), field("dw", "s", "x")),
            merged_by_user(dataset("dw", "a"), dataset("dw", "b")),
        ],
    )

    text = call_tool("atlas_upstream", {"key": "dataset:dw/b"})

    assert stop_line(text) == ("upstream trace stops at: dataset:dw/b (no derivation gives field:dw/a/y), dataset:dw/s")


def merged_field_gap_atlas(data_dir: Path) -> Claim:
    """
    a is merged into b, and the field x of a into the field x of b; b also has the field z; a derivation gives z of
    b only, from the field z of s; an inferred gap of a missing derivation on the field x of a is in force. Returns
    the gap.
    """
    declared = [
        reported_claim({"kind": "system", "ref": system("dw")}),
        *(catalog_claim({"kind": "dataset", "ref": dataset("dw", name)}, line) for line, name in enumerate("abs", 1)),
        *(
            catalog_claim({"kind": "field", "ref": field("dw", name, column), "data_type": "int"}, line)
            for line, (name, column) in enumerate([("a", "x"), ("b", "x"), ("b", "z"), ("s", "z")], start=4)
        ),
    ]
    gap = inferred(gap_payload(field("dw", "a", "x")), [declared[4]], method="source_trace")
    fill(
        data_dir,
        claims=[
            *declared,
            gap,
            read_claim(derivation_payload(field("dw", "b", "z"), field("dw", "s", "z")), "etl/b.sql", 1),
            merged_by_user(dataset("dw", "a"), dataset("dw", "b")),
            merged_by_user(field("dw", "a", "x"), field("dw", "b", "x")),
        ],
    )
    return gap


def test_an_inferred_gap_of_a_merged_field_stays_while_the_stop_of_its_group_lists_the_kept_field(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the field x of a is merged into the field x of b; a derivation gives the field z of b only; an inferred
    gap of a missing derivation on the field x of a is in force.
    Act: run atlas_infer.
    Assert: the run keeps the gap.
    """
    gap = merged_field_gap_atlas(data_dir)

    answer = infer(call_tool)
    with atlas_databases.open(data_dir).reader.connect() as connection:
        states = states_of(connection, gap)

    assert answer.split(". ")[4] == "0 inferred gaps no longer follow"
    assert states == ["unverified"]


def test_an_inferred_gap_of_a_merged_field_is_withdrawn_when_a_derivation_gives_the_kept_field(
    data_dir: Path, call_tool: ToolCaller, atlas_databases: Atlases
) -> None:
    """
    Arrange: the store of the test before, with one more derivation that gives the field x of b.
    Act: run atlas_infer.
    Assert: the run withdraws the gap.
    """
    gap = merged_field_gap_atlas(data_dir)
    fill(
        data_dir, claims=[read_claim(derivation_payload(field("dw", "b", "x"), field("dw", "s", "z")), "etl/b.sql", 2)]
    )

    answer = infer(call_tool)
    with atlas_databases.open(data_dir).reader.connect() as connection:
        states = states_of(connection, gap)

    assert answer.split(". ")[4] == "1 inferred gaps no longer follow"
    assert states == ["stale"]
