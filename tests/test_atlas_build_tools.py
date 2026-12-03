import json
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from pydantic import TypeAdapter

from agent_skills_mcp.atlas.claims import Claim, Rejected, Upheld, Verdict
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings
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


def jsonl(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def test_build_flow(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an empty atlas directory, a rows file of the system shop with a view, and one SQL file of a codebase.
    Act: declare, import, add the source, extract the view's SQL (first a submission that does not parse), plan
    reviews, review with one claim not reproduced, judge it, and read progress.
    Assert: each tool answers in short text, the refused submission names its problem and costs an attempt, and
    the record files hold the claims and verdicts of each producer.
    """
    atlas = tmp_path / "atlas"
    rows = tmp_path / "shop.jsonl"
    rows.write_text(shop_rows(), encoding="utf-8")
    root = tmp_path / "etl"
    root.mkdir()
    (root / "load.sql").write_text("insert into dw.customer select * from crm.active_customer\n", encoding="utf-8")
    base = {"atlas_dir": str(atlas)}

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
    extract = call_tool("atlas_claim_task", {**base, "kind": "extract", "agent": "atlas-extractor", "model": "haiku"})
    unparsed = refusal(
        call_tool,
        "atlas_submit_findings",
        {**base, "task_id": 1, "findings": [finding({**identity(), "transformation": "copy"}, 1, "select id")]},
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
    review = call_tool("atlas_claim_task", {**base, "kind": "review", "agent": "atlas-verifier", "model": "opus"})
    to_judge = call_tool(
        "atlas_submit_findings", {**base, "task_id": 3, "findings": [finding(identity(), 1, "select id")]}
    )
    filter_id = to_judge.splitlines()[1].split(":")[0]
    judged = call_tool(
        "atlas_submit_judgments",
        {**base, "task_id": 3, "judgments": [{"outcome": "upheld", "claim": filter_id, "method": "stated"}]},
    )
    progress = call_tool("atlas_progress", base)

    assert declared == "Recorded 2 claims."
    assert imported == "Imported 5 new claims and 1 definitions. Planned 1 extract tasks."
    assert added == "Read 1 files and skipped 0 that are not text. Planned 1 extract tasks."
    assert extract == (
        "task 1: catalog/shop/definitions/dataset/crm/active_customer.sql\n"
        "1: select id\n"
        "2: from crm.customer\n"
        "3: where deleted_at is null\n"
        "declared: codebase:etl system:shop"
    )
    assert unparsed.splitlines() == [
        "Refused. Correct each problem and submit again. Attempts left: 2.",
        "- findings.0.statement.derivation.transformation: Input should be 'identity', 'transformation', "
        "'aggregation', 'join', 'group_by', 'filter', 'sort', 'window' or 'conditional'",
    ]
    assert accepted == "Accepted 2 claims. Task done."
    assert planned == "Planned 1 review tasks."
    assert review.startswith("task 3: catalog/shop/definitions/dataset/crm/active_customer.sql\n1: select id\n")
    assert to_judge.splitlines() == [
        "Upheld 1 claims and added 0. Judge each claim below:",
        f"{filter_id}: dataset:shop/crm/active_customer <- field:shop/crm/customer/deleted_at (filter) | "
        "L3-L3 'deleted_at is null'",
    ]
    assert judged == "Recorded 1 verdicts. Task done."
    assert progress.splitlines() == [
        "extract: done 1, pending 1",
        "review: done 1",
        "claims: unverified 7, upheld 2, rejected 0, contested 0, stale 0",
    ]
    assert len(jsonl(atlas / "claims/claude.jsonl")) == 2
    assert len(jsonl(atlas / "claims/catalog-shop.jsonl")) == 5
    extracted = [TypeAdapter(Claim).validate_json(line) for line in jsonl(atlas / "claims/atlas-extractor.jsonl")]
    assert [claim.producer.name for claim in extracted] == ["atlas-extractor", "atlas-extractor"]
    verdicts = [
        TypeAdapter[Upheld | Rejected](Verdict).validate_json(line)
        for line in jsonl(atlas / "verdicts/atlas-verifier.jsonl")
    ]
    assert [(verdict.outcome, verdict.claim) for verdict in verdicts] == [
        ("upheld", extracted[0].id),
        ("upheld", filter_id),
    ]
    assert not (atlas / "claims/atlas-verifier.jsonl").read_text(encoding="utf-8")


def test_unparsed_submission_without_a_task_lists_its_problems(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an empty atlas directory.
    Act: submit findings that are not a list, for a task id that is not a number.
    Assert: the answer lists both problems, one line each, without the input or a link.
    """
    text = refusal(
        call_tool, "atlas_submit_findings", {"atlas_dir": str(tmp_path), "task_id": "first", "findings": "none"}
    )

    assert text.splitlines() == [
        "Refused:",
        "- task_id: Input should be a valid integer, unable to parse string as an integer",
        "- findings: Input should be a valid list",
    ]


def test_unparsed_submission_for_an_unknown_task_says_so(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an empty atlas directory.
    Act: submit judgments that do not parse for a task the ledger does not hold.
    Assert: the answer names the missing task.
    """
    text = refusal(
        call_tool,
        "atlas_submit_judgments",
        {"atlas_dir": str(tmp_path), "task_id": 7, "judgments": [{"outcome": "maybe"}]},
    )

    assert text == "No task 7."


def test_claim_says_when_no_task_remains(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an empty atlas directory.
    Act: claim an extract task.
    Assert: the answer says that none remains.
    """
    text = call_tool(
        "atlas_claim_task",
        {"atlas_dir": str(tmp_path), "kind": "extract", "agent": "atlas-extractor", "model": "haiku"},
    )

    assert text == "No extract task remains."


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
    assert '"source_unavailable"' in findings
    assert '"wrong_detail"' in json.dumps(listed["atlas_submit_judgments"])
