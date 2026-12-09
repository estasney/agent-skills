from pathlib import Path

from sqlalchemy import select

from agent_skills_mcp.atlas import orm
from tests.atlas_db import Atlases, locate_project, plan_all
from tests.conftest import ToolCaller
from tests.test_atlas_track_tools import extract_states, refusal, write_files

SQL = "insert into sales.orders\nselect id from staging.orders;\n"


def claim_states(root: Path) -> dict[str, str | None]:
    """The state of the process and of the dataset claim, by kind."""
    chosen = select(orm.Claim.kind, orm.Claim.state).where(orm.Claim.kind.in_(["process", "dataset"]))
    with Atlases() as atlases, atlases.open(root).reader.connect() as connection:
        return dict(connection.execute(chosen).all())


def extract_orders(call_tool: ToolCaller, base: dict[str, str]) -> tuple[str, str]:
    """Claim the extract task of the SQL file and submit its process and its target table, naming no connection."""
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    findings = [
        {
            "statement": {
                "kind": "process",
                "ref": {"kind": "process", "home": "codebase:etl", "path": ["orders.sql"]},
            },
            "first_line": 1,
            "last_line": 2,
            "quote": "insert into sales.orders",
        },
        {
            "statement": {"kind": "dataset", "ref": {"kind": "dataset", "system": "shop", "path": ["sales", "orders"]}},
            "first_line": 1,
            "last_line": 1,
            "quote": "insert into sales.orders",
        },
    ]
    submitted = call_tool(
        "atlas_submit_findings",
        {**base, "task_id": int(claimed.removeprefix("task ").split(":", 1)[0]), "findings": findings},
    )
    return claimed, submitted


def test_a_statement_that_names_no_connection_rests_on_the_system_of_its_repo(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a tracked repo of one SQL file, which names no connection, and two tracked systems.
    Act: state the system of the repo, extract the file, then state another system for the repo, and list the map.
    Assert: the claimed task shows the system of the repo; after the change the table claim leaves force, the
    process claim, which is not about the system, stays in force, and the unit waits to be extracted again.
    """
    root = write_files(tmp_path / "etl", {"orders.sql": SQL})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": ["orders.sql"]})
    call_tool("atlas_track_source", {**base, "name": "shop"})
    call_tool("atlas_track_source", {**base, "name": "lake"})
    call_tool("atlas_map_connections", {**base, "repo": "codebase:etl", "connections": [{"system": "system:shop"}]})
    call_tool("atlas_read_tracked", base)
    plan_all(call_tool, base)

    claimed, submitted = extract_orders(call_tool, base)
    before = claim_states(tmp_path)
    changed = call_tool(
        "atlas_map_connections", {**base, "repo": "codebase:etl", "connections": [{"system": "system:lake"}]}
    )
    after = claim_states(tmp_path)

    assert (
        "system of the repo, which each statement that names no connection runs on, as the start of the key of each "
        "dataset it reaches: dataset:shop/"
    ) in claimed.splitlines()
    assert "refused" not in submitted
    assert before == {"process": "unverified", "dataset": "unverified"}
    assert after == {"process": "unverified", "dataset": "stale"}
    assert "system of a unit that names no connection in codebase:etl = dataset:lake/" in changed.splitlines()
    assert set(extract_states(tmp_path).values()) == {"pending"}


def test_the_system_of_a_repo_needs_the_repo_and_can_be_forgotten(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked repo and a tracked system.
    Act: map a connection without an identifier and without a repo; map it with the repo; then forget it.
    Assert: the first is refused, the second is listed, and the forget leaves no connection.
    """
    root = write_files(tmp_path / "etl", {"orders.sql": SQL})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": ["orders.sql"]})
    call_tool("atlas_track_source", {**base, "name": "shop"})
    entry = {"connections": [{"system": "system:shop"}]}

    refused = refusal(call_tool, "atlas_map_connections", {**base, **entry})
    mapped = call_tool("atlas_map_connections", {**base, "repo": "codebase:etl", **entry})
    forgotten = call_tool("atlas_map_connections", {**base, "repo": "codebase:etl", "forget_repo_system": True})

    assert "give the repo" in refused
    assert mapped.splitlines() == ["system of a unit that names no connection in codebase:etl = dataset:shop/"]
    assert forgotten.splitlines() == ["Forgot 1 connections.", "No connection is mapped."]
