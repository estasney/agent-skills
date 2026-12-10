import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath

import pytest
from _pytest.mark.structures import ParameterSet
from fastmcp import Client
from fastmcp.exceptions import ToolError
from mcp.types import TextContent
from sqlalchemy import select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import AtlasSettings, ResultLimit, ResultUnit, ServerSettings
from agent_skills_mcp.tools.atlas_track import page_measures
from skillbuild.models import Harness, load_yaml
from tests.atlas_db import Atlases, locate_project, plan_all
from tests.conftest import run

type ToolCaller = Callable[[str, Mapping[str, object]], str]


def make_caller(data_dir: Path, result_limits: Sequence[ResultLimit] = ()) -> ToolCaller:
    """A tool caller on its own data directory, paging results to fit `result_limits`."""
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "settings.yaml").write_text("vexicon: false\n")

    def call(name: str, arguments: Mapping[str, object]) -> str:
        async def once() -> str:
            settings = ServerSettings(
                data_dir=data_dir, vexicon_requirement="vexicon[mcp]==0.0.0", result_limits=tuple(result_limits)
            )
            async with Client(build_server(settings)) as client:
                result = await client.call_tool(name, dict(arguments))
                match result.content[0]:
                    case TextContent(text=text):
                        return text
                    case other:
                        raise TypeError(f"expected text content, got {type(other).__name__}")

        return run(once())

    return call


def refusal(call_tool: ToolCaller, name: str, arguments: Mapping[str, object]) -> str:
    with pytest.raises(ToolError) as refused:
        call_tool(name, arguments)
    return str(refused.value)


def write_files(root: Path, files: Mapping[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def read_documents(data_dir: Path) -> list[tuple[str, str]]:
    with Atlases() as atlases, atlases.open(data_dir).reader.connect() as connection:
        rows = connection.execute(
            select(orm.Document.document, orm.Document.revision).order_by(orm.Document.document, orm.Document.revision)
        )
        return [(document, revision) for document, revision in rows]


def read_script_claims(data_dir: Path) -> list[str]:
    """Claims of scripts other than track."""
    with Atlases() as atlases, atlases.open(data_dir).reader.connect() as connection:
        return list(
            connection.scalars(
                select(orm.Claim.id)
                .where(orm.Claim.producer_kind == "script", orm.Claim.producer_name != "track")
                .order_by(orm.Claim.id)
            )
        )


def read_producers(data_dir: Path) -> list[tuple[str, str]]:
    with Atlases() as atlases, atlases.open(data_dir).reader.connect() as connection:
        rows = connection.execute(select(orm.Claim.producer_kind, orm.Claim.producer_name).order_by(orm.Claim.id))
        return [(kind, name) for kind, name in rows]


def shop_rows() -> str:
    rows = [
        {"kind": "dataset", "system": "shop", "path": ["crm", "customer"]},
        {"kind": "field", "system": "shop", "path": ["crm", "customer"], "field": "customer_id"},
        {"kind": "field", "system": "shop", "path": ["crm", "customer"], "field": "customerName"},
    ]
    return "\n".join(json.dumps(row) for row in rows) + "\n"


def test_track_repo_reads_no_file(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a repository directory whose only file is not text.
    Act: track it by path alone, then list what is tracked.
    Assert: the codebase is declared under the directory name and tracked, and no document was read.
    """
    root = tmp_path / "Billing API"
    root.mkdir()
    (root / "load.sql").write_bytes(b"\x00\xff")
    base = {"project": locate_project(call_tool, tmp_path)}

    tracked = call_tool("atlas_track_repo", {**base, "path": str(root)})
    listed = call_tool("atlas_tracked", base)

    assert tracked.splitlines() == [
        f"Tracked codebase:billing-api at {root}. Nothing was read.",
        "No files are chosen: nothing of this repo is read until they are.",
        "1 files:",
        "load.sql",
    ]
    assert listed.splitlines()[0] == f"codebase:billing-api {root} tracked, no files chosen"
    assert "unverified 2" in listed
    assert read_documents(tmp_path) == []
    assert sorted(read_producers(tmp_path)) == [("script", "locate"), ("script", "track")]


def test_tracking_claim_is_unverified_by_script_track(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked source.
    Act: look it up.
    Assert: its declaration is unverified by the script track.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_source", {**base, "name": "shop"})

    about = call_tool("atlas_about", {"key": "system:shop"})

    assert "unverified by script track" in about


def test_owner_is_stored_kept_and_replaced(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a repository and a source.
    Act: track the repo with a padded owner and the source without one; track the repo again without an owner,
    then again with another owner; list after each step.
    Assert: the stripped owner is listed, the source line shows none, a re-track without owner keeps it, and one
    with owner replaces it.
    """
    root = write_files(tmp_path / "billing", {"a.sql": "select 1\n"})
    base = {"project": locate_project(call_tool, tmp_path)}

    def lines() -> list[str]:
        return call_tool("atlas_tracked", base).splitlines()[:2]

    call_tool("atlas_track_repo", {**base, "path": str(root), "owner": "  payments team "})
    call_tool("atlas_track_source", {**base, "name": "shop"})
    stored = lines()
    call_tool("atlas_track_repo", {**base, "path": str(root)})
    kept = lines()
    call_tool("atlas_track_repo", {**base, "path": str(root), "owner": "jane@example.com"})
    replaced = lines()

    assert stored == [
        f"codebase:billing {root} tracked, no files chosen, owner payments team",
        "system:shop no rows file: the sources that name it state its facts",
    ]
    assert kept == stored
    assert replaced == [
        f"codebase:billing {root} tracked, no files chosen, owner jane@example.com",
        "system:shop no rows file: the sources that name it state its facts",
    ]


def test_empty_owner_is_none(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a source.
    Act: track it with a blank owner.
    Assert: its line shows no owner.
    """
    base = {"project": locate_project(call_tool, tmp_path)}

    call_tool("atlas_track_source", {**base, "name": "shop", "owner": "  "})

    assert (
        call_tool("atlas_tracked", base).splitlines()[0]
        == "system:shop no rows file: the sources that name it state its facts"
    )


def test_a_system_without_a_rows_file_says_so_before_and_after_the_read(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a system tracked without a rows file, and a system tracked with a rows path that holds no file.
    Act: list what is tracked, read it, then list it again.
    Assert: before and after the read, the system without a rows file says that it has none and that the sources
    that name it state its facts, and is never built; the other is still tracked.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_source", {**base, "name": "shop"})
    call_tool("atlas_track_source", {**base, "name": "erp", "catalog_path": str(tmp_path / "erp.jsonl")})

    before = call_tool("atlas_tracked", base).splitlines()[:2]
    call_tool("atlas_read_tracked", base)
    after = call_tool("atlas_tracked", base).splitlines()[:2]

    assert (
        before
        == after
        == [
            f"system:erp rows file {tmp_path / 'erp.jsonl'} tracked",
            "system:shop no rows file: the sources that name it state its facts",
        ]
    )


def test_track_repo_refuses_a_path_that_is_not_a_directory(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a file, not a directory.
    Act: track it as a repository.
    Assert: refused, and nothing is tracked.
    """
    file = write_files(tmp_path / "repo", {"a.sql": "select 1\n"}) / "a.sql"
    base = {"project": locate_project(call_tool, tmp_path)}

    text = refusal(call_tool, "atlas_track_repo", {**base, "path": str(file)})

    assert "is not a directory" in text
    assert call_tool("atlas_tracked", base).splitlines()[0] == "Nothing is tracked."


def test_track_repo_again_updates_its_path_and_files(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a repository tracked under the name etl, and a second checkout with one SQL and one Python file.
    Act: track the second checkout under the same name with the Python file, then estimate.
    Assert: one tracked line with the new path, and the estimate counts only the Python file.
    """
    first = write_files(tmp_path / "old" / "etl", {"a.sql": "select 1\n"})
    second = write_files(tmp_path / "new" / "etl", {"a.sql": "select 1\n", "job.py": "run()\n"})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(first)})

    again = call_tool("atlas_track_repo", {**base, "path": str(second), "name": "etl", "files": ["job.py"]})
    listed = call_tool("atlas_tracked", base)
    estimate = call_tool("atlas_estimate", base)

    assert again == f"Tracked codebase:etl at {second} with 1 files. Nothing was read."
    assert [line for line in listed.splitlines() if line.startswith("codebase:")] == [f"codebase:etl {second} tracked"]
    assert estimate.splitlines()[0] == "codebase:etl: 1 new file, 0 changed files, 0 unchanged files"


def test_track_source_records_its_rows_file_without_reading_it(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a rows file path that does not exist yet.
    Act: track the source with it, read the tracked things, then write the rows file and read again.
    Assert: tracking reads nothing, the first read says the rows file is missing, the second imports it and
    deletes it.
    """
    rows = tmp_path / "shop.jsonl"
    base = {"project": locate_project(call_tool, tmp_path)}

    tracked = call_tool("atlas_track_source", {**base, "name": "shop", "catalog_path": str(rows)})
    missing = call_tool("atlas_read_tracked", base)
    rows.write_text(shop_rows(), encoding="utf-8")
    imported = call_tool("atlas_read_tracked", base)

    assert tracked == f"Tracked system:shop, with the rows file {rows} to import at build time. Nothing was read."
    assert missing.splitlines()[0] == f"system:shop: no rows file at {rows}; export the catalog there to import it"
    assert imported.splitlines() == [
        "system:shop: imported 3 new claims and 0 definitions, 0 definitions gone",
        "Call atlas_map, then atlas_plan.",
    ]
    assert not rows.exists()


def test_read_tracked_equals_add_sources_and_import(tmp_path: Path) -> None:
    """
    Arrange: one repository and one rows file, and two empty atlases.
    Act: in one atlas track both and read them; in the other declare both, import the rows and add the sources.
    Assert: both atlases hold the same documents and the same claims of scripts.
    """
    root = write_files(tmp_path / "etl", {"load.sql": "select 1\n", "jobs/run.sql": "select 2\n"})
    tracking = make_caller(tmp_path / "tracking")
    adding = make_caller(tmp_path / "adding")
    tracked = {"project": locate_project(tracking, tmp_path)}
    added = {"project": locate_project(adding, tmp_path)}
    rows = tmp_path / "shop.jsonl"

    rows.write_text(shop_rows(), encoding="utf-8")
    tracking("atlas_track_repo", {**tracked, "path": str(root), "files": ["load.sql", "jobs/run.sql"]})
    tracking("atlas_track_source", {**tracked, "name": "shop", "catalog_path": str(rows)})
    tracking("atlas_read_tracked", tracked)
    rows.write_text(shop_rows(), encoding="utf-8")
    adding(
        "atlas_declare",
        {
            **added,
            "statements": [
                {"kind": "system", "ref": "system:shop"},
                {"kind": "codebase", "ref": "codebase:etl"},
            ],
            "origin": "jane",
            "content": "Track shop and etl.",
            "agent": "claude",
            "model": "opus",
        },
    )
    adding("atlas_import_catalog", {**added, "rows_file": str(rows)})
    adding("atlas_add_sources", {**added, "home": "codebase:etl", "root": str(root), "patterns": ["**/*.sql"]})

    assert read_documents(tmp_path / "tracking") == read_documents(tmp_path / "adding")
    assert read_script_claims(tmp_path / "tracking") == read_script_claims(tmp_path / "adding")
    assert len(read_documents(tmp_path / "tracking")) == 3


def test_estimate_counts_new_changed_and_unchanged_files(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked repository with SQL and Python files chosen, read once, then one file changed and one added, and
    SQL files and a README that are not chosen.
    Act: estimate.
    Assert: one new, one changed and one unchanged file; the files not chosen are not counted; no token numbers; nothing was written.
    """
    root = write_files(
        tmp_path / "etl",
        {
            "a.sql": "select 1\n",
            "b.sql": "select 2\n",
            "README.md": "notes\n",
            "node_modules/x/c.sql": "select 3\n",
            "tests/t.sql": "select 4\n",
            ".venv/v.sql": "select 5\n",
        },
    )
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool(
        "atlas_track_repo",
        {**base, "path": str(root), "files": ["a.sql", "b.sql", "models.py"]},
    )
    read = call_tool("atlas_read_tracked", base)
    write_files(root, {"a.sql": "select 10\nfrom one\n", "models.py": "class Customer: ...\n"})
    before = read_documents(tmp_path)

    estimate = call_tool("atlas_estimate", {**base, "keys": ["codebase:etl"]})

    assert read.splitlines()[0] == "codebase:etl: read 2 files, skipped 0 that are not text, 0 gone"
    assert estimate.splitlines() == [
        "codebase:etl: 1 new file, 1 changed file, 1 unchanged file",
        "total: 2 files to read",
    ]
    assert read_documents(tmp_path) == before


def test_estimate_refuses_a_key_that_is_not_tracked(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas that tracks nothing.
    Act: estimate one key.
    Assert: refused with the key.
    """
    base = {"project": locate_project(call_tool, tmp_path)}

    text = refusal(call_tool, "atlas_estimate", {**base, "keys": ["codebase:etl"]})

    assert "codebase:etl is not tracked" in text


def test_tracked_shows_the_state_of_each_repo(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked repository with one SQL file.
    Act: list after tracking, after reading and planning, and after the extract task is done.
    Assert: the state goes from tracked to building to built.
    """
    root = write_files(tmp_path / "etl", {"a.sql": "select 1\n"})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": ["a.sql"]})

    def state() -> str:
        return call_tool("atlas_tracked", base).splitlines()[0].rsplit(" ", 1)[1]

    tracked = state()
    call_tool("atlas_read_tracked", base)
    plan_all(call_tool, base)
    building = state()
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    task_id = int(claimed.removeprefix("task ").split(":", 1)[0])
    call_tool("atlas_submit_findings", {**base, "task_id": task_id, "findings": []})
    built = state()

    assert (tracked, building, built) == ("tracked", "building", "built")


def test_untrack_keeps_claims_and_documents(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked repository, read once.
    Act: untrack it, then untrack it again.
    Assert: nothing is tracked, the claims and documents stay, and the second call says it is not tracked.
    """
    root = write_files(tmp_path / "etl", {"a.sql": "select 1\n"})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": ["a.sql"]})
    call_tool("atlas_read_tracked", base)
    claims = call_tool("atlas_tracked", base).splitlines()[-1]
    documents = read_documents(tmp_path)

    untracked = call_tool("atlas_untrack", {**base, "key": "codebase:etl"})
    listed = call_tool("atlas_tracked", base).splitlines()
    again = refusal(call_tool, "atlas_untrack", {**base, "key": "codebase:etl"})

    assert (
        untracked
        == "Untracked codebase:etl. Its claims, documents and done tasks stay. Deleted 0 open or failed tasks."
    )
    assert listed[0] == "Nothing is tracked."
    assert listed[-1] == claims
    assert read_documents(tmp_path) == documents
    assert "codebase:etl is not tracked" in again


def test_one_concept_is_declared_in_one_call(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an empty atlas.
    Act: declare one concept with the person's words, then list what is tracked.
    Assert: the concept is recorded, and the list shows it with its definition.
    """
    base = {"project": locate_project(call_tool, tmp_path)}

    declared = call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [
                {"kind": "concept", "ref": "concept:churn", "definition": "A customer who ended a subscription."}
            ],
            "origin": "jane",
            "content": "churn, a customer who ended a subscription",
            "agent": "claude",
            "model": "opus",
        },
    )
    listed = call_tool("atlas_tracked", base)

    assert declared == "Recorded 1 claims."
    assert "concept:churn: A customer who ended a subscription." in listed.splitlines()


def test_concept_candidates_list_glossaries_and_field_words(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked repository with a glossary, another in an excluded directory, and a source whose catalog
    declares fields in snake and camel case.
    Act: list the concept candidates.
    Assert: the glossary outside excluded directories and the common words of field names, by count.
    """
    root = write_files(
        tmp_path / "etl",
        {
            "docs/Glossary.md": "churn: a customer who left\n",
            "node_modules/x/glossary.md": "x\n",
            "a.sql": "select 1\n",
        },
    )
    rows = tmp_path / "shop.jsonl"
    rows.write_text(shop_rows(), encoding="utf-8")
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root)})
    call_tool("atlas_track_source", {**base, "name": "shop", "catalog_path": str(rows)})
    call_tool("atlas_read_tracked", base)

    found = call_tool("atlas_concept_candidates", base)

    assert found.splitlines() == [
        "glossary-like files:",
        str(root / "docs" / "Glossary.md"),
        "field name words: customer 2, id 1, name 1",
    ]


def test_pattern_matches_like_a_glob() -> None:
    """
    Arrange: glob patterns with `**`, `*` and `?`.
    Act: match relative paths.
    Assert: `**` spans directories, `*` and `?` stay inside one name.
    """
    from agent_skills_mcp.atlas.tracking import compile_pattern

    assert compile_pattern("**/*.sql").fullmatch("a/b/load.sql")
    assert compile_pattern("**/*.sql").fullmatch("load.sql")
    assert not compile_pattern("*.sql").fullmatch("a/load.sql")
    assert compile_pattern("models/**/schema.y?l").fullmatch("models/core/schema.yml")
    assert not compile_pattern("**/*.sql").fullmatch("a/load.sql.bak")


def test_excluded_directory_is_not_entered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Arrange: a root with one SQL file and a `node_modules` directory that holds another.
    Act: list the files with exclusion, with a walk that records each directory it yields files from.
    Assert: only the first file is found, and no path below `node_modules` was produced.
    """
    from agent_skills_mcp.atlas import service, tracking

    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "x.sql").write_text("select 1")
    (tmp_path / "load.sql").write_text("select 1")
    seen: list[str] = []

    def record(root: Path) -> list[PurePosixPath]:
        found = list(tracking.walk_files(root))
        seen.extend(path.as_posix() for path in found)
        return found

    monkeypatch.setattr(service, "walk_files", record)
    assert service.files_below(tmp_path, "**/*.sql", excluding=True) == [tmp_path / "load.sql"]
    assert seen == ["load.sql"]


def test_list_files_below_names_the_folders_it_skips(tmp_path: Path) -> None:
    """
    Arrange: a root with SQL below two folders, a Makefile at the root, and SQL in excluded and dot directories.
    Act: list the files of the root, of one folder, and of an excluded folder.
    Assert: relative paths, the files of a folder before those of its subfolders; the excluded and dot folders are
    named as skipped, not hidden; a named excluded folder is listed.
    """
    from agent_skills_mcp.atlas.tracking import RepoListing, list_files_below

    root = write_files(
        tmp_path / "repo",
        {
            "etl/jobs/a.sql": "",
            "etl/c.sql": "",
            "etl/tests/t.sql": "",
            "core/M.java": "",
            "Makefile": "",
            "node_modules/q.sql": "",
            ".git/h.sql": "",
        },
    )

    def listed(folder: str | None) -> tuple[list[str], list[str]]:
        match list_files_below(root, None if folder is None else PurePosixPath(folder), frozenset()):
            case RepoListing(files=files, skipped=skipped):
                return [path.as_posix() for path in files], [path.as_posix() for path in skipped]

    assert listed(None) == (
        ["Makefile", "core/M.java", "etl/c.sql", "etl/jobs/a.sql"],
        [".git", "node_modules", "etl/tests"],
    )
    assert listed("etl") == (["etl/c.sql", "etl/jobs/a.sql"], ["etl/tests"])
    assert listed("etl/tests") == (["etl/tests/t.sql"], [])


def test_named_file_in_an_excluded_folder_is_read(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a repository with a SQL file below tests/ and one below node_modules/.
    Act: choose the file below tests/, then read the tracked repo.
    Assert: the named file is read; the other is not.
    """
    root = write_files(tmp_path / "etl", {"tests/schema.sql": "select 1\n", "node_modules/x.sql": "select 2\n"})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": ["tests/schema.sql"]})

    call_tool("atlas_read_tracked", base)

    assert [document for document, _ in read_documents(tmp_path)] == ["codebase:etl/tests/schema.sql"]


def test_track_repo_without_files_keeps_the_earlier_ones(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a repository tracked with its SQL file.
    Act: track it again without files, then list its files and estimate.
    Assert: the reply counts the kept file, the listing shows it, and the estimate counts only the SQL file.
    """
    root = write_files(tmp_path / "etl", {"a.sql": "select 1\n", "job.py": "run()\n"})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": ["a.sql"]})

    again = call_tool("atlas_track_repo", {**base, "path": str(root)})
    files = call_tool("atlas_repo_files", {**base, "key": "codebase:etl"})
    estimate = call_tool("atlas_estimate", base)

    assert again == f"Tracked codebase:etl at {root} with 1 files. Nothing was read."
    assert files.splitlines()[1] == "chosen: a.sql"
    assert estimate.splitlines()[0] == "codebase:etl: 1 new file, 0 changed files, 0 unchanged files"


def test_estimate_and_read_skip_a_repo_without_files(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a repository with its SQL file chosen, and one without files.
    Act: estimate, then read the tracked things.
    Assert: both name the repo without files and say that its files are not chosen, the total counts only the
    other repo, and no document of it is read.
    """
    etl = write_files(tmp_path / "etl", {"a.sql": "select 1\n"})
    notes = write_files(tmp_path / "notes", {"b.sql": "select 2\n"})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(etl), "files": ["a.sql"]})
    call_tool("atlas_track_repo", {**base, "path": str(notes)})
    unset = (
        "codebase:notes: its files are not chosen, so nothing of it is read. List them with "
        "atlas_repo_files and set them with atlas_track_repo."
    )

    estimate = call_tool("atlas_estimate", base).splitlines()
    read = call_tool("atlas_read_tracked", base).splitlines()

    assert estimate[1] == unset
    assert estimate[2] == "total: 1 file to read"
    assert read[:2] == ["codebase:etl: read 1 files, skipped 0 that are not text, 0 gone", unset]
    assert [document for document, _ in read_documents(tmp_path)] == ["codebase:etl/a.sql"]


@pytest.mark.parametrize("tree", ["git", "plain"])
def test_list_files_below_skips_and_names_what_gitignore_ignores(tmp_path: Path, tree: str) -> None:
    """
    Arrange: a root, in a git work tree or not, with a .gitignore that ignores a folder and `*.log` but keeps one
    log, and a nested .gitignore that ignores one more file.
    Act: list the files of the root, walk its files, and choose files by pattern.
    Assert: ignored files and folders are not listed nor walked, and are named as skipped; a named ignored file is
    read.
    """
    import subprocess

    from agent_skills_mcp.atlas import service
    from agent_skills_mcp.atlas.tracking import list_files_below, walk_files

    root = write_files(
        tmp_path / "repo",
        {
            ".gitignore": "out/\n*.log\n!keep.log\n",
            "etl/.gitignore": "local.sql\n",
            "etl/a.sql": "",
            "etl/local.sql": "",
            "out/b.sql": "",
            "run.log": "",
            "keep.log": "",
        },
    )
    if tree == "git":
        subprocess.run(["git", "init", "-q", str(root)], check=True)

    listing = list_files_below(root, None, frozenset())

    assert [path.as_posix() for path in listing.files] == [".gitignore", "keep.log", "etl/.gitignore", "etl/a.sql"]
    assert sorted(path.as_posix() for path in listing.skipped) == [
        *([".git"] if tree == "git" else []),
        "etl/local.sql",
        "out",
        "run.log",
    ]
    assert [path.as_posix() for path in walk_files(root)] == [".gitignore", "keep.log", "etl/.gitignore", "etl/a.sql"]
    assert service.files_below(root, "**/*.sql", excluding=True) == [root / "etl/a.sql"]
    assert service.files_below(root, "etl/local.sql", excluding=True) == [root / "etl/local.sql"]


@pytest.mark.parametrize("tree", ["git", "plain"])
def test_generated_files_are_listed_apart(tmp_path: Path, call_tool: ToolCaller, tree: str) -> None:
    """
    Arrange: a tracked repo, in a git work tree or not, with a lockfile named in the settings, a file with an
    `@generated` header, a Go file with a `DO NOT EDIT` header, a file that names `DO NOT EDIT` after its header,
    and, in git, a .gitattributes that marks one file generated and the lockfile not generated.
    Act: list the files of the repo, and the files to summarize.
    Assert: the generated files are not listed nor summarized, and are named apart; a marker below the header and
    a `linguist-generated=false` attribute keep a file listed.
    """
    import subprocess

    in_git = tree == "git"
    root = write_files(
        tmp_path / "etl",
        {
            "uv.lock": "version = 1\n",
            "Cargo.lock": "version = 4\n",
            "schema.py": "# This file is automatically @generated by a tool.\nx = 1\n",
            "api/types.go": "// Code generated by protoc-gen-go. DO NOT EDIT.\n\npackage api\n",
            "notes.md": "# Notes\n\nDO NOT EDIT the lockfile.\n",
            "jobs/a.sql": "select 1\n",
            "jobs/out.sql": "select 2\n",
            **(
                {".gitattributes": "jobs/out.sql linguist-generated\nCargo.lock -linguist-generated\n"}
                if in_git
                else {}
            ),
        },
    )
    if in_git:
        subprocess.run(["git", "init", "-q", str(root)], check=True)
    base = {"project": locate_project(call_tool, tmp_path), "key": "codebase:etl"}
    call_tool("atlas_track_repo", {"project": base["project"], "path": str(root)})

    listed = call_tool("atlas_repo_files", base).splitlines()
    summaries = call_tool("atlas_file_summaries", {**base, "batch_tokens": 1000}).splitlines()

    generated = ["Cargo.lock"] * (not in_git) + ["schema.py", "uv.lock", "api/types.go"] + ["jobs/out.sql"] * in_git
    kept = [".gitattributes", "Cargo.lock"] * in_git + ["notes.md", "jobs/a.sql"] + ["jobs/out.sql"] * (not in_git)
    note = (
        "Not listed, as generated (a lockfile, a `linguist-generated` git attribute, or an `@generated` or `DO NOT "
        f"EDIT` header). Choose one by name to read it, or set `linguist-generated=false` in .gitattributes to list "
        f"it: {', '.join(generated)}"
    )
    assert listed[2 : 3 + len(kept)] == [f"{len(kept)} files:", *kept]
    assert listed[-1] == note
    assert summaries[-1] == note
    assert not set(generated) & set(summaries[:-1])


def test_repo_files_lists_the_files_and_the_chosen_ones(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a repository without chosen files, and a source.
    Act: list the files of the repo with a limit of 2, then choose files and list one folder; list the files of the
    source and of a key that is not tracked.
    Assert: the path, the chosen files or their absence, and the files up to the limit with a line for the rest;
    the source and the unknown key are refused.
    """
    root = write_files(tmp_path / "etl", {"jobs/a.sql": "", "jobs/b.sql": "", "run.py": ""})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root)})
    call_tool("atlas_track_source", {**base, "name": "shop"})

    unset = call_tool("atlas_repo_files", {**base, "key": "codebase:etl", "listed": 2})
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": ["jobs/a.sql", "run.py"]})
    chosen = call_tool("atlas_repo_files", {**base, "key": "codebase:etl", "folder": "jobs"})
    source = refusal(call_tool, "atlas_repo_files", {**base, "key": "system:shop"})
    unknown = refusal(call_tool, "atlas_repo_files", {**base, "key": "codebase:billing"})

    assert unset.splitlines() == [
        f"codebase:etl {root}",
        "No files are chosen: nothing of this repo is read until they are.",
        "3 files:",
        "run.py",
        "jobs/a.sql",
        "1 more not listed: list one folder at a time.",
    ]
    assert chosen.splitlines() == [
        f"codebase:etl {root}",
        "chosen: jobs/a.sql, run.py",
        "2 files:",
        "jobs/a.sql",
        "jobs/b.sql",
    ]
    assert "must be codebase:<codebase>" in source and "not the key of a system" in source
    assert "codebase:billing is not tracked" in unknown


@pytest.mark.parametrize("files", [["**/*.sql"], ["jobs/*.sql"], ["load.sq?"], ["../outside.sql"]])
def test_track_repo_refuses_wildcards(tmp_path: Path, call_tool: ToolCaller, files: list[str]) -> None:
    """
    Arrange: a repository.
    Act: track it with a pattern in place of a file path.
    Assert: the call is refused and nothing is tracked.
    """
    root = write_files(tmp_path / "etl", {"load.sql": "select 1\n"})
    base = {"project": locate_project(call_tool, tmp_path)}

    refusal(call_tool, "atlas_track_repo", {**base, "path": str(root), "files": files})

    assert call_tool("atlas_tracked", base).splitlines()[0] == "Nothing is tracked."


def test_file_texts_gives_each_file_of_a_batch_whole(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked repository with two SQL files, a file that is not text and a file with a summary.
    Act: ask for the text of the batch from the first to the last SQL file.
    Assert: each SQL file whole after its `==` line; the file that is not text and the summarized file are left out.
    """
    root = write_files(
        tmp_path / "etl",
        {"a.sql": "select id\nfrom crm.customer\n", "b.sql": "select 1\n", "c.sql": "where active\n"},
    )
    (root / "b.bin").write_bytes(b"\x00\xff")
    base = {"project": locate_project(call_tool, tmp_path), "key": "codebase:etl"}
    call_tool("atlas_track_repo", {"project": base["project"], "path": str(root)})
    call_tool("atlas_record_summaries", {**base, "summaries": {"b.sql": "selects one"}})

    texts = call_tool("atlas_file_texts", {**base, "first": "a.sql", "last": "c.sql", "batch_tokens": 1000})

    assert texts.splitlines() == ["== a.sql", "select id", "from crm.customer", "== c.sql", "where active"]


def test_a_batch_outside_the_listing_is_refused(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked repository with two SQL files.
    Act: ask for a batch that names a missing file, and one whose last file comes before its first.
    Assert: both are refused and name the problem.
    """
    root = write_files(tmp_path / "etl", {"a.sql": "select 1\n", "b.sql": "select 2\n"})
    base = {"project": locate_project(call_tool, tmp_path), "key": "codebase:etl", "batch_tokens": 1000}
    call_tool("atlas_track_repo", {"project": base["project"], "path": str(root)})

    missing = refusal(call_tool, "atlas_file_texts", {**base, "first": "a.sql", "last": "gone.sql"})
    reversed_ = refusal(call_tool, "atlas_file_texts", {**base, "first": "b.sql", "last": "a.sql"})

    assert "gone.sql" in missing
    assert "b.sql" in reversed_


def test_a_file_larger_than_a_batch_gives_the_lines_that_fit(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked repository with a file of three 10-byte lines.
    Act: ask for its text with a batch of 8 tokens, 21 bytes at 2.7 bytes per token.
    Assert: the first two lines, and the `==` line says that the file is larger than one batch.
    """
    root = write_files(tmp_path / "etl", {"big.sql": "select 01\nselect 02\nselect 03\n"})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root)})

    texts = call_tool(
        "atlas_file_texts",
        {**base, "key": "codebase:etl", "first": "big.sql", "last": "big.sql", "batch_tokens": 8},
    )

    assert texts.splitlines() == [
        "== big.sql: lines 1 to 2 of 3; the whole file is larger than one batch",
        "select 01",
        "select 02",
    ]


def test_files_to_summarize_are_packed_into_batches_by_size(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked repository with files of 30, 30, 30 and 90 bytes, 12, 12, 12 and 34 tokens.
    Act: list the summaries with a batch of 24 tokens.
    Assert: two files share a batch, the third starts the next one, and the file larger than a batch is alone;
    each batch is named by its first and last file.
    """
    root = write_files(
        tmp_path / "etl",
        {"a.sql": "x" * 29 + "\n", "b.sql": "y" * 29 + "\n", "c.sql": "z" * 29 + "\n", "d.sql": "w" * 89 + "\n"},
    )
    base = {"project": locate_project(call_tool, tmp_path), "key": "codebase:etl"}
    call_tool("atlas_track_repo", {"project": base["project"], "path": str(root)})

    listed = call_tool("atlas_file_summaries", {**base, "batch_tokens": 24})

    assert listed.splitlines() == [
        "0 files with a summary, 4 to summarize in 3 batches of about 70 tokens in all, 0 not text.",
        "to summarize, each batch by its first and last file:",
        "batch 1, 2 files, about 24 tokens: first a.sql last b.sql",
        "batch 2, 1 files, about 12 tokens: first c.sql last c.sql",
        "batch 3, 1 files, about 34 tokens: first d.sql last d.sql",
    ]


def harness_limits() -> list[ParameterSet]:
    """The result limits of each harness in the catalog, as the build passes them to the server."""
    return [
        pytest.param(harness.result_limits, id=harness.name)
        for harness in (
            load_yaml(Harness, path)
            for path in sorted((Path(__file__).parents[1] / "catalog" / "harnesses").glob("*.yaml"))
        )
    ]


def fits(page: str, limits: Sequence[ResultLimit]) -> bool:
    return all(measure(page) <= budget for budget, measure in page_measures(limits, AtlasSettings().bytes_per_token))


def summarized_repo(
    tmp_path: Path, files: int, result_limits: Sequence[ResultLimit] = ()
) -> tuple[ToolCaller, dict[str, str]]:
    """A tracked repo of `files` files, each with a stored summary of the length the summarizer writes."""
    data_dir = tmp_path / "data"
    root = write_files(tmp_path / "etl", {f"models/table_{n:05}.sql": f"select {n}\n" for n in range(files)})
    call_tool = make_caller(data_dir, result_limits)
    base = {"project": locate_project(call_tool, tmp_path), "key": "codebase:etl"}
    call_tool("atlas_track_repo", {"project": base["project"], "path": str(root)})
    call_tool(
        "atlas_record_summaries",
        {
            **base,
            "summaries": {
                f"models/table_{n:05}.sql": "Defines the crm.customer table: id, name, region and the date the "
                "account opened; read by the nightly revenue rollup."
                for n in range(files)
            },
        },
    )
    return call_tool, base


@pytest.mark.parametrize("limits", harness_limits())
@pytest.mark.parametrize("files", [10, 1000, 4000])
def test_each_page_of_summaries_fits_one_tool_result(tmp_path: Path, files: int, limits: Sequence[ResultLimit]) -> None:
    """
    Arrange: a tracked repository of a growing number of files, each with a stored summary, on a server given
    one harness's result limits.
    Act: read every page of atlas_file_summaries.
    Assert: each page fits every limit of the harness, and the pages together give every summary once.
    """
    call_tool, base = summarized_repo(tmp_path, files, limits)

    pages = [call_tool("atlas_file_summaries", {**base, "batch_tokens": 90000})]
    while (last := pages[-1].splitlines()[-1]).startswith("page "):
        pages.append(call_tool("atlas_file_summaries", {**base, "batch_tokens": 90000, "page": len(pages) + 1}))

    assert all(fits(page, limits) for page in pages)
    assert sum(line.startswith("models/") for page in pages for line in page.splitlines()) == files
    assert not last.startswith("page ")


def test_a_page_past_the_last_is_refused(tmp_path: Path) -> None:
    """
    Arrange: a tracked repository with few enough summaries for one page.
    Act: ask for page 2.
    Assert: refused, naming the number of pages.
    """
    call_tool, base = summarized_repo(tmp_path, 3)

    refused = refusal(call_tool, "atlas_file_summaries", {**base, "batch_tokens": 90000, "page": 2})

    assert "1 pages" in refused


@pytest.mark.parametrize("limits", harness_limits())
def test_each_page_of_a_large_batch_fits_one_tool_result(tmp_path: Path, limits: Sequence[ResultLimit]) -> None:
    """
    Arrange: a tracked repository with one file of non-ASCII text that fits a batch but not one tool result, on
    a server given one harness's result limits.
    Act: read every page of its batch.
    Assert: each page fits every limit of the harness, and the pages together give every line of the file in
    order.
    """
    largest = max(budget for budget, _ in page_measures(limits, AtlasSettings().bytes_per_token))
    line = "select {} as größe_{} from crm.kunde"
    lines = [line.format(n, n) for n in range(2 * largest // len(line.encode()))]
    root = write_files(tmp_path / "etl", {"big.sql": "\n".join(lines) + "\n"})
    call_tool = make_caller(tmp_path / "data", limits)
    base = {"project": locate_project(call_tool, tmp_path), "key": "codebase:etl", "batch_tokens": 90000}
    call_tool("atlas_track_repo", {"project": base["project"], "path": str(root)})
    batch = {**base, "first": "big.sql", "last": "big.sql"}

    pages = [call_tool("atlas_file_texts", batch)]
    while pages[-1].splitlines()[-1].startswith("page "):
        pages.append(call_tool("atlas_file_texts", {**batch, "page": len(pages) + 1}))

    given = [line for page in pages for line in page.splitlines() if not line.startswith(("page ", "== "))]
    assert len(pages) > 1
    assert all(fits(page, limits) for page in pages)
    assert given == lines


def test_a_limit_set_in_the_environment_replaces_the_documented_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Arrange: a limit with an environment variable, unset, then set to a number, then set to text.
    Act: read its value each time.
    Assert: the default, then the number, then the default again.
    """
    limit = ResultLimit(unit=ResultUnit.bytes, variable="HARNESS_RESULT_BYTES", default=100, source="test")
    monkeypatch.delenv("HARNESS_RESULT_BYTES", raising=False)
    unset = limit.value()
    monkeypatch.setenv("HARNESS_RESULT_BYTES", "4096")
    number = limit.value()
    monkeypatch.setenv("HARNESS_RESULT_BYTES", "big")

    assert (unset, number, limit.value()) == (100, 4096, 100)


def test_stored_summaries_are_reused_until_the_file_changes(tmp_path: Path) -> None:
    """
    Arrange: a tracked repository with two SQL files and a file that is not text; summaries stored for both SQL
    files and for a missing file.
    Act: list the summaries from a new server, change one SQL file, add a file and list them again.
    Assert: the first list gives both summaries and nothing to summarize; the missing file is not stored; after
    the change, the changed and the new file are to summarize and the unchanged one keeps its summary.
    """
    data_dir = tmp_path / "data"
    root = write_files(tmp_path / "etl", {"load.sql": "select id from crm.customer\n", "log.py": "import logging\n"})
    (root / "blob.bin").write_bytes(b"\x00\xff")
    first = make_caller(data_dir)
    base = {"project": locate_project(first, tmp_path), "key": "codebase:etl"}
    first("atlas_track_repo", {"project": base["project"], "path": str(root)})

    stored = first(
        "atlas_record_summaries",
        {**base, "summaries": {"load.sql": "loads customers", "log.py": "logging setup", "gone.sql": "x"}},
    )
    later = make_caller(data_dir)
    reused = later("atlas_file_summaries", {**base, "batch_tokens": 1000})
    (root / "load.sql").write_text("select id, name from crm.customer\n", encoding="utf-8")
    write_files(root, {"etl/orders.sql": "select * from orders\n"})
    refreshed = later("atlas_file_summaries", {**base, "batch_tokens": 1000})

    assert stored == "Stored 2 summaries. Not stored, missing or not text: gone.sql"
    assert reused.splitlines() == [
        "2 files with a summary, 0 to summarize in 0 batches of about 0 tokens in all, 1 not text.",
        "load.sql: loads customers",
        "log.py: logging setup",
        "not text:",
        "blob.bin",
    ]
    assert refreshed.splitlines() == [
        "1 files with a summary, 2 to summarize in 1 batches of about 21 tokens in all, 1 not text.",
        "log.py: logging setup",
        "to summarize, each batch by its first and last file:",
        "batch 1, 2 files, about 21 tokens: first load.sql last etl/orders.sql",
        "not text:",
        "blob.bin",
    ]


def test_a_new_summary_replaces_the_stale_one(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked repository with a summary stored for a file that then changed.
    Act: store a new summary for it and list the summaries.
    Assert: the new summary is listed and nothing is left to summarize.
    """
    root = write_files(tmp_path / "etl", {"load.sql": "select 1\n"})
    base = {"project": locate_project(call_tool, tmp_path), "key": "codebase:etl"}
    call_tool("atlas_track_repo", {"project": base["project"], "path": str(root)})
    call_tool("atlas_record_summaries", {**base, "summaries": {"load.sql": "old"}})
    (root / "load.sql").write_text("select 2\n", encoding="utf-8")

    call_tool("atlas_record_summaries", {**base, "summaries": {"load.sql": "new"}})

    assert call_tool("atlas_file_summaries", {**base, "batch_tokens": 1000}).splitlines() == [
        "1 files with a summary, 0 to summarize in 0 batches of about 0 tokens in all, 0 not text.",
        "load.sql: new",
    ]


def test_summaries_of_an_untracked_key_are_refused(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a project that tracks nothing.
    Act: list and store summaries for a key it does not track.
    Assert: both calls are refused.
    """
    base = {"project": locate_project(call_tool, tmp_path), "key": "codebase:etl"}

    listed = refusal(call_tool, "atlas_file_summaries", {**base, "batch_tokens": 1000})
    stored = refusal(call_tool, "atlas_record_summaries", {**base, "summaries": {"a.sql": "x"}})

    assert "codebase:etl" in listed
    assert "codebase:etl" in stored


@pytest.mark.parametrize("path", ["README.md", "Makefile", "Sales/Orders.sql", "pages/[id].tsx"])
def test_an_empty_summary_is_refused_with_its_file_name(tmp_path: Path, call_tool: ToolCaller, path: str) -> None:
    """
    Arrange: a located project.
    Act: store an empty summary for a file whose name holds a capital letter, a folder or brackets.
    Assert: refused with one problem line that names the file as the worker wrote it.
    """
    base = {"project": locate_project(call_tool, tmp_path), "key": "codebase:etl"}

    stored = refusal(call_tool, "atlas_record_summaries", {**base, "summaries": {path: ""}})

    assert [line for line in stored.splitlines() if line.startswith("- ")] == [
        f"- summaries.{path}: must be a text that is not empty"
    ]


def test_source_scopes_are_stored_kept_and_cleared(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a located project.
    Act: track a source with two scopes of different depth, track it again without scopes, then with an empty list.
    Assert: the scopes are listed, kept when not given, and cleared by an empty list.
    """
    base = {"project": locate_project(call_tool, tmp_path)}

    def source_line() -> str:
        return call_tool("atlas_tracked", base).splitlines()[0]

    tracked = call_tool("atlas_track_source", {**base, "name": "erp", "scopes": [["FIN", "AP"], ["HR"]]})
    stored = source_line()
    call_tool("atlas_track_source", {**base, "name": "erp"})
    kept = source_line()
    call_tool("atlas_track_source", {**base, "name": "erp", "scopes": []})
    cleared = source_line()

    assert tracked == "Tracked system:erp, scopes FIN/AP, HR. Nothing was read."
    assert stored == "system:erp no rows file: the sources that name it state its facts, scopes FIN/AP, HR"
    assert kept == stored
    assert cleared == "system:erp no rows file: the sources that name it state its facts"


def test_flat_scopes_are_refused_with_the_form_and_its_examples(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a located project.
    Act: track a source with scopes as a flat list of names, then with the same names in the nested form.
    Assert: the flat list is refused with the form of scopes and its examples, and the nested form is tracked.
    """
    base = {"project": locate_project(call_tool, tmp_path)}

    flat = refusal(call_tool, "atlas_track_source", {**base, "name": "erp", "scopes": ["sales"]})
    nested = call_tool("atlas_track_source", {**base, "name": "erp", "scopes": [["sales"]]})

    assert (
        'scopes must be a list of parts, each part a list of names, outermost first: [["sales"]] for the schema '
        'sales, [["erp", "sales"]] for the schema sales of the database erp'
    ) in flat
    assert nested == "Tracked system:erp, scopes sales. Nothing was read."


def test_connections_are_mapped_replaced_and_forgotten(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: two tracked sources.
    Act: map two connections, replace one, list the tracked things, then forget one.
    Assert: each result lists every mapped connection with the start of its dataset keys.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_source", {**base, "name": "erp"})
    call_tool("atlas_track_source", {**base, "name": "lake"})

    mapped = call_tool(
        "atlas_map_connections",
        {
            **base,
            "connections": [
                {"identifier": "settings.erp_engine", "system": "system:erp", "note": "config.py line 4"},
                {"identifier": "get_lake()", "system": "system:lake", "scope": ["RAW", "a/b"]},
            ],
        },
    )
    replaced = call_tool(
        "atlas_map_connections",
        {**base, "connections": [{"identifier": "settings.erp_engine", "system": "system:erp", "scope": ["FIN"]}]},
    )
    listed = call_tool("atlas_tracked", base)
    forgotten = call_tool("atlas_map_connections", {**base, "forget": ["get_lake()"]})

    assert mapped.splitlines() == [
        "connection get_lake() = dataset:lake/RAW/a%2Fb/",
        "connection settings.erp_engine = dataset:erp/ (config.py line 4)",
    ]
    assert replaced.splitlines() == [
        "connection get_lake() = dataset:lake/RAW/a%2Fb/",
        "connection settings.erp_engine = dataset:erp/FIN/",
    ]
    assert listed.splitlines()[2:4] == replaced.splitlines()
    assert forgotten.splitlines() == ["Forgot 1 connections.", "connection settings.erp_engine = dataset:erp/FIN/"]


def test_connection_to_an_undeclared_system_is_refused(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a project without a source.
    Act: map a connection to a system that is not declared, then list the connections.
    Assert: the call is refused and nothing is mapped.
    """
    base = {"project": locate_project(call_tool, tmp_path)}

    refused = refusal(
        call_tool, "atlas_map_connections", {**base, "connections": [{"identifier": "db", "system": "system:erp"}]}
    )
    listed = call_tool("atlas_map_connections", base)

    assert "system:erp is not declared: track the source first" in refused
    assert listed == "No connection is mapped."


def test_extract_task_lists_connections_and_takes_an_unknown_connection_gap(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a repo file that runs one statement on a mapped connection and one on a connection that is not mapped,
    a source with a scope, and the map of the first connection.
    Act: claim the extract task, and submit a gap with cause unknown_connection for the second statement.
    Assert: the task lists the connection and the scopes after the unit, and the gap is accepted.
    """
    code = "def load():\n    erp.execute('select id from orders')\n    other.execute('select id from users')\n"
    root = write_files(tmp_path / "etl", {"load.py": code})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": ["load.py"]})
    call_tool("atlas_track_source", {**base, "name": "erp", "scopes": [["FIN"], ["HR"]]})
    call_tool("atlas_map_connections", {**base, "connections": [{"identifier": "erp", "system": "system:erp"}]})
    call_tool("atlas_read_tracked", base)
    plan_all(call_tool, base)

    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    process = {"kind": "process", "home": "codebase:etl", "path": ["load.py", "load"]}
    submitted = call_tool(
        "atlas_submit_findings",
        {
            **base,
            "task_id": int(claimed.removeprefix("task ").split(":", 1)[0]),
            "findings": [
                {
                    "statement": {"kind": "process", "ref": process},
                    "first_line": 1,
                    "last_line": 1,
                    "quote": "def load():",
                },
                {
                    "statement": {
                        "kind": "gap",
                        "subject": process,
                        "missing": "access",
                        "cause": "unknown_connection",
                    },
                    "first_line": 3,
                    "last_line": 3,
                    "quote": "other.execute('select id from users')",
                },
            ],
        },
    )

    assert claimed.splitlines()[-4:] == [
        "connections, each an identifier in code and the start of the key of each dataset it reaches:",
        "  erp = dataset:erp/",
        "scopes, the parts of each system in use:",
        "  system:erp: FIN, HR",
    ]
    assert "refused" not in submitted
    with Atlases() as atlases, atlases.open(tmp_path).reader.connect() as connection:
        assert list(connection.scalars(select(orm.Gap.cause))) == ["unknown_connection"]


def extract_states(root: Path) -> dict[str, str]:
    """State of each extract task, by document."""
    with Atlases() as atlases, atlases.open(root).writer.connect() as connection:
        return dict(
            connection.execute(select(orm.Task.document, orm.Task.state).where(orm.Task.kind == "extract"))
            .tuples()
            .all()
        )


def extract_all(call_tool: ToolCaller, base: dict[str, str], files: Sequence[str]) -> None:
    """Claim each extract task and submit the process of its file."""
    for _ in files:
        claimed = call_tool(
            "atlas_claim_task",
            {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"},
        )
        name = next(file for file in files if f"/{file}" in claimed.splitlines()[0])
        submitted = call_tool(
            "atlas_submit_findings",
            {
                **base,
                "task_id": int(claimed.removeprefix("task ").split(":", 1)[0]),
                "findings": [
                    {
                        "statement": {
                            "kind": "process",
                            "ref": {"kind": "process", "home": "codebase:etl", "path": [name, "load"]},
                        },
                        "first_line": 1,
                        "last_line": 1,
                        "quote": "def load():",
                    }
                ],
            },
        )
        assert "refused" not in submitted


def test_a_changed_connection_reopens_only_the_units_that_name_it(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: three extracted repo files: one runs a statement on `erp`, one on `erp_archive`, one on `lake`.
    Act: map `erp`, map it again to the same system, give it a scope, then forget it.
    Assert: the first map, the scope and the forget each reopen only the unit that names `erp` as a whole word,
    and the call that changes nothing reopens no unit.
    """
    files = {
        "erp.py": "def load():\n    erp.execute('select id from orders')\n",
        "archive.py": "def load():\n    erp_archive.execute('select id from orders')\n",
        "lake.py": "def load():\n    lake.execute('select id from users')\n",
    }
    root = write_files(tmp_path / "etl", files)
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": sorted(files)})
    call_tool("atlas_track_source", {**base, "name": "erp"})
    call_tool("atlas_read_tracked", base)
    plan_all(call_tool, base)
    extract_all(call_tool, base, sorted(files))
    entry = {"identifier": "erp", "system": "system:erp"}
    states: list[list[str]] = []
    replies: list[str] = []

    for arguments in (
        {"connections": [entry]},
        {"connections": [{**entry, "note": "settings.py:3"}]},
        {"connections": [{**entry, "scope": ["FIN"]}]},
        {"forget": ["erp"]},
    ):
        replies.append(call_tool("atlas_map_connections", {**base, **arguments}))
        found = extract_states(tmp_path)
        states.append(sorted(document.rsplit("/", 1)[-1] for document, state in found.items() if state == "pending"))
        if states[-1]:
            extract_all(call_tool, base, states[-1])

    assert states == [["erp.py"], [], ["erp.py"], ["erp.py"]]
    assert ["1 extracted units (2 lines)" in reply for reply in replies] == [True, False, True, True]


def claim_extract(call_tool: ToolCaller, base: dict[str, str], model: str = "haiku") -> str:
    """Claim an extract task as a worker of `model`. A worker that holds a task gets that task again."""
    return call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": model}
    )


def test_two_repos_map_one_identifier_to_different_systems(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: two tracked repos whose files each run a statement on `db`, and two tracked sources.
    Act: map `db` for every repo, map `db` again for one repo only, list the map, and two workers claim the two extract
    tasks.
    Assert: both connections are kept, and each task lists the connection that holds for the repo of its file.
    """
    code = "def load():\n    db.execute('select id from orders')\n"
    etl = write_files(tmp_path / "etl", {"load.py": code})
    billing = write_files(tmp_path / "billing", {"load.py": code})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(etl), "files": ["load.py"]})
    call_tool("atlas_track_repo", {**base, "path": str(billing), "files": ["load.py"]})
    call_tool("atlas_track_source", {**base, "name": "erp"})
    call_tool("atlas_track_source", {**base, "name": "lake"})

    call_tool("atlas_map_connections", {**base, "connections": [{"identifier": "db", "system": "system:erp"}]})
    listed = call_tool(
        "atlas_map_connections",
        {**base, "repo": "codebase:billing", "connections": [{"identifier": "db", "system": "system:lake"}]},
    )
    call_tool("atlas_read_tracked", base)
    plan_all(call_tool, base)
    reaches = {
        claimed.splitlines()[0].split("/load.py")[0].rsplit(" ", 1)[-1]: [
            line.strip() for line in claimed.splitlines() if line.startswith("  db = ")
        ]
        for claimed in (claim_extract(call_tool, base), claim_extract(call_tool, base, "sonnet"))
    }

    assert listed.splitlines() == [
        "connection db = dataset:erp/",
        "connection db in codebase:billing = dataset:lake/",
    ]
    assert reaches == {"codebase:etl": ["db = dataset:erp/"], "codebase:billing": ["db = dataset:lake/"]}


def test_a_connection_of_one_repo_reopens_only_that_repo(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: two repos with an extracted file each that names `db`, and `db` mapped for every repo.
    Act: map `db` for one repo to another system, change the connection of every repo, then forget the repo's own.
    Assert: the first and the last reopen only that repo's unit, and the second only the other repo's unit, because
    the repo's own connection still decides there.
    """
    code = "def load():\n    db.execute('select id from orders')\n"
    etl = write_files(tmp_path / "etl", {"etl.py": code})
    billing = write_files(tmp_path / "billing", {"billing.py": code})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(etl), "files": ["etl.py"]})
    call_tool("atlas_track_repo", {**base, "path": str(billing), "files": ["billing.py"]})
    call_tool("atlas_track_source", {**base, "name": "erp"})
    call_tool("atlas_track_source", {**base, "name": "lake"})
    call_tool("atlas_map_connections", {**base, "connections": [{"identifier": "db", "system": "system:erp"}]})
    call_tool("atlas_read_tracked", base)
    plan_all(call_tool, base)
    for _ in range(2):
        claimed = claim_extract(call_tool, base)
        home = claimed.splitlines()[0].split("/", 1)[0].rsplit(" ", 1)[-1]
        call_tool(
            "atlas_submit_findings",
            {
                **base,
                "task_id": int(claimed.removeprefix("task ").split(":", 1)[0]),
                "findings": [
                    {
                        "statement": {
                            "kind": "process",
                            "ref": {"kind": "process", "home": home, "path": [f"{home.split(':')[1]}.py", "load"]},
                        },
                        "first_line": 1,
                        "last_line": 1,
                        "quote": "def load():",
                    }
                ],
            },
        )
    states: list[list[str]] = []

    for arguments in (
        {"repo": "codebase:billing", "connections": [{"identifier": "db", "system": "system:lake"}]},
        {"connections": [{"identifier": "db", "system": "system:erp", "scope": ["FIN"]}]},
        {"repo": "codebase:billing", "forget": ["db"]},
    ):
        call_tool("atlas_map_connections", {**base, **arguments})
        found = extract_states(tmp_path)
        states.append(sorted(document.rsplit("/", 1)[-1] for document, state in found.items() if state == "pending"))
        with Atlases() as atlases, atlases.open(tmp_path).writer.begin() as connection:
            connection.execute(update(orm.Task).where(orm.Task.kind == "extract").values(state="done"))

    assert states == [["billing.py"], ["etl.py"], ["billing.py"]]


def test_connection_of_an_untracked_repo_is_refused(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked source and no tracked repo.
    Act: map a connection for a repo that is not tracked, then list the connections.
    Assert: the call is refused and nothing is mapped.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_source", {**base, "name": "erp"})

    refused = refusal(
        call_tool,
        "atlas_map_connections",
        {**base, "repo": "codebase:etl", "connections": [{"identifier": "db", "system": "system:erp"}]},
    )
    listed = call_tool("atlas_map_connections", base)

    assert "codebase:etl is not tracked in this project" in refused
    assert listed == "No connection is mapped."


def submit_load_findings(call_tool: ToolCaller, base: dict[str, str], findings: Sequence[dict[str, object]]) -> str:
    """Claim the next extract task and submit the process of `load.py` with the findings."""
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    process = {
        "statement": {
            "kind": "process",
            "ref": {"kind": "process", "home": "codebase:etl", "path": ["load.py", "load"]},
        },
        "first_line": 1,
        "last_line": 1,
        "quote": "def load():",
    }
    return call_tool(
        "atlas_submit_findings",
        {**base, "task_id": int(claimed.removeprefix("task ").split(":", 1)[0]), "findings": [process, *findings]},
    )


def read_force(root: Path) -> tuple[list[str], list[str]]:
    """The causes of the gaps in force and the assets of the accesses in force."""
    with Atlases() as atlases, atlases.open(root).reader.connect() as connection:
        return (
            list(connection.scalars(select(orm.Gap.cause))),
            list(connection.scalars(select(orm.Access.asset))),
        )


def test_a_claim_leaves_force_when_the_map_differs_from_what_it_took(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an extracted repo file that runs a statement on `erp`, with a gap that names `erp`, not mapped.
    Act: map `erp` and extract again with an access that names `erp`, give the source a scope, then forget `erp`.
    Assert: the gap leaves force when `erp` is mapped, the access leaves force and the unit waits again when the
    scope of the source changes, and the gap is in force again when the map is as the gap took it.
    """
    root = write_files(tmp_path / "etl", {"load.py": "def load():\n    erp.execute('select id from orders')\n"})
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": ["load.py"]})
    call_tool("atlas_track_source", {**base, "name": "erp"})
    call_tool("atlas_read_tracked", base)
    plan_all(call_tool, base)
    process = {"kind": "process", "home": "codebase:etl", "path": ["load.py", "load"]}
    orders = {"kind": "dataset", "system": "erp", "path": ["orders"]}
    cited = {"first_line": 2, "last_line": 2, "quote": "erp.execute('select id from orders')", "connections": ["erp"]}
    gap = {"kind": "gap", "subject": process, "missing": "access", "cause": "unknown_connection"}
    access = {"kind": "access", "process": process, "asset": orders, "mode": "read"}
    submitted = [submit_load_findings(call_tool, base, [{"statement": gap, **cited}])]
    force = [read_force(tmp_path)]

    call_tool("atlas_map_connections", {**base, "connections": [{"identifier": "erp", "system": "system:erp"}]})
    force.append(read_force(tmp_path))
    submitted.append(
        submit_load_findings(
            call_tool,
            base,
            [{"statement": {"kind": "dataset", "ref": orders}, **cited}, {"statement": access, **cited}],
        )
    )
    force.append(read_force(tmp_path))
    call_tool("atlas_track_source", {**base, "name": "erp", "scopes": [["FIN"]]})
    force.append(read_force(tmp_path))
    waiting = extract_states(tmp_path)
    call_tool("atlas_map_connections", {**base, "forget": ["erp"]})
    force.append(read_force(tmp_path))

    assert all("refused" not in reply for reply in submitted)
    assert force == [
        (["unknown_connection"], []),
        ([], []),
        ([], ["dataset:erp/orders"]),
        ([], []),
        (["unknown_connection"], []),
    ]
    assert set(waiting.values()) == {"pending"}


def test_a_transcript_waits_for_extraction_until_its_task_is_done(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a transcript file.
    Act: list after registering it, which stores it, after planning it, and after its extract task is done.
    Assert: the state goes from waiting to building to built: a stored transcript is not built before it is
    extracted.
    """
    path = tmp_path / "meeting.txt"
    path.write_text("Ann: Orders count when they ship.\n", encoding="utf-8")
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_transcript", {**base, "path": str(path)})

    def state() -> str:
        return call_tool("atlas_tracked", base).splitlines()[0].rsplit(" ", 1)[1]

    waiting = state()
    plan_all(call_tool, base)
    building = state()
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    task_id = int(claimed.removeprefix("task ").split(":", 1)[0])
    call_tool("atlas_submit_findings", {**base, "task_id": task_id, "findings": []})
    built = state()

    assert (waiting, building, built) == ("waiting", "building", "built")


def test_the_estimate_counts_document_sources_and_transcripts(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a tracked folder of two notes and a registered transcript, nothing read by a build yet.
    Act: estimate a build.
    Assert: the folder shows two new files, the transcript one stored document that waits to be extracted, and the
    total counts all three.
    """
    notes = write_files(tmp_path / "notes", {"orders.md": "An order counts when it ships.\n", "terms.md": "Net.\n"})
    meeting = tmp_path / "meeting.txt"
    meeting.write_text("Ann: Orders count when they ship.\n", encoding="utf-8")
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_documents", {**base, "path": str(notes)})
    call_tool("atlas_track_transcript", {**base, "path": str(meeting)})

    estimate = call_tool("atlas_estimate", base).splitlines()

    assert "documents:notes: 2 new files, 0 changed files, 0 unchanged files" in estimate
    assert any(
        line.startswith("transcript:meeting: stored at registration, 1 document waits to be extracted")
        for line in estimate
    )
    assert estimate[-1] == "total: 3 files to read"


def test_each_track_tool_reads_a_key_written_with_the_repo_name_as_written(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a repo tracked with the name 'My Repo', holding one SQL file.
    Act: call each tool that takes the key of a tracked thing with codebase:My Repo, and untrack it last.
    Assert: each tool means codebase:my-repo.
    """
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.sql").write_text("select 1\n", encoding="utf-8")
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "name": "My Repo"})
    written = {**base, "key": "codebase:My Repo"}

    listed = call_tool("atlas_repo_files", written)
    summaries = call_tool("atlas_file_summaries", {**written, "batch_tokens": 1000})
    texts = call_tool("atlas_file_texts", {**written, "first": "a.sql", "last": "a.sql", "batch_tokens": 1000})
    recorded = call_tool("atlas_record_summaries", {**written, "summaries": {"a.sql": "Selects one."}})
    estimated = call_tool("atlas_estimate", {**base, "keys": ["codebase:My Repo"]})
    read = call_tool("atlas_read_tracked", {**base, "keys": ["codebase:My Repo"]})
    coverage = call_tool("atlas_coverage", {**base, "keys": ["codebase:My Repo"]})
    untracked = call_tool("atlas_untrack", written)

    assert listed.startswith("codebase:my-repo ")
    assert "a.sql" in summaries
    assert "== a.sql" in texts
    assert recorded == "Stored 1 summaries."
    assert "codebase:my-repo" in estimated
    assert "codebase:my-repo" in coverage
    assert "codebase:my-repo" in read
    assert untracked.startswith("Untracked codebase:my-repo.")
