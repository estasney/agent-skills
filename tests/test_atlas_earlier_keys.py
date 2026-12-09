from pathlib import Path

from pydantic import TypeAdapter
from sqlalchemy import create_engine

from agent_skills_mcp.atlas.base import StoredRecord
from agent_skills_mcp.atlas.claims import Claim, Report, Script
from agent_skills_mcp.atlas.index import add_records
from agent_skills_mcp.atlas.projects import add_project, project_of
from agent_skills_mcp.atlas.statements import AnyStatement, Statement
from tests.atlas_db import locate_project
from tests.atlas_payloads import Payload
from tests.conftest import ToolCaller, tool_caller
from tests.test_atlas_build_tools import declared_and_imported, finding, refusal, task_id_of
from tests.test_atlas_concept_names import declare_concept
from tests.test_atlas_db import rows_by_table, store_at
from tests.test_atlas_lookup_tools import recorded


def stored(payload: Payload) -> Claim:
    """A claim as an earlier version stored it: each key read as stored."""
    return Claim.record(
        TypeAdapter[AnyStatement](Statement).validate_python(payload, context=StoredRecord()),
        Report(kind="report", origin="the data team", content="stated in a meeting"),
        Script(kind="script", name="test"),
        recorded(),
    )


def earlier_store(data_dir: Path, *payloads: Payload) -> Path:
    """A store that the version before the table of earlier keys made, with a claim of each payload."""
    path = data_dir / "atlas.sqlite"
    project = project_of(data_dir)
    store_at(path, "0018", [], {})
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        add_project(connection, project, recorded())
        add_records(connection, project.id, [stored(payload) for payload in payloads])
    engine.dispose()
    return data_dir


def keys_of_kind(call_tool: ToolCaller, kind: str) -> list[str]:
    listed = call_tool("atlas_query", {"sql": "select key from thing where kind = :kind", "parameters": {"kind": kind}})
    return sorted(line.strip() for line in listed.splitlines() if line.strip().startswith(f"{kind}:"))


def declare(call_tool: ToolCaller, project: str, statements: list[Payload]) -> str:
    return call_tool(
        "atlas_declare",
        {
            "project": project,
            "statements": statements,
            "origin": "user",
            "content": "Stated by the owner.",
            "agent": "claude",
            "model": "opus",
        },
    )


def test_a_concept_key_that_kept_a_colon_is_read_as_stored_and_met_by_its_written_name(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a store that an earlier version filled with concept:revenue:-net, concept:revenue-net and
    concept:dataset:-amount.
    Act: list what is tracked, look up each printed key, declare 'Revenue: Net', and find 'Amount'.
    Assert: the list prints the stored keys, each printed key reads back to its own concept, the declaration meets
    the concept that kept ':' and makes no new concept, and the search finds the other concept without an error.
    """
    earlier_store(
        data_dir,
        {"kind": "concept", "ref": "concept:revenue:-net", "definition": "Revenue after returns."},
        {"kind": "concept", "ref": "concept:revenue-net", "definition": "Net revenue of the ledger."},
        {"kind": "concept", "ref": "concept:dataset:-amount", "definition": "The amount of a dataset."},
    )
    project = locate_project(call_tool, data_dir)

    tracked = call_tool("atlas_tracked", {"project": project})
    with_colon = call_tool("atlas_about", {"key": "concept:revenue:-net"})
    without_colon = call_tool("atlas_about", {"key": "concept:revenue-net"})
    declared = declare(call_tool, project, [{"kind": "concept", "ref": "concept:Revenue: Net"}])
    found = call_tool("atlas_find", {"text": "Amount"})

    assert "concept:revenue:-net: Revenue after returns." in tracked.splitlines()
    assert "Revenue after returns." in with_colon
    assert "Net revenue of the ledger." not in with_colon
    assert "Net revenue of the ledger." in without_colon
    assert declared == "Recorded 1 claims."
    assert keys_of_kind(call_tool, "concept") == [
        "concept:dataset:-amount",
        "concept:revenue-net",
        "concept:revenue:-net",
    ]
    assert "concept:dataset:-amount" in found


def test_a_system_and_a_codebase_keyed_by_an_earlier_slug_are_met_by_their_written_names(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a store that an earlier version filled with system:sales-db and codebase:my-repo, the keys that it made
    of 'Sales.DB' and 'My.Repo'.
    Act: track 'Sales.DB' and the repo 'My.Repo', map a connection to system:Sales.DB for the repo codebase:My.Repo,
    and look up system:Sales.DB.
    Assert: each means the earlier system and codebase, and no key of the new form is declared.
    """
    earlier_store(
        data_dir, {"kind": "system", "ref": "system:sales-db"}, {"kind": "codebase", "ref": "codebase:my-repo"}
    )
    project = locate_project(call_tool, data_dir)
    (data_dir / "repo").mkdir()

    tracked = call_tool("atlas_track_source", {"project": project, "name": "Sales.DB"})
    repo = call_tool("atlas_track_repo", {"project": project, "path": str(data_dir / "repo"), "name": "My.Repo"})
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
    assert "codebase:my-repo" in repo
    assert "connection DB in codebase:my-repo = dataset:sales-db/" in mapped.splitlines()
    assert about.startswith("declared system:sales-db")
    assert keys_of_kind(call_tool, "system") == ["system:sales-db"]
    assert keys_of_kind(call_tool, "codebase") == ["codebase:my-repo"]


def test_a_finding_meets_a_rule_keyed_by_an_earlier_slug(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a store that an earlier version filled with rule:ck-orders-amount, the key that it made of
    'CK_Orders.Amount', and an extract task.
    Act: submit a finding that writes the rule as rule:CK_Orders.Amount.
    Assert: the finding is accepted and means the earlier rule.
    """
    earlier_store(data_dir, {"kind": "rule", "ref": "rule:ck-orders-amount", "description": "An amount is positive."})
    declared_and_imported(data_dir, data_dir / "shop.jsonl", call_tool)
    project = locate_project(call_tool, data_dir)
    claimed = call_tool(
        "atlas_claim_task",
        {"project": project, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"},
    )
    rule: Payload = {"kind": "rule", "ref": "rule:CK_Orders.Amount", "description": "Only rows not deleted count."}

    submitted = call_tool(
        "atlas_submit_findings",
        {"project": project, "task_id": task_id_of(claimed), "findings": [finding(rule, 3, "deleted_at is null")]},
    )

    assert submitted.startswith("Accepted 1 new claim")
    assert keys_of_kind(call_tool, "rule") == ["rule:ck-orders-amount"]


def test_without_earlier_keys_a_name_takes_its_key_form_whatever_the_store_holds(tmp_path: Path) -> None:
    """
    Arrange: two stores that the current version made.
    Act: declare the rules 'C++' and 'C' in one order in the first store and in the other order in the second, and
    the systems 'Sales DB' and 'Sales.DB' in one call in the first store and in two calls in the second.
    Assert: both stores hold the same keys, each the key form of its written name.
    """
    stores = [tmp_path / "one", tmp_path / "two"]
    for directory in stores:
        directory.mkdir()
        (directory / "settings.yaml").write_text("vexicon: false\n")
    first, second = (tool_caller(directory) for directory in stores)
    plus: Payload = {"kind": "rule", "ref": "rule:C++", "description": "The language with classes."}
    plain: Payload = {"kind": "rule", "ref": "rule:C", "description": "The language without classes."}
    spaced: Payload = {"kind": "system", "ref": "system:Sales DB"}
    dotted: Payload = {"kind": "system", "ref": "system:Sales.DB"}
    project = locate_project(first, stores[0])
    declare(first, project, [plus])
    declare(first, project, [plain])
    declare(first, project, [spaced, dotted])
    project = locate_project(second, stores[1])
    declare(second, project, [plain])
    declare(second, project, [plus])
    declare(second, project, [spaced])
    declare(second, project, [dotted])

    keys = [[*keys_of_kind(caller, "rule"), *keys_of_kind(caller, "system")] for caller in (first, second)]

    assert keys == [["rule:c", "rule:c++", "system:sales-db", "system:sales.db"]] * 2


def test_two_runs_on_one_earlier_store_give_equal_stores(tmp_path: Path) -> None:
    """
    Arrange: two copies of a store that an earlier version filled with system:sales-db and rule:c.
    Act: run the same declarations on each, in the same order.
    Assert: both stores hold the same rules and systems, by key, kind, container and name, and the written names
    mean the earlier elements.
    """
    stores = [tmp_path / "one", tmp_path / "two"]
    for directory in stores:
        directory.mkdir()
        (directory / "settings.yaml").write_text("vexicon: false\n")
        earlier_store(
            directory,
            {"kind": "system", "ref": "system:sales-db"},
            {"kind": "rule", "ref": "rule:c", "description": "The language without classes."},
        )
    callers = [tool_caller(directory) for directory in stores]
    for caller, directory in zip(callers, stores, strict=True):
        project = locate_project(caller, directory)
        declare(caller, project, [{"kind": "system", "ref": "system:Sales.DB"}])
        declare(caller, project, [{"kind": "rule", "ref": "rule:C++", "description": "The language with classes."}])

    things = [
        [row[:4] for row in rows_by_table(directory / "atlas.sqlite")["thing"] if row[1] in ("rule", "system")]
        for directory in stores
    ]
    keys = [[*keys_of_kind(caller, "rule"), *keys_of_kind(caller, "system")] for caller in callers]

    assert things[0] == things[1]
    assert keys == [["rule:c", "system:sales-db"]] * 2


def test_a_store_that_the_current_version_makes_holds_no_earlier_key(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an empty data directory.
    Act: declare a system through the tools.
    Assert: the table of earlier keys stays empty.
    """
    declare_concept(call_tool, locate_project(call_tool, data_dir), {"kind": "system", "ref": "system:sales-db"})

    assert rows_by_table(data_dir / "atlas.sqlite")["earlier_key"] == []


def test_a_system_that_is_part_of_its_earlier_key_is_refused_in_words(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a store that an earlier version filled with system:sales-db, the key that it made of 'Sales.DB'.
    Act: track 'Sales.DB' as part of 'sales db', and declare system:Sales.DB as part of system:Sales DB.
    Assert: both names mean the one earlier system, so both are refused in words, without a message of the parsing
    library.
    """
    earlier_store(data_dir, {"kind": "system", "ref": "system:sales-db"})
    project = locate_project(call_tool, data_dir)

    tracked = refusal(call_tool, "atlas_track_source", {"project": project, "name": "Sales.DB", "part_of": "sales db"})
    declared = refusal(
        call_tool,
        "atlas_declare",
        {
            "project": project,
            "statements": [{"kind": "system", "ref": "system:Sales.DB", "part_of": "system:Sales DB"}],
            "origin": "user",
            "content": "Stated by the owner.",
            "agent": "claude",
            "model": "opus",
        },
    )

    assert "a system cannot be part of itself" in tracked
    assert "a system cannot be part of itself" in declared
    assert all("Value error" not in text and "errors.pydantic.dev" not in text for text in (tracked, declared))
