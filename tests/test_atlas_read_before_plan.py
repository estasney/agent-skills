from pathlib import Path

from tests.atlas_db import locate_project, plan_all, whole_documents
from tests.test_atlas_track_tools import ToolCaller, refusal, shop_rows, write_files


def test_map_and_plan_refuse_until_the_tracked_sources_are_read(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a repo with two chosen files, a repo without chosen files and a source with a rows file, none read.
    Act: list the map and plan; read the tracked things, choose the files of the second repo and read it; plan.
    Assert: map and plan are refused and name each unread thing and atlas_read_tracked; after the reads the plan
    covers both files of the first repo.
    """
    etl = write_files(tmp_path / "etl", {"a.sql": "select 1\n", "b.sql": "select 2\n"})
    notes = write_files(tmp_path / "notes", {"c.sql": "select 3\n"})
    rows = tmp_path / "shop.jsonl"
    rows.write_text(shop_rows(), encoding="utf-8")
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(etl), "files": ["a.sql", "b.sql"]})
    call_tool("atlas_track_repo", {**base, "path": str(notes)})
    call_tool("atlas_track_source", {**base, "name": "shop", "catalog_path": str(rows)})
    slices = [{"document": "codebase:etl/a.sql", "first_line": 1, "last_line": 1}]
    expected = [
        "Refused:",
        "- codebase:etl: 2 new and 0 changed files are not read. Call atlas_read_tracked.",
        "- codebase:notes: its files are not chosen. Choose them, then call atlas_read_tracked.",
        f"- system:shop: its rows file {rows} is not imported. Call atlas_read_tracked.",
    ]

    mapped = refusal(call_tool, "atlas_map", base)
    planned = refusal(call_tool, "atlas_plan", {**base, "batches": [{"name": "early", "slices": slices}]})
    call_tool("atlas_read_tracked", base)
    call_tool("atlas_track_repo", {**base, "path": str(notes), "files": ["c.sql"]})
    call_tool("atlas_read_tracked", {**base, "keys": ["codebase:notes"]})
    after = plan_all(call_tool, base)

    assert mapped.splitlines() == expected
    assert planned.splitlines() == expected
    assert after == "Planned 3 extract tasks in 1 batches."


def test_plan_refuses_a_file_changed_since_the_read(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a repo with one chosen file, read, then the file changed.
    Act: plan.
    Assert: refused, naming one changed file and atlas_read_tracked.
    """
    etl = write_files(tmp_path / "etl", {"a.sql": "select 1\n"})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(etl), "files": ["a.sql"]})
    call_tool("atlas_read_tracked", base)
    slices = whole_documents(call_tool("atlas_map", base))
    write_files(etl, {"a.sql": "select 2\nfrom t\n"})

    planned = refusal(call_tool, "atlas_plan", {**base, "batches": [{"name": "all", "slices": slices}]})

    assert planned.splitlines() == [
        "Refused:",
        "- codebase:etl: 0 new and 1 changed files are not read. Call atlas_read_tracked.",
    ]
