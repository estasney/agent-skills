from collections.abc import Mapping
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.ledger import Unplanned
from agent_skills_mcp.atlas.plan import Batch, Slice, plan_problems, within_budget
from agent_skills_mcp.settings import AtlasSettings
from tests.atlas_db import declare_whole_parts, locate_project, plan_all
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import refusal, task_id_of
from tests.test_atlas_lookup_tools import call_with_settings
from tests.test_atlas_track_tools import write_files


def budget_caller(data_dir: Path, lines: int) -> ToolCaller:
    return partial(call_with_settings, data_dir, AtlasSettings(run_budget_lines=lines))


def read_repo(call_tool: ToolCaller, working_dir: Path, files: Mapping[str, str]) -> dict[str, str]:
    """Track the files in the repo `etl`, read them and declare one part over all of them. The base arguments of the
    project."""
    etl = write_files(working_dir / "etl", files)
    base = {"project": locate_project(call_tool, working_dir)}
    call_tool("atlas_track_repo", {**base, "path": str(etl), "files": sorted(files)})
    call_tool("atlas_read_tracked", base)
    declare_whole_parts(call_tool, base)
    return base


def plan_whole(call_tool: ToolCaller, base: Mapping[str, str], batch: str, documents: Mapping[str, int]) -> str:
    """Plan each document whole, in one batch."""
    slices = [
        {"document": f"codebase:etl/{name}", "first_line": 1, "last_line": count} for name, count in documents.items()
    ]
    return call_tool("atlas_plan", {**base, "batches": [{"name": batch, "slices": slices}]})


def finish_batch(call_tool: ToolCaller, base: Mapping[str, str], batch: str, tasks: int) -> None:
    """Claim each extract task of the batch and submit no finding."""
    for _ in range(tasks):
        claimed = call_tool(
            "atlas_claim_task",
            {**base, "kind": "extract", "batch": batch, "agent": "atlas-extractor", "model": "haiku"},
        )
        call_tool("atlas_submit_findings", {**base, "task_id": task_id_of(claimed), "findings": []})


def two_lines(name: str) -> str:
    return f"select {name}\nfrom t\n"


def test_without_a_budget_the_map_has_no_budget_line_and_the_plan_takes_every_document(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: three read documents and no budget.
    Act: list the map and plan every document.
    Assert: the map lists the three documents and no budget line; the plan takes all three.
    """
    base = read_repo(call_tool, data_dir, {"a.sql": two_lines("a"), "b.sql": two_lines("b"), "c.sql": two_lines("c")})

    listed = call_tool("atlas_map", base)
    planned = plan_all(call_tool, base)

    assert listed.splitlines() == [
        "codebase:etl/a.sql 2 lines about codebase:etl, part part:etl/all",
        "codebase:etl/b.sql 2 lines about codebase:etl, part part:etl/all",
        "codebase:etl/c.sql 2 lines about codebase:etl, part part:etl/all",
    ]
    assert planned == "Planned 3 extract tasks in 1 batches."


def test_the_map_lists_the_documents_within_the_budget_then_the_budget_line_then_the_rest(data_dir: Path) -> None:
    """
    Arrange: three read documents of two lines each, and a budget of four lines.
    Act: list the map.
    Assert: the first two documents, the budget line with their counts and the count of the rest, the third.
    """
    call_tool = budget_caller(data_dir, 4)
    base = read_repo(call_tool, data_dir, {"a.sql": two_lines("a"), "b.sql": two_lines("b"), "c.sql": two_lines("c")})

    listed = call_tool("atlas_map", base)

    assert listed.splitlines() == [
        "codebase:etl/a.sql 2 lines about codebase:etl, part part:etl/all",
        "codebase:etl/b.sql 2 lines about codebase:etl, part part:etl/all",
        "budget: 4 lines for one run. The 2 documents above hold 4 lines. 1 more documents with 2 lines are over "
        "the budget and wait for the next run:",
        "codebase:etl/c.sql 2 lines about codebase:etl, part part:etl/all",
    ]


def test_a_plan_over_the_budget_is_refused_and_a_plan_within_it_is_accepted(data_dir: Path) -> None:
    """
    Arrange: three read documents of two lines each, and a budget of four lines.
    Act: plan all three; then plan the first two.
    Assert: the plan of three is refused with the budget problem and plans nothing; the plan of two is accepted.
    """
    call_tool = budget_caller(data_dir, 4)
    base = read_repo(call_tool, data_dir, {"a.sql": two_lines("a"), "b.sql": two_lines("b"), "c.sql": two_lines("c")})

    over = refusal(
        call_tool,
        "atlas_plan",
        {
            **base,
            "batches": [
                {
                    "name": "all",
                    "slices": [
                        {"document": f"codebase:etl/{name}", "first_line": 1, "last_line": 2}
                        for name in ("a.sql", "b.sql", "c.sql")
                    ],
                }
            ],
        },
    )
    within = plan_whole(call_tool, base, "run", {"a.sql": 2, "b.sql": 2})

    assert over.splitlines() == [
        "Refused:",
        "- the plan holds 6 lines: the budget of one run is 4 lines. Plan only the documents that atlas_map lists "
        "within the budget",
    ]
    assert within == "Planned 2 extract tasks in 1 batches."


def test_a_second_plan_is_refused_while_the_extract_tasks_of_the_first_are_open(data_dir: Path) -> None:
    """
    Arrange: three read documents of two lines each, a budget of four lines, and a plan of the first two.
    Act: plan the third.
    Assert: refused, because extract tasks are open.
    """
    call_tool = budget_caller(data_dir, 4)
    base = read_repo(call_tool, data_dir, {"a.sql": two_lines("a"), "b.sql": two_lines("b"), "c.sql": two_lines("c")})
    plan_whole(call_tool, base, "run", {"a.sql": 2, "b.sql": 2})

    second = refusal(
        call_tool,
        "atlas_plan",
        {
            **base,
            "batches": [
                {"name": "next", "slices": [{"document": "codebase:etl/c.sql", "first_line": 1, "last_line": 2}]}
            ],
        },
    )

    assert second.splitlines() == [
        "Refused:",
        "- a budget is set and extract tasks are open: with a budget, one call of atlas_plan plans the whole run",
    ]


def test_after_the_run_the_document_left_out_is_listed_and_planned(data_dir: Path) -> None:
    """
    Arrange: three read documents of two lines each, a budget of four lines, a plan of the first two, its tasks done.
    Act: list the map; plan the third document.
    Assert: the map lists the third document within the budget; its plan is accepted.
    """
    call_tool = budget_caller(data_dir, 4)
    base = read_repo(call_tool, data_dir, {"a.sql": two_lines("a"), "b.sql": two_lines("b"), "c.sql": two_lines("c")})
    plan_whole(call_tool, base, "run", {"a.sql": 2, "b.sql": 2})
    finish_batch(call_tool, base, "run", 2)

    listed = call_tool("atlas_map", base)
    planned = plan_whole(call_tool, base, "next", {"c.sql": 2})

    assert listed.splitlines() == [
        "codebase:etl/c.sql 2 lines about codebase:etl, part part:etl/all",
        "budget: 4 lines for one run. The 1 documents above hold 2 lines.",
    ]
    assert planned == "Planned 1 extract tasks in 1 batches."


def test_a_first_document_larger_than_the_budget_is_listed_within_it_and_planned_alone(data_dir: Path) -> None:
    """
    Arrange: a read document of three lines and one of two lines, and a budget of two lines.
    Act: list the map; plan the larger document alone.
    Assert: the larger document is within the budget and the other is over it; the plan is accepted.
    """
    call_tool = budget_caller(data_dir, 2)
    base = read_repo(call_tool, data_dir, {"a.sql": "select a\nfrom t\nwhere x\n", "b.sql": two_lines("b")})

    listed = call_tool("atlas_map", base)
    planned = plan_whole(call_tool, base, "run", {"a.sql": 3})

    assert listed.splitlines() == [
        "codebase:etl/a.sql 3 lines about codebase:etl, part part:etl/all",
        "budget: 2 lines for one run. The 1 documents above hold 3 lines. 1 more documents with 2 lines are over "
        "the budget and wait for the next run:",
        "codebase:etl/b.sql 2 lines about codebase:etl, part part:etl/all",
    ]
    assert planned == "Planned 1 extract tasks in 1 batches."


def test_a_document_left_out_by_an_earlier_run_is_listed_before_a_document_read_later(data_dir: Path) -> None:
    """
    Arrange: two read documents of two lines each, a budget of two lines, a run of the first done, then a new
    document whose path sorts before the document left out, read after it.
    Act: list the map.
    Assert: the document left out comes first, then the new one.
    """
    call_tool = budget_caller(data_dir, 2)
    base = read_repo(call_tool, data_dir, {"b.sql": two_lines("b"), "z.sql": two_lines("z")})
    plan_whole(call_tool, base, "run", {"b.sql": 2})
    finish_batch(call_tool, base, "run", 1)
    read_repo(call_tool, data_dir, {"a.sql": two_lines("a"), "b.sql": two_lines("b"), "z.sql": two_lines("z")})

    listed = call_tool("atlas_map", base)

    assert listed.splitlines() == [
        "codebase:etl/z.sql 2 lines about codebase:etl, part part:etl/all",
        "budget: 2 lines for one run. The 1 documents above hold 2 lines. 1 more documents with 2 lines are over "
        "the budget and wait for the next run:",
        "codebase:etl/a.sql 2 lines about codebase:etl, part part:etl/all",
    ]


def waiting(document: str, lines: int) -> Unplanned:
    return Unplanned(
        document,
        "r1",
        "codebase:etl",
        tuple(f"line {number}" for number in range(lines)),
        frozenset(),
        datetime.now(UTC),
    )


@pytest.mark.parametrize(
    ("counts", "budget", "expected"),
    [
        pytest.param([2, 2, 2], None, 3, id="no budget"),
        pytest.param([2, 2, 2], 4, 2, id="prefix that fills the budget"),
        pytest.param([2, 2, 2], 5, 2, id="prefix below the budget"),
        pytest.param([5, 1], 2, 1, id="a first document over the budget"),
        pytest.param([2, 2], 10, 2, id="all within"),
        pytest.param([], 4, 0, id="no document"),
    ],
)
def test_within_budget_counts_the_leading_documents_that_fit(
    counts: list[int], budget: int | None, expected: int
) -> None:
    """
    Arrange: documents with the counts of waiting lines.
    Act: count the documents within the budget.
    Assert: the longest prefix within the budget, at least one document, every document without a budget.
    """
    documents = [waiting(f"d{position}", count) for position, count in enumerate(counts)]

    count = within_budget(documents, budget)

    assert count == expected


def whole(*documents: Unplanned) -> list[Batch]:
    return [
        Batch(
            name="run",
            slices=tuple(
                Slice(document=found.document, first_line=1, last_line=len(found.lines)) for found in documents
            ),
        )
    ]


def test_plan_problems_refuses_any_plan_with_a_budget_while_extract_tasks_are_open() -> None:
    """
    Arrange: one waiting document and a budget.
    Act: check a plan of it while extract tasks are open.
    Assert: the problem of open extract tasks.
    """
    document = waiting("a", 2)

    problems = plan_problems(whole(document), {"a": document}, 0, (), budget=10, extract_open=True)

    assert problems == [
        "a budget is set and extract tasks are open: with a budget, one call of atlas_plan plans the whole run"
    ]


def test_plan_problems_refuses_a_plan_of_two_documents_over_the_budget() -> None:
    """
    Arrange: two waiting documents of three lines and a budget of four lines.
    Act: check a plan of both.
    Assert: the budget problem with the lines of the plan.
    """
    first, second = waiting("a", 3), waiting("b", 3)

    problems = plan_problems(whole(first, second), {"a": first, "b": second}, 0, (), budget=4, extract_open=False)

    assert problems == [
        "the plan holds 6 lines: the budget of one run is 4 lines. Plan only the documents that atlas_map lists "
        "within the budget"
    ]


def test_plan_problems_accepts_one_document_over_the_budget() -> None:
    """
    Arrange: one waiting document of five lines and a budget of two lines.
    Act: check a plan of it.
    Assert: no problem.
    """
    document = waiting("a", 5)

    problems = plan_problems(whole(document), {"a": document}, 0, (), budget=2, extract_open=False)

    assert problems == []


def test_plan_problems_without_a_budget_accepts_a_plan_while_extract_tasks_are_open() -> None:
    """
    Arrange: two waiting documents of five lines and no budget.
    Act: check a plan of both while extract tasks are open.
    Assert: no problem.
    """
    first, second = waiting("a", 5), waiting("b", 5)

    problems = plan_problems(whole(first, second), {"a": first, "b": second}, 0, (), budget=None, extract_open=True)

    assert problems == []


def test_plan_problems_reports_the_existing_problems_before_the_budget() -> None:
    """
    Arrange: a plan that names a document that does not wait, a budget and open extract tasks.
    Act: check the plan.
    Assert: only the problem of the document.
    """
    document = waiting("a", 2)

    problems = plan_problems(whole(document), {}, 0, (), budget=1, extract_open=True)

    assert problems == ["a is not waiting for a plan: call atlas_map"]
