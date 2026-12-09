import json
from collections.abc import Callable, Mapping
from datetime import timedelta
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from mcp.types import TextContent
from pydantic import TypeAdapter
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import Claim, Rejected, State, Upheld, Verdict
from agent_skills_mcp.atlas.ledger import FailedTask, OpenBatch, Progress, TaskCount, TaskId, TaskKind, TaskState
from agent_skills_mcp.atlas.service import AtlasProgress
from agent_skills_mcp.atlas.units import SourceUnit, numbered_lines
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import AtlasSettings, ServerSettings
from agent_skills_mcp.tools.atlas_build import progress_text
from tests.atlas_db import Atlases, locate_project, plan_all, records_by, whole_documents
from tests.atlas_payloads import Payload, dataset, field, system
from tests.conftest import run

type ToolCaller = Callable[[str, Mapping[str, object]], str]


def shop_rows() -> str:
    rows: list[Payload] = [
        {"kind": "dataset", "system": "shop", "path": ["crm", "customer"]},
        {"kind": "field", "system": "shop", "path": ["crm", "customer"], "field": "id", "data_type": "integer"},
        {"kind": "field", "system": "shop", "path": ["crm", "customer"], "field": "deleted_at"},
        {
            "kind": "dataset",
            "system": "shop",
            "path": ["crm", "active_customer"],
            "definition": "select id\nfrom crm.customer\nwhere deleted_at is null",
        },
        {"kind": "field", "system": "shop", "path": ["crm", "active_customer"], "field": "id"},
    ]
    return "\n".join(json.dumps(row) for row in rows) + "\n"


def identity() -> Payload:
    return {
        "kind": "derivation",
        "target": field("shop", "crm", "active_customer", "id"),
        "source": field("shop", "crm", "customer", "id"),
        "transformation": "identity",
    }


def soft_delete_filter() -> Payload:
    return {
        "kind": "derivation",
        "target": dataset("shop", "crm", "active_customer"),
        "source": field("shop", "crm", "customer", "deleted_at"),
        "transformation": "filter",
    }


def finding(statement: Payload, line: int, quote: str) -> Payload:
    return {"statement": statement, "first_line": line, "last_line": line, "quote": quote}


def refusal(call_tool: ToolCaller, name: str, arguments: Mapping[str, object]) -> str:
    with pytest.raises(ToolError) as refused:
        call_tool(name, arguments)
    return str(refused.value)


def task_id_of(claimed: str) -> int:
    """The id in the first line of a claim-task result, which starts with `task <id>:`."""
    return int(claimed.removeprefix("task ").split(":", 1)[0])


def test_build_flow(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an empty atlas, a rows file of the system shop with a view, and one SQL file of a codebase.
    Act: declare, import, add the source, extract the view's SQL (first a submission that does not parse), plan
    reviews, review with one claim not reproduced, judge it, and read progress.
    Assert: each tool answers in short text, the refused submission names its problem and costs an attempt, and
    the atlas holds the claims and verdicts of each producer.
    """
    rows = tmp_path / "shop.jsonl"
    rows.write_text(shop_rows(), encoding="utf-8")
    root = tmp_path / "etl"
    root.mkdir()
    (root / "load.sql").write_text("insert into dw.customer select * from crm.active_customer\n", encoding="utf-8")
    base = {"project": locate_project(call_tool, tmp_path)}

    declared = call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [
                {"kind": "system", "ref": system("shop")},
                {"kind": "codebase", "ref": {"kind": "codebase", "codebase": "etl"}},
            ],
            "origin": "the user",
            "content": "shop is our web shop database and etl loads the warehouse.",
            "agent": "Claude",
            "model": "opus",
        },
    )
    imported = call_tool("atlas_import_catalog", {**base, "rows_file": str(rows)})
    added = call_tool("atlas_add_sources", {**base, "home": "codebase:etl", "root": str(root), "patterns": ["*.sql"]})
    listed = call_tool("atlas_map", base)
    planned_extracts = call_tool(
        "atlas_plan", {**base, "batches": [{"name": "all", "slices": whole_documents(listed)}]}
    )
    extract = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    unparsed = refusal(
        call_tool,
        "atlas_submit_findings",
        {**base, "task_id": 1, "findings": [finding({**identity(), "transformation": " "}, 1, "select id")]},
    )
    accepted = call_tool(
        "atlas_submit_findings",
        {
            **base,
            "task_id": 1,
            "findings": [finding(identity(), 1, "select id"), finding(soft_delete_filter(), 3, "deleted_at is null")],
        },
    )
    planned = call_tool("atlas_plan_reviews", base)
    review = call_tool(
        "atlas_claim_task", {**base, "kind": "review", "batch": "all", "agent": "atlas-verifier", "model": "opus"}
    )
    review_id = task_id_of(review)
    to_judge = call_tool(
        "atlas_submit_findings", {**base, "task_id": review_id, "findings": [finding(identity(), 1, "select id")]}
    )
    filter_id = numbered_lines(to_judge)[1].split(":")[0]
    judged = call_tool(
        "atlas_submit_judgments",
        {**base, "task_id": review_id, "judgments": [{"outcome": "upheld", "claim": filter_id, "method": "stated"}]},
    )
    progress = call_tool("atlas_progress", base)

    assert declared == "Recorded 2 claims."
    assert imported == (
        "Imported 5 new claims and 1 definitions. 0 definitions are gone. Call atlas_map, then atlas_plan."
    )
    assert added == "Read 1 files and skipped 0 that are not text. 0 files are gone. Call atlas_map, then atlas_plan."
    assert listed == (
        "catalog/shop/definitions/dataset/crm/active_customer.sql 3 lines about dataset:shop/crm/active_customer\n"
        "codebase:etl/load.sql 1 lines about codebase:etl"
    )
    assert planned_extracts == "Planned 2 extract tasks in 1 batches."
    assert extract == (
        "task 1: catalog/shop/definitions/dataset/crm/active_customer.sql about dataset:shop/crm/active_customer\n"
        "1: select id\n"
        "2: from crm.customer\n"
        "3: where deleted_at is null\n"
        "declared: codebase:etl system:shop\n"
        "dataset:shop/crm/customer fields deleted_at, id"
    )
    assert numbered_lines(unparsed) == [
        "Accepted 0 findings, of which the atlas held 0 already, and refused the findings below. The task is still open: it is done when you submit "
        "again, with the corrected findings, or with an empty list when none is left. Submit a finding that you "
        "cannot correct as a gap or in an open form. Attempts left: 2.",
        "- findings.0.statement.derivation.transformation: must be a known name or another name in "
        "plain words, at most 120 characters",
    ]
    assert accepted == "Accepted 2 new claims and 0 findings that the atlas held already. Task done."
    assert planned == "Planned 1 review tasks."
    assert review.startswith(
        f"task {review_id}: catalog/shop/definitions/dataset/crm/active_customer.sql about "
        "dataset:shop/crm/active_customer\n1: select id\n"
    )
    assert numbered_lines(to_judge) == [
        "Upheld 1 claim and added 0. The atlas held 1 finding of yours already. Judge each claim below:",
        f"{filter_id}: dataset:shop/crm/active_customer <- field:shop/crm/customer/deleted_at (filter) | "
        "L3-L3 'deleted_at is null'",
    ]
    assert judged == "Recorded 1 verdicts. Task done."
    assert numbered_lines(progress) == [
        "extract: done 1, pending 1",
        "review: done 1",
        "infer: none",
        "claims: unverified 8, upheld 2, rejected 0, contested 0, stale 0",
        "open extract batch all: 1",
    ]
    assert len(records_by(tmp_path, orm.Claim, "claude")) == 2
    assert len(records_by(tmp_path, orm.Claim, "catalog-import")) == 5
    assert not rows.exists()
    extracted = [TypeAdapter(Claim).validate_json(line) for line in records_by(tmp_path, orm.Claim, "atlas-extractor")]
    assert [claim.producer.name for claim in extracted] == ["atlas-extractor", "atlas-extractor"]
    verdicts = [
        TypeAdapter[Upheld | Rejected](Verdict).validate_json(line)
        for line in records_by(tmp_path, orm.Verdict, "atlas-verifier")
    ]
    assert [(verdict.outcome, verdict.claim) for verdict in verdicts] == [
        ("upheld", extracted[0].id),
        ("upheld", filter_id),
    ]
    assert not records_by(tmp_path, orm.Claim, "atlas-verifier")


def test_unparsed_submission_without_a_task_lists_its_problems(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an empty atlas.
    Act: submit findings that are not a list, for a task id that is not a number.
    Assert: the answer lists both problems, one line each, without the input or a link.
    """
    text = refusal(
        call_tool,
        "atlas_submit_findings",
        {"project": locate_project(call_tool, tmp_path), "task_id": "first", "findings": "none"},
    )

    assert numbered_lines(text) == [
        "Refused:",
        "- task_id: must be a whole number",
        "- findings: must be a list",
    ]


def test_unparsed_submission_for_an_unknown_task_says_so(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an empty atlas.
    Act: submit judgments that do not parse for a task the ledger does not hold.
    Assert: the answer names the missing task.
    """
    text = refusal(
        call_tool,
        "atlas_submit_judgments",
        {"project": locate_project(call_tool, tmp_path), "task_id": 7, "judgments": [{"outcome": "maybe"}]},
    )

    assert text == "No task 7."


def test_claim_says_when_no_task_remains(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an empty atlas.
    Act: claim an extract task.
    Assert: the answer says that none remains.
    """
    text = call_tool(
        "atlas_claim_task",
        {
            "project": locate_project(call_tool, tmp_path),
            "kind": "extract",
            "batch": "all",
            "agent": "atlas-extractor",
            "model": "haiku",
        },
    )

    assert text == "Batch all has no extract task left. Stop."


def test_submission_schemas_reach_the_agent(data_dir: Path) -> None:
    """
    Arrange: the MCP server over an in-memory client.
    Act: list the tools.
    Assert: the input schema of each submission tool spells out the domain types of its items.
    """

    async def schemas() -> dict[str, dict[str, object]]:
        server = build_server(ServerSettings(data_dir=data_dir, vexicon_requirement="vexicon[mcp]==0.0.0"))
        async with Client(server) as client:
            return {tool.name: tool.input_schema for tool in await client.list_tools()}

    listed = run(schemas())

    findings = json.dumps(listed["atlas_submit_findings"])
    assert '"first_line"' in findings
    assert "source_unavailable:" in findings
    assert '"wrong_detail"' in json.dumps(listed["atlas_submit_judgments"])


def declared_and_imported(working_dir: Path, rows: Path, call_tool: ToolCaller) -> None:
    rows.write_text(shop_rows(), encoding="utf-8")
    call_tool(
        "atlas_declare",
        {
            "project": locate_project(call_tool, working_dir),
            "statements": [{"kind": "system", "ref": system("shop")}],
            "origin": "the user",
            "content": "shop is our web shop database.",
            "agent": "claude",
            "model": "opus",
        },
    )
    base = {"project": locate_project(call_tool, working_dir)}
    call_tool("atlas_import_catalog", {**base, "rows_file": str(rows)})
    plan_all(call_tool, base)


def test_review_lists_new_claims_and_a_person_decides(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an extraction of the view's SQL with the filter only, and a claimed review.
    Act: the verifier states the identity alone, then a person upholds the filter claim.
    Assert: the review result lists the filter claim to judge and the verifier's new claim with its id, and the
    person's verdict is recorded.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    declared_and_imported(tmp_path, tmp_path / "shop.jsonl", call_tool)
    extract = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    call_tool(
        "atlas_submit_findings",
        {**base, "task_id": task_id_of(extract), "findings": [finding(soft_delete_filter(), 3, "deleted_at is null")]},
    )
    call_tool("atlas_plan_reviews", base)
    review = call_tool(
        "atlas_claim_task", {**base, "kind": "review", "batch": "all", "agent": "atlas-verifier", "model": "opus"}
    )

    reviewed = numbered_lines(
        call_tool(
            "atlas_submit_findings",
            {**base, "task_id": task_id_of(review), "findings": [finding(identity(), 1, "select id")]},
        )
    )
    filter_id = reviewed[1].split(":")[0]
    decided = call_tool(
        "atlas_record_verdicts",
        {**base, "judgments": [{"outcome": "upheld", "claim": filter_id, "method": "stated"}], "person": "jane-doe"},
    )

    assert (
        reviewed[0]
        == "Upheld 0 claims and added 1. The atlas held 0 findings of yours already. Judge each claim below:"
    )
    assert reviewed[2] == "Your new claims:"
    assert reviewed[3].endswith(": field:shop/crm/active_customer/id <- field:shop/crm/customer/id (identity)")
    assert len(reviewed) == 4
    assert decided == "Recorded 1 verdicts."
    assert len(records_by(tmp_path, orm.Verdict, "jane-doe")) == 1


def test_submission_under_an_ended_lease_is_refused(tmp_path: Path, data_dir: Path) -> None:
    """
    Arrange: a server whose lease ends at once, and a task that worker A claimed and then worker B claimed.
    Act: A submits findings.
    Assert: the answer says that the task is no longer A's.
    """
    settings = ServerSettings(
        data_dir=data_dir,
        vexicon_requirement="vexicon[mcp]==0.0.0",
        atlas=AtlasSettings(lease=timedelta(0)),
    )

    async def calls() -> str:
        async with Client(build_server(settings)) as client:

            async def text(name: str, arguments: dict[str, object]) -> str:
                result = await client.call_tool(name, arguments, raise_on_error=False)
                match result.content[0]:
                    case TextContent(text=content):
                        return content
                    case other:
                        raise TypeError(f"expected text content, got {type(other).__name__}")

            base: dict[str, object] = {"project": await text("atlas_locate", {"working_dir": str(tmp_path)})}
            rows = tmp_path / "shop.jsonl"
            rows.write_text(shop_rows(), encoding="utf-8")
            await text(
                "atlas_declare",
                {
                    **base,
                    "statements": [{"kind": "system", "ref": system("shop")}],
                    "origin": "the user",
                    "content": "shop is our web shop database.",
                    "agent": "claude",
                    "model": "opus",
                },
            )
            await text("atlas_import_catalog", {**base, "rows_file": str(rows)})
            slices = whole_documents(await text("atlas_map", base))
            await text("atlas_plan", {**base, "batches": [{"name": "all", "slices": slices}]})
            first = await text(
                "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "worker-a", "model": "haiku"}
            )
            await text(
                "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "worker-b", "model": "haiku"}
            )
            return await text("atlas_submit_findings", {**base, "task_id": task_id_of(first), "findings": []})

    answer = run(calls())

    assert answer == "Task 1 is no longer yours: its lease ended and another worker claimed it. Claim the next task."


def test_problem_list_is_bounded(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an empty atlas.
    Act: declare names of 25 systems that the atlas does not declare.
    Assert: the refusal lists 20 problems and counts the 5 it leaves out.
    """
    statements = [{"kind": "name", "subject": system(f"s{number:02}"), "name": f"S{number}"} for number in range(25)]

    text = refusal(
        call_tool,
        "atlas_declare",
        {
            "project": locate_project(call_tool, tmp_path),
            "statements": statements,
            "origin": "the user",
            "content": "These are our systems.",
            "agent": "claude",
            "model": "opus",
        },
    )

    lines = numbered_lines(text)
    assert lines[0] == "Refused:"
    assert len(lines) == 22
    assert lines[-1] == "- (5 more problem lines)"


def test_submission_with_a_finding_that_does_not_parse_lists_every_problem(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas with the shop catalog imported, and the extract task of the view's SQL claimed.
    Act: submit a finding of an unknown kind and a finding that names a column the atlas does not declare.
    Assert: one refusal lists the problem of each finding under its position.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    declared_and_imported(tmp_path, tmp_path / "shop.jsonl", call_tool)
    extract = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    unknown_column = {**identity(), "source": field("shop", "crm", "customer", "customer_id")}

    text = refusal(
        call_tool,
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id_of(extract),
            "findings": [finding({"kind": "copy"}, 1, "select id"), finding(unknown_column, 1, "select id")],
        },
    )

    lines = numbered_lines(text)
    assert lines[0].startswith(
        "Accepted 0 findings, of which the atlas held 0 already, and refused the findings below."
    )
    assert [line.split(":", 1)[0] for line in lines[1:]] == ["- findings.0.statement", "- findings.1"]
    assert lines[2].startswith("- findings.1: field:shop/crm/customer/customer_id is not declared")


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        pytest.param("atlas_progress", {}, id="progress"),
        pytest.param("atlas_plan_reviews", {}, id="plan reviews"),
        pytest.param(
            "atlas_claim_task",
            {"kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"},
            id="claim",
        ),
    ],
)
def test_build_tool_refuses_an_unknown_project(
    call_tool: ToolCaller, tool: str, arguments: Mapping[str, object]
) -> None:
    """
    Arrange: a project id that atlas_locate never returned.
    Act: call a build tool with it.
    Assert: the tool says to call atlas_locate.
    """
    text = refusal(call_tool, tool, {"project": "missing-0000", **arguments})

    assert "No project missing-0000. Call atlas_locate" in text


def test_second_findings_of_a_judging_review_say_to_submit_judgments(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a review that waits for the judgment of the claim that its findings did not reproduce.
    Act: submit findings again under the same task.
    Assert: the refusal says to submit the judgments.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    declared_and_imported(tmp_path, tmp_path / "shop.jsonl", call_tool)
    extract = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    call_tool(
        "atlas_submit_findings",
        {**base, "task_id": task_id_of(extract), "findings": [finding(soft_delete_filter(), 3, "deleted_at is null")]},
    )
    call_tool("atlas_plan_reviews", base)
    review = call_tool(
        "atlas_claim_task", {**base, "kind": "review", "batch": "all", "agent": "atlas-verifier", "model": "opus"}
    )
    submission: dict[str, object] = {**base, "task_id": task_id_of(review), "findings": []}
    call_tool("atlas_submit_findings", submission)

    again = refusal(call_tool, "atlas_submit_findings", submission)

    assert again == (
        f"Task {task_id_of(review)} already has your findings and takes no more. Call atlas_submit_judgments with "
        "one judgment for each claim that the result of your findings listed."
    )


def test_submission_after_the_document_changed_says_so(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a claimed extract task of a source file.
    Act: change the file and add it again, then submit findings under the task, and read progress.
    Assert: the refusal says that the document changed, and progress counts the task as superseded.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    declared_and_imported(tmp_path, tmp_path / "shop.jsonl", call_tool)
    root = tmp_path / "etl"
    root.mkdir()
    sources = {**base, "home": "system:shop", "root": str(root), "patterns": ["*.sql"]}
    (root / "load.sql").write_text("select 1\n", encoding="utf-8")
    call_tool("atlas_add_sources", sources)
    plan_all(call_tool, base, "etl")
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "etl", "agent": "atlas-extractor", "model": "h"}
    )
    (root / "load.sql").write_text("select 2\n", encoding="utf-8")
    call_tool("atlas_add_sources", sources)

    refused = refusal(call_tool, "atlas_submit_findings", {**base, "task_id": task_id_of(claimed), "findings": []})
    progress = call_tool("atlas_progress", base)

    assert refused == (
        f"The document of task {task_id_of(claimed)} changed since the task was planned, so the task ended without "
        "a result. Claim the next task."
    )
    assert "superseded 1" in progress.splitlines()[0]


def test_progress_shows_failed_tasks_with_a_retry_apart() -> None:
    """
    Arrange: two failed extract tasks of one batch, one with its retry left and one failed for good.
    Act: write the progress text.
    Assert: the batch is listed for a retry by the verifier, and only the retryable task says it has a retry left, and the
    task with no retry left is offered for a requeue.
    """
    unit = SourceUnit(document="codebase:etl/load.sql", revision="0", first_line=1, lines=("select 1",))
    progress = AtlasProgress(
        tasks=Progress(
            counts=(TaskCount(TaskKind.extract, TaskState.failed, 2),),
            batches=(),
            retry_batches=(OpenBatch("etl", TaskKind.extract, 1),),
            failed=(
                FailedTask(TaskId(1), TaskKind.extract, unit, ("findings.0: bad quote",), retryable=True),
                FailedTask(TaskId(2), TaskKind.extract, unit, ("findings.0: bad quote",), retryable=False),
            ),
        ),
        claims=dict.fromkeys(State, 0),
    )

    assert numbered_lines(progress_text(progress, 20)) == [
        "extract: failed 2",
        "review: none",
        "infer: none",
        "claims: unverified 0, upheld 0, rejected 0, contested 0, stale 0",
        "retry extract batch etl with the verifier: 1",
        "failed extract task 1 codebase:etl/load.sql L1-L1 (one retry left): findings.0: bad quote",
        "failed extract task 2 codebase:etl/load.sql L1-L1: findings.0: bad quote",
        "atlas_requeue_failed can put 1 failed tasks with no retry left back in their batches",
    ]


def test_finding_that_parses_beside_one_that_does_not_is_accepted(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with the shop catalog imported, and the extract task of the view's SQL claimed.
    Act: submit a finding of an unknown kind beside a good finding, then the good finding again.
    Assert: the good finding is a claim at once, the refusal lists only the other, and the resubmission adds no
    second claim and completes the task.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    declared_and_imported(tmp_path, tmp_path / "shop.jsonl", call_tool)
    extract = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    submission = {**base, "task_id": task_id_of(extract)}

    text = refusal(
        call_tool,
        "atlas_submit_findings",
        {**submission, "findings": [finding({"kind": "copy"}, 1, "select id"), finding(identity(), 1, "select id")]},
    )
    again = call_tool("atlas_submit_findings", {**submission, "findings": [finding(identity(), 1, "select id")]})

    lines = numbered_lines(text)
    assert lines[0] == (
        "Accepted 1 finding, of which the atlas held 0 already, and refused the findings below. The task is still open: it is done when you submit "
        "again, with the corrected findings, or with an empty list when none is left. Submit a finding that you "
        "cannot correct as a gap or in an open form. Attempts left: 2."
    )
    assert [line.split(":", 1)[0] for line in lines[1:]] == ["- findings.0.statement"]
    assert again == "Accepted 0 new claims and 1 finding that the atlas held already. Task done."
    assert len(records_by(tmp_path, orm.Claim, "atlas-extractor")) == 1


def test_reset_reports_its_counts(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a located project that tracks nothing.
    Act: call atlas_reset.
    Assert: it answers with zero counts and names the next tools.
    """
    base = {"project": locate_project(call_tool, tmp_path)}

    answer = call_tool("atlas_reset", base)

    assert answer == ("Deleted 0 tasks, 0 claims, 0 verdicts and 0 file summaries. Call atlas_map, then atlas_plan.")


def test_requeue_reports_its_count(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a located project that tracks nothing.
    Act: call atlas_requeue_failed for every failed task, then for one task id.
    Assert: both answer with a zero count and name the next steps.
    """
    base = {"project": locate_project(call_tool, tmp_path)}

    answers = [call_tool("atlas_requeue_failed", base), call_tool("atlas_requeue_failed", {**base, "tasks": [7]})]

    assert answers == ["Requeued 0 failed tasks. Call atlas_progress, then run workers for the open batches."] * 2


def test_an_argument_that_a_submit_tool_does_not_take_is_ignored_with_a_note_and_the_task_closes(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas with the shop catalog imported and the extract task of the view's SQL claimed.
    Act: submit good findings with an argument that the tool does not take and that holds no list and no object,
    then plan and claim the review, and submit its findings and its judgments, each with such an argument.
    Assert: no submission is refused; each result starts with the note on the argument that it ignored, before the
    line that says that the task is done; the extract task is done, so the review of its unit can be planned, and
    the review task is done after its judgments.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    declared_and_imported(tmp_path, tmp_path / "shop.jsonl", call_tool)
    extract = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    findings = [finding(identity(), 1, "select id"), finding(soft_delete_filter(), 3, "deleted_at is null")]

    extracted = call_tool(
        "atlas_submit_findings",
        {**base, "task_id": task_id_of(extract), "findings": findings, "connections": "crm"},
    )
    planned = call_tool("atlas_plan_reviews", base)
    review = call_tool(
        "atlas_claim_task", {**base, "kind": "review", "batch": "all", "agent": "atlas-verifier", "model": "opus"}
    )
    review_id = task_id_of(review)
    to_judge = call_tool(
        "atlas_submit_findings",
        {**base, "task_id": review_id, "findings": [finding(identity(), 1, "select id")], "notes": "none"},
    )
    filter_id = numbered_lines(to_judge)[2].split(":")[0]
    judged = call_tool(
        "atlas_submit_judgments",
        {
            **base,
            "task_id": review_id,
            "judgments": [{"outcome": "upheld", "claim": filter_id, "method": "stated"}],
            "comment": "done",
        },
    )

    assert extracted == (
        "note: connections is not an argument of atlas_submit_findings, so it was ignored.\n"
        "Accepted 2 new claims and 0 findings that the atlas held already. Task done."
    )
    assert planned == "Planned 1 review tasks."
    assert to_judge.startswith("note: notes is not an argument of atlas_submit_findings, so it was ignored.\n")
    assert judged == (
        "note: comment is not an argument of atlas_submit_judgments, so it was ignored.\nRecorded 1 verdicts. Task done."
    )


def test_a_call_that_fails_before_a_finding_is_read_costs_no_attempt(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with the shop catalog imported and the extract task of the view's SQL claimed.
    Act: submit the findings under a misnamed argument, without them, and as a text that is not a list, as many
    times as the task has attempts; then submit them as a JSON string.
    Assert: the misnamed call keeps the task open and names `findings`; the other failed calls are refused; no call
    costs an attempt; the JSON string is read as the list and closes the task.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    declared_and_imported(tmp_path, tmp_path / "shop.jsonl", call_tool)
    task = {
        **base,
        "task_id": task_id_of(
            call_tool(
                "atlas_claim_task",
                {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"},
            )
        ),
    }
    findings = [finding(identity(), 1, "select id"), finding(soft_delete_filter(), 3, "deleted_at is null")]

    misnamed = call_tool("atlas_submit_findings", {**task, "finding": findings})
    missing = refusal(call_tool, "atlas_submit_findings", task)
    not_a_list = refusal(call_tool, "atlas_submit_findings", {**task, "findings": "select id"})
    as_json = call_tool("atlas_submit_findings", {**task, "findings": json.dumps(findings)})

    assert misnamed.splitlines()[:2] == [
        "The task is still open, and this call used no attempt. Accepted 0 findings, of which the atlas held 0 already.",
        "note: finding is not an argument of atlas_submit_findings, so it was ignored: use findings.",
    ]
    assert missing.splitlines()[0] == "Refused:"
    assert not_a_list.splitlines()[0] == "Refused:"
    assert as_json == "Accepted 2 new claims and 0 findings that the atlas held already. Task done."


def test_a_person_submission_refuses_an_argument_that_it_does_not_take(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with the shop catalog imported.
    Act: record a person's verdicts with an argument that the tool does not take.
    Assert: the call is refused and names the argument.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    declared_and_imported(tmp_path, tmp_path / "shop.jsonl", call_tool)

    answer = refusal(
        call_tool,
        "atlas_record_verdicts",
        {
            **base,
            "judgments": [{"outcome": "upheld", "claim": "c-0000000000000000", "method": "stated"}],
            "person": "jane-doe",
            "comment": "looks right",
        },
    )

    assert answer.splitlines()[0] == "Refused:"
    assert answer.splitlines()[-1] == "- comment: Unexpected keyword argument"


def claimed_extract(tmp_path: Path, call_tool: ToolCaller) -> dict[str, object]:
    """The project and the task id of the claimed extract task of the shop view's SQL."""
    base = {"project": locate_project(call_tool, tmp_path)}
    declared_and_imported(tmp_path, tmp_path / "shop.jsonl", call_tool)
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    return {**base, "task_id": task_id_of(claimed)}


def task_record(directory: Path, task_id: object) -> orm.Task:
    """The stored task, as the ledger keeps it."""
    with Atlases() as atlases, Session(atlases.open(directory).writer) as session:
        task = session.get_one(orm.Task, task_id)
        session.expunge(task)
        return task


def test_an_ignored_argument_with_content_keeps_the_task_open(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with the shop catalog imported and the extract task of the view's SQL claimed.
    Act: submit an empty findings list with the findings as a JSON string under a misnamed argument, then one
    finding with a gap under an argument that the tool does not take, then a text in place of a finding, then the
    gap in findings.
    Assert: the first two calls keep the task open, keep the finding that parses in the stored task, and say so on
    their first line, then name the ignored argument and say what to submit; neither costs an attempt, so the
    refusal of the text leaves two of three; the last call closes the task and stores the kept finding and the gap.
    """
    task = claimed_extract(tmp_path, call_tool)
    findings = [finding(identity(), 1, "select id"), finding(soft_delete_filter(), 3, "deleted_at is null")]
    gap = finding(
        {
            "kind": "gap",
            "subject": dataset("shop", "crm", "active_customer"),
            "missing": "meaning",
            "cause": "not_parsed",
        },
        1,
        "select id",
    )

    misnamed = call_tool("atlas_submit_findings", {**task, "findings": [], "finding": json.dumps(findings)})
    with_gaps = call_tool("atlas_submit_findings", {**task, "findings": findings[:1], "gaps": [gap]})
    held = task_record(tmp_path, task["task_id"])
    refused = refusal(call_tool, "atlas_submit_findings", {**task, "findings": ["select id"]})
    closed = call_tool("atlas_submit_findings", {**task, "findings": [gap]})
    stored = [TypeAdapter(Claim).validate_json(line) for line in records_by(tmp_path, orm.Claim, "atlas-extractor")]

    assert misnamed.splitlines() == [
        "The task is still open, and this call used no attempt. Accepted 0 findings, of which the atlas held 0 already.",
        "note: finding is not an argument of atlas_submit_findings, so it was ignored: use findings.",
        "Submit the statements of the ignored argument in findings, or submit an empty findings list to end the task.",
    ]
    assert with_gaps.splitlines()[:2] == [
        "The task is still open, and this call used no attempt. Accepted 1 finding, of which the atlas held 0 already.",
        "note: gaps is not an argument of atlas_submit_findings, so it was ignored.",
    ]
    assert (held.state, held.attempts, len(held.accepted or [])) == ("claimed", 0, 1)
    assert "Attempts left: 2." in refused
    assert closed.endswith("Task done.")
    assert sorted(claim.statement.kind for claim in stored) == ["derivation", "gap"]


def test_a_refused_finding_beside_an_ignored_argument_uses_one_attempt(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with the shop catalog imported and the extract task of the view's SQL claimed.
    Act: submit a finding that is refused together with an ignored argument that holds content, three times.
    Assert: each call uses one attempt, so the third ends the task, failed, with no claim stored.
    """
    task = claimed_extract(tmp_path, call_tool)
    leased_at = task_record(tmp_path, task["task_id"]).leased_at

    answers = [
        refusal(call_tool, "atlas_submit_findings", {**task, "findings": ["select id"], "extra": [1]}) for _ in range(3)
    ]
    ended = task_record(tmp_path, task["task_id"])

    assert "Attempts left: 2." in answers[0]
    assert "Attempts left: 1." in answers[1]
    assert (ended.state, ended.attempts, ended.leased_at) == ("failed", 3, leased_at)
    assert records_by(tmp_path, orm.Claim, "atlas-extractor") == []


def test_findings_sent_again_are_kept_once(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with the shop catalog imported and the extract task of the view's SQL claimed.
    Act: submit the same finding with an ignored argument that holds content, four times, then end the task.
    Assert: the stored task keeps the finding once, the lease time stays as claimed, and the task stores one claim.
    """
    task = claimed_extract(tmp_path, call_tool)
    leased_at = task_record(tmp_path, task["task_id"]).leased_at
    good = [finding(identity(), 1, "select id")]

    for _ in range(4):
        call_tool("atlas_submit_findings", {**task, "findings": good, "extra": [1]})
    held = task_record(tmp_path, task["task_id"])
    closed = call_tool("atlas_submit_findings", {**task, "findings": []})

    assert (held.state, held.attempts, len(held.accepted or []), held.leased_at) == ("claimed", 0, 1, leased_at)
    assert closed.endswith("Task done.")
    assert len(records_by(tmp_path, orm.Claim, "atlas-extractor")) == 1


def test_a_worker_gets_the_problems_of_its_arguments_in_words(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with the shop catalog imported and the extract task of the view's SQL claimed.
    Act: submit a list of texts in place of findings, and record summaries under the misnamed argument `summary`.
    Assert: the finding gets a problem that says what a finding is; the summaries get a refusal in words that names
    `summaries`; no answer holds a message of the parsing library.
    """
    task = claimed_extract(tmp_path, call_tool)

    texts = refusal(call_tool, "atlas_submit_findings", {**task, "findings": ["select id"]})
    summaries = refusal(
        call_tool,
        "atlas_record_summaries",
        {"project": task["project"], "key": "codebase:etl", "summary": {"a.sql": "Loads orders."}},
    )

    assert (
        "- findings.0: must be a finding: an object with a statement, the first_line and last_line of the passage "
        "that states it, and the quote of those lines"
    ) in texts.splitlines()
    assert summaries.splitlines() == [
        "note: summary is not an argument of atlas_record_summaries, so it was ignored: use summaries.",
        "Refused:",
        "- summaries: required, and not given",
    ]
    assert all("Value error" not in text and "pydantic" not in text for text in (texts, summaries))


def test_each_kind_of_wrong_value_is_named_in_words(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an empty atlas.
    Act: record summaries given as a list, then summaries that are a number and an empty text.
    Assert: each refusal line is a bullet that joins the location to the problem with a colon, and names the kind
    of value that the argument takes.
    """
    project = locate_project(call_tool, tmp_path)

    listed = refusal(
        call_tool, "atlas_record_summaries", {"project": project, "key": "codebase:etl", "summaries": ["a.sql"]}
    )
    wrong_texts = refusal(
        call_tool,
        "atlas_record_summaries",
        {"project": project, "key": "codebase:etl", "summaries": {"a.sql": 3, "b.sql": ""}},
    )

    assert listed.splitlines() == ["Refused:", "- summaries: must be an object"]
    assert wrong_texts.splitlines() == [
        "Refused:",
        "- summaries.a.sql: must be a text",
        "- summaries.b.sql: must be a text that is not empty",
    ]
