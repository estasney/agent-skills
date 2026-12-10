import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import func, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.settings import AtlasSettings
from tests.atlas_db import Atlases, fill
from tests.atlas_payloads import field, process, system
from tests.conftest import ToolCaller, tool_caller
from tests.test_atlas_acceptance import run_without_guidance
from tests.test_atlas_export import read_in, shop
from tests.test_atlas_lookup_tools import call_with_settings
from tests.test_atlas_report import typed
from tests.test_atlas_track_tools import write_files


def headers() -> list[str]:
    """The header line of each part of the report, in the order of the parts."""
    return [
        "what the build did:",
        "what was not read:",
        "concepts:",
        "conflicts:",
        "statements without a system:",
        "gaps:",
        "setup questions:",
        "export:",
    ]


def parts_of(report: str) -> dict[str, list[str]]:
    """The lines of each part of the report, by its header, in the order of the report."""
    parts: dict[str, list[str]] = {}
    current: list[str] = []
    for line in report.splitlines():
        if line in headers():
            current = parts.setdefault(line, [])
            continue
        current.append(line)
    return parts


@dataclass(frozen=True)
class BuiltStore:
    """The data folder of the fixed run of the acceptance tests, and its project."""

    data_dir: Path
    project: str


@pytest.fixture(scope="module")
def built_store(tmp_path_factory: pytest.TempPathFactory) -> BuiltStore:
    fixed = run_without_guidance(tmp_path_factory.mktemp("built-store"))
    return BuiltStore(fixed.data_dir, fixed.project)


def copy_of(store: BuiltStore, root: Path) -> tuple[ToolCaller, dict[str, object]]:
    """A copy of the data folder, its tool caller and the arguments that name its project."""
    data_dir = root / "data"
    shutil.copytree(store.data_dir, data_dir)
    return tool_caller(data_dir), {"project": store.project}


def build_count(data_dir: Path) -> int:
    with Atlases() as atlases, atlases.open(data_dir).writer.connect() as connection:
        return connection.execute(select(func.count()).select_from(orm.Build)).scalar_one()


def declare_concept(call_tool: ToolCaller, base: dict[str, object], name: str) -> None:
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [{"kind": "concept", "ref": f"concept:{name}", "definition": f"A {name}."}],
            "origin": "user",
            "content": f"A {name}.",
            "agent": "Claude",
            "model": "opus",
        },
    )


def test_the_report_of_the_fixed_run_has_each_part_with_something_to_say_in_order(
    built_store: BuiltStore, tmp_path: Path
) -> None:
    """
    Arrange: a copy of the store of the fixed run of the acceptance tests, which has no conflict.
    Act: ask for the report of the build.
    Assert: the parts are in the order of the report, without the part of conflicts; the first part gives the task
    counts and the claims of the window; the concepts of the run are new; the system of the repo, which has no
    scope, is no question, so the part of statements without a system is left out.
    """
    call_tool, base = copy_of(built_store, tmp_path)

    parts = parts_of(call_tool("atlas_build_report", base))

    assert list(parts) == [
        header for header in headers() if header not in ("conflicts:", "statements without a system:")
    ]
    assert parts["what the build did:"][0].startswith("extract: done ")
    assert re.fullmatch(
        r"this build, from the first claim to \S+: \d+ claims recorded; 0 claims recorded before it stale or "
        r"rejected now",
        parts["what the build did:"][-1],
    )
    assert parts["what was not read:"][0].startswith("read ")
    assert "  concept:customer" in parts["concepts:"]


def test_a_second_call_without_a_change_gives_the_same_text_and_writes_no_build(
    built_store: BuiltStore, tmp_path: Path
) -> None:
    """
    Arrange: a copy of the store of the fixed run, and one report of its build.
    Act: ask for the report again.
    Assert: the text is the same, and the store holds one build.
    """
    call_tool, base = copy_of(built_store, tmp_path)
    first = call_tool("atlas_build_report", base)

    second = call_tool("atlas_build_report", base)

    assert second == first
    assert build_count(tmp_path / "data") == 1


def test_a_claim_after_the_build_starts_a_new_build_that_counts_it(built_store: BuiltStore, tmp_path: Path) -> None:
    """
    Arrange: a copy of the store of the fixed run, one report of its build, then one concept that the user declares.
    Act: ask for the report again.
    Assert: the store holds two builds; the window of the second starts at the end of the first and counts the one
    claim.
    """
    call_tool, base = copy_of(built_store, tmp_path)
    first = parts_of(call_tool("atlas_build_report", base))
    until = re.findall(r" to (\S+): ", first["what the build did:"][-1])[0]
    declare_concept(call_tool, base, "refund")

    second = parts_of(call_tool("atlas_build_report", base))

    assert build_count(tmp_path / "data") == 2
    assert re.fullmatch(
        rf"this build, from {re.escape(until)} to \S+: 1 claim recorded; 0 claims recorded before it stale or "
        r"rejected now",
        second["what the build did:"][-1],
    )


def test_only_a_concept_declared_in_the_window_is_new(built_store: BuiltStore, tmp_path: Path) -> None:
    """
    Arrange: a copy of the store of the fixed run, one report of its build, then one concept that the user declares.
    Act: ask for the report again.
    Assert: the new concept is the one new concept of the second build; a concept of the first build is not new.
    """
    call_tool, base = copy_of(built_store, tmp_path)
    first = parts_of(call_tool("atlas_build_report", base))
    declare_concept(call_tool, base, "refund")

    second = parts_of(call_tool("atlas_build_report", base))

    assert "  concept:customer" in first["concepts:"]
    assert second["concepts:"][:2] == ["1 new concept:", "  concept:refund"]
    assert "  concept:customer" not in second["concepts:"]
    assert second["concepts:"][2:] == [
        "terms without a dataset or field. The user can merge one into another concept or give it a definition:",
        "  concept:refund",
    ]


def test_the_part_of_conflicts_has_the_count_line_of_the_conflict_report_and_five_questions(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with two data types for each of six fields, and a tracked source.
    Act: ask for the report of the build and for the conflict report.
    Assert: the part of conflicts starts with the count line of the conflict report, holds five questions with
    their selected values, and ends with the sentence that the conflict report lists all of them.
    """
    names = ["a", "b", "c", "d", "e", "f"]
    fill(
        data_dir,
        [
            *shop(),
            *(
                claim
                for name in names
                for claim in (
                    typed(field("crm", "public", "customer", name), "text", "etl/copy.py", minutes=-5),
                    typed(field("crm", "public", "customer", name), "varchar(80)", "docs/tables.md"),
                )
            ),
        ],
    )
    base = {"project": "shop-0000"}
    call_tool("atlas_track_source", {**base, "name": "crm"})

    conflicts = parts_of(call_tool("atlas_build_report", base))["conflicts:"]
    report = call_tool("atlas_report", base).splitlines()

    assert conflicts[0] == report[0]
    assert report[0].startswith("conflicts: 6 without a decision of a person")
    assert len([line for line in conflicts if line.startswith("  selected: ")]) == 5
    assert conflicts[-1] == "atlas_report lists all of them, each with every value."


def test_a_tracked_system_without_a_database_product_gives_a_setup_question(
    built_store: BuiltStore, tmp_path: Path
) -> None:
    """
    Arrange: a copy of the store of the fixed run, whose tracked relational system has no product.
    Act: ask for the report; then state the product of the system as the user, and ask again.
    Assert: the first report asks which database product the system is; the second has no setup question.
    """
    call_tool, base = copy_of(built_store, tmp_path)

    before = parts_of(call_tool("atlas_build_report", base))
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [
                {
                    "kind": "system_kind",
                    "subject": system("shopdb"),
                    "system_kind": "relational_database",
                    "product": "PostgreSQL",
                }
            ],
            "origin": "user",
            "content": "The shop database is PostgreSQL.",
            "agent": "Claude",
            "model": "opus",
        },
    )
    after = parts_of(call_tool("atlas_build_report", base))

    assert before["setup questions:"] == ["1. Which database product is system:shopdb?"]
    assert "setup questions:" not in after


def test_the_part_of_the_export_names_a_file_that_exists(built_store: BuiltStore, tmp_path: Path) -> None:
    """
    Arrange: a copy of the store of the fixed run, without an archive.
    Act: ask for the report.
    Assert: the part of the export names the archive beside the store, which exists, and its counts.
    """
    call_tool, base = copy_of(built_store, tmp_path)
    archive = tmp_path / "data" / f"{built_store.project}-atlas-export.zip"
    archive.unlink(missing_ok=True)

    export = parts_of(call_tool("atlas_build_report", base))["export:"]

    assert export[0].startswith(f"wrote {archive}: Apache Atlas ")
    assert archive.is_file()


def test_a_project_that_tracks_nothing_gets_the_answer_of_the_conflict_report(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a store that holds the shop for a project that tracks nothing.
    Act: ask for the report of the build and for the conflict report.
    Assert: the two answers are equal, and the store holds no build.
    """
    fill(data_dir, shop())
    base = {"project": "shop-0000"}

    answer = call_tool("atlas_build_report", base)

    assert answer == call_tool("atlas_report", base)
    assert build_count(data_dir) == 0


def test_a_new_project_gets_the_answer_of_the_conflict_report(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a store with one new project, which tracks nothing.
    Act: ask for the report of the build and for the conflict report.
    Assert: the two answers are equal, and the store holds no build.
    """
    base = {"project": call_tool("atlas_locate", {"working_dir": str(data_dir)})}

    answer = call_tool("atlas_build_report", base)

    assert answer == call_tool("atlas_report", base)
    assert build_count(data_dir) == 0


def test_a_pair_that_the_matcher_judged_the_same_in_the_window_is_in_the_part_of_concepts(
    built_store: BuiltStore, tmp_path: Path
) -> None:
    """
    Arrange: a copy of the store of the fixed run, one report of its build, then two concepts that the user
    declares and a judgment of the matcher that they are the same.
    Act: ask for the report again.
    Assert: the part of concepts names the pair.
    """
    call_tool, base = copy_of(built_store, tmp_path)
    call_tool("atlas_build_report", base)
    declare_concept(call_tool, base, "refund")
    declare_concept(call_tool, base, "repayment")
    call_tool(
        "atlas_submit_matches",
        {
            **base,
            "judgments": [
                {"subject": "concept:refund", "other": "concept:repayment", "answer": "same", "reason": "One thing."}
            ],
            "agent": "atlas-matcher",
            "model": "haiku",
        },
    )

    concepts = parts_of(call_tool("atlas_build_report", base))["concepts:"]

    assert concepts[concepts.index("judged the same by the matcher:") + 1] == "  concept:refund and concept:repayment"


def test_the_part_of_what_was_not_read_cuts_a_long_list_and_names_a_missing_rows_file(
    data_dir: Path, call_tool: ToolCaller, tmp_path: Path
) -> None:
    """
    Arrange: a repo of twelve files of which one is chosen, and a tracked source whose rows file is not there, both
    read.
    Act: ask for the report of the build.
    Assert: the part of what was not read gives the counts, ten parts that were not read, a line with the count of
    the others and the tool that lists them all, and the missing rows file with its path.
    """
    files = {f"file_{number:02}.sql": "select 1;\n" for number in range(12)}
    repo = write_files(tmp_path / "repo", files)
    rows_file = tmp_path / "rows.jsonl"
    base = {"project": call_tool("atlas_locate", {"working_dir": str(tmp_path)})}
    call_tool("atlas_track_repo", {**base, "path": str(repo), "files": ["file_00.sql"]})
    call_tool("atlas_track_source", {**base, "name": "erp", "catalog_path": str(rows_file)})
    call_tool("atlas_read_tracked", base)

    unread = parts_of(call_tool("atlas_build_report", base))["what was not read:"]

    assert unread[0] == "read 1, skipped 11, failed 1"
    assert len([line for line in unread if line.startswith(("  skipped ", "  failed "))]) == 10
    assert "  (2 more; atlas_coverage lists them all)" in unread
    assert f"system:erp: no rows file at {rows_file}; export the catalog there to import it" in unread


def test_the_part_of_what_was_not_read_gives_the_budget_line_of_the_map(
    built_store: BuiltStore, tmp_path: Path
) -> None:
    """
    Arrange: a copy of the store of the fixed run, whose renderings wait for a plan, and a run budget of one line.
    Act: ask for the report of the build, and for the map.
    Assert: the part counts the documents that wait, and gives the budget line of the map.
    """
    copy_of(built_store, tmp_path)
    settings = AtlasSettings(run_budget_lines=1)
    base = {"project": built_store.project}

    unread = parts_of(call_with_settings(tmp_path / "data", settings, "atlas_build_report", base))["what was not read:"]
    listed = call_with_settings(tmp_path / "data", settings, "atlas_map", base).splitlines()

    assert unread[-2] == "5 documents wait for a plan"
    assert unread[-1] == next(line for line in listed if line.startswith("budget: "))


def test_the_part_of_statements_without_a_system_counts_the_gaps_and_names_a_source_that_is_not_tracked(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with two gaps of an unknown connection on one process, a tracked source, and a connection
    mapped to a second source that is then untracked.
    Act: ask for the report of the build.
    Assert: the part counts two statements in one process, says that the atlas does not guess, names the source
    that is not tracked, and asks for the scope of the open connection.
    """
    run = process({"kind": "codebase", "codebase": "etl"}, "copy.py", "run")
    fill(
        data_dir,
        [
            *shop(),
            *(
                read_in(
                    {"kind": "gap", "subject": run, "missing": missing, "cause": "unknown_connection"},
                    "etl/copy.py",
                )
                for missing in ("derivation", "access")
            ),
        ],
    )
    base = {"project": "shop-0000"}
    call_tool("atlas_track_source", {**base, "name": "crm"})
    call_tool("atlas_track_source", {**base, "name": "warehouse"})
    call_tool("atlas_map_connections", {**base, "connections": [{"system": "system:warehouse", "identifier": "wh"}]})
    call_tool("atlas_untrack", {**base, "key": "system:warehouse"})

    unattributed = parts_of(call_tool("atlas_build_report", base))["statements without a system:"]

    assert unattributed == [
        "2 statements in 1 process name a connection that reaches no tracked source, so they are not attributed to "
        "a source. The atlas does not guess a system.",
        "connection wh = dataset:warehouse/: system:warehouse is not tracked. Track it with atlas_track_source.",
        "1. connection wh = dataset:warehouse/: which parts of system:warehouse does it reach?",
    ]
