from pathlib import Path

from pydantic import TypeAdapter

from agent_skills_mcp.atlas.base import StoredRecord
from agent_skills_mcp.atlas.claims import Claim, Report, Script
from agent_skills_mcp.atlas.statements import AnyStatement, Statement
from tests.atlas_db import fill, locate_project
from tests.atlas_payloads import Payload
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import declared_and_imported, finding, task_id_of
from tests.test_atlas_concept_names import declare_concept
from tests.test_atlas_lookup_tools import recorded


def stored(payload: Payload) -> Claim:
    """A claim as an earlier version stored it: each key read as stored."""
    return Claim.record(
        TypeAdapter[AnyStatement](Statement).validate_python(payload, context=StoredRecord()),
        Report(kind="report", origin="the data team", content="stated in a meeting"),
        Script(kind="script", name="test"),
        recorded(),
    )


def keys_of_kind(call_tool: ToolCaller, kind: str) -> list[str]:
    listed = call_tool("atlas_query", {"sql": "select key from thing where kind = :kind", "parameters": {"kind": kind}})
    return sorted(line.strip() for line in listed.splitlines() if line.strip().startswith(f"{kind}:"))


def test_a_concept_key_that_kept_a_colon_is_read_as_stored_and_met_by_its_written_name(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas that an earlier version filled with concept:revenue:-net and concept:dataset:-amount.
    Act: list what is tracked, look up the printed key, declare 'Revenue: Net', and find 'Amount'.
    Assert: the list prints the stored key, the lookup shows it, the declaration meets it and makes no second
    concept, and the search finds the other concept without an error.
    """
    fill(
        data_dir,
        claims=[
            stored({"kind": "concept", "ref": "concept:revenue:-net", "definition": "Revenue after returns."}),
            stored({"kind": "concept", "ref": "concept:dataset:-amount", "definition": "The amount of a dataset."}),
        ],
    )
    project = locate_project(call_tool, data_dir)

    tracked = call_tool("atlas_tracked", {"project": project})
    about = call_tool("atlas_about", {"key": "concept:revenue:-net"})
    declared = declare_concept(call_tool, project, {"kind": "concept", "ref": "concept:Revenue: Net"})
    found = call_tool("atlas_find", {"text": "Amount"})

    assert "concept:revenue:-net: Revenue after returns." in tracked.splitlines()
    assert "Revenue after returns." in about
    assert declared == "Recorded 1 claims."
    assert keys_of_kind(call_tool, "concept") == ["concept:dataset:-amount", "concept:revenue:-net"]
    assert "concept:dataset:-amount" in found


def test_a_system_and_a_codebase_keyed_by_an_earlier_slug_are_met_by_their_written_names(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas that declares system:sales-db and tracks the repo codebase:my-repo, the keys that an
    earlier version made of 'Sales.DB' and 'My.Repo'.
    Act: track 'Sales.DB', map a connection to system:Sales.DB for the repo codebase:My.Repo, and look up
    system:Sales.DB.
    Assert: each means the declared system and codebase, and no key of the new form is declared.
    """
    project = locate_project(call_tool, tmp_path)
    declare_concept(call_tool, project, {"kind": "system", "ref": "system:sales-db"})
    (tmp_path / "repo").mkdir()
    call_tool("atlas_track_repo", {"project": project, "path": str(tmp_path / "repo"), "name": "my-repo"})

    tracked = call_tool("atlas_track_source", {"project": project, "name": "Sales.DB"})
    mapped = call_tool(
        "atlas_map_connections",
        {
            "project": project,
            "repo": "codebase:My.Repo",
            "connections": [{"identifier": "DB", "system": "system:Sales.DB"}],
        },
    )
    about = call_tool("atlas_about", {"key": "system:Sales.DB"})

    assert tracked.startswith("Tracked system:sales-db")
    assert "connection DB in codebase:my-repo = dataset:sales-db/" in mapped.splitlines()
    assert about.startswith("declared system:sales-db")
    assert keys_of_kind(call_tool, "system") == ["system:sales-db"]
    assert keys_of_kind(call_tool, "codebase") == ["codebase:my-repo"]


def test_a_finding_meets_a_rule_keyed_by_an_earlier_slug(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas that declares rule:ck-orders-amount, the key that an earlier version made of
    'CK_Orders.Amount', and an extract task.
    Act: submit a finding that writes the rule as rule:CK_Orders.Amount.
    Assert: the finding is accepted and means the declared rule.
    """
    declared_and_imported(tmp_path, tmp_path / "shop.jsonl", call_tool)
    project = locate_project(call_tool, tmp_path)
    call_tool(
        "atlas_declare",
        {
            "project": project,
            "statements": [{"kind": "rule", "ref": "rule:ck-orders-amount", "description": "An amount is positive."}],
            "origin": "user",
            "content": "An amount is positive.",
            "agent": "claude",
            "model": "opus",
        },
    )
    claimed = call_tool(
        "atlas_claim_task",
        {"project": project, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"},
    )
    rule: Payload = {"kind": "rule", "ref": "rule:CK_Orders.Amount", "description": "Only rows not deleted count."}

    submitted = call_tool(
        "atlas_submit_findings",
        {"project": project, "task_id": task_id_of(claimed), "findings": [finding(rule, 3, "deleted_at is null")]},
    )

    assert submitted.startswith("Accepted 1 claims")
    assert keys_of_kind(call_tool, "rule") == ["rule:ck-orders-amount"]
