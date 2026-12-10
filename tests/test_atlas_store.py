import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import Claim, Person, Report
from agent_skills_mcp.atlas.store import checkpoint
from tests.atlas_db import Atlases, fill, locate_project
from tests.atlas_payloads import concept, parse
from tests.conftest import ToolCaller
from tests.test_atlas_db import created_by_orm, rows_by_table, store_at
from tests.test_atlas_track_tools import refusal


def concepts(*names: str) -> list[Claim]:
    """A concept declaration of the user for each name."""
    report = Report(kind="report", origin="user", content="The user said so.")
    return [
        Claim.record(
            parse({"kind": "concept", "ref": concept(name), "definition": f"A {name}."}),
            report,
            Person(kind="person", name="ann"),
            datetime(2026, 12, 1, tzinfo=UTC),
        )
        for name in names
    ]


def table_columns(path: Path) -> dict[str, set[tuple[object, ...]]]:
    """Each table and view of the store with its columns: name, type, not null, default and primary key position."""
    with closing(sqlite3.connect(path)) as connection:
        names = [
            name
            for (name,) in connection.execute(
                "select name from sqlite_master where type in ('table', 'view') and name not like 'sqlite_%'"
            )
        ]
        return {name: {tuple(row[1:]) for row in connection.execute(f"pragma table_info('{name}')")} for name in names}


def test_the_store_describes_each_table_and_column_and_names_its_schema_version(tmp_path: Path) -> None:
    """
    Arrange: a new store.
    Act: open it, and read it with the sqlite3 module alone.
    Assert: the description holds one non-empty row for each table and view and for each of their columns, and
    nothing else; the schema version is the head revision.
    """
    with Atlases() as databases:
        databases.open(tmp_path)
    path = tmp_path / "atlas.sqlite"
    with closing(sqlite3.connect(path)) as connection:
        described = {
            (table, column): text
            for table, column, text in connection.execute(
                "select table_name, column_name, description from schema_description"
            )
        }
        (version,) = connection.execute("select version_num from alembic_version").fetchone()
    stored = {
        (table, part)
        for table, columns in table_columns(path).items()
        for part in ("", *(column[0] for column in columns))
    }

    assert set(described) == stored
    assert all(text.strip() for text in described.values())
    assert version == "0023"
    assert "0023" in described[("alembic_version", "version_num")]


def test_a_migration_run_writes_the_description_of_the_code(tmp_path: Path) -> None:
    """
    Arrange: a store at the revision before the description.
    Act: open it, which migrates it to the head.
    Assert: the description in the store is the description of the code.
    """
    store_at(tmp_path / "atlas.sqlite", "0020", [], {})

    with Atlases() as databases, databases.open(tmp_path).writer.begin() as connection:
        stored = sorted(tuple(row) for row in connection.execute(select(orm.SchemaDescription)))

    assert stored == sorted((row.table_name, row.column_name, row.description) for row in orm.describe_schema())


def test_an_open_writes_the_description_of_the_code_over_other_words(tmp_path: Path) -> None:
    """
    Arrange: a store at the head whose stored description has other words for one column and lacks another row.
    Act: open it again.
    Assert: the store holds the description of the code.
    """
    with Atlases() as databases:
        databases.open(tmp_path)
    with closing(sqlite3.connect(tmp_path / "atlas.sqlite")) as connection, connection:
        connection.execute("update schema_description set description = 'old words' where table_name = 'claim'")
        connection.execute("delete from schema_description where table_name = 'task' and column_name = 'retries'")

    with Atlases() as databases, databases.open(tmp_path).writer.begin() as connection:
        stored = sorted(tuple(row) for row in connection.execute(select(orm.SchemaDescription)))

    assert stored == sorted((row.table_name, row.column_name, row.description) for row in orm.describe_schema())


def test_an_open_of_a_store_with_equal_words_writes_nothing(tmp_path: Path) -> None:
    """
    Arrange: a store at the head with the description of the code, and a second connection that stays open.
    Act: open the store again.
    Assert: the second connection sees no change of the file.
    """
    with Atlases() as databases:
        databases.open(tmp_path)
    with closing(sqlite3.connect(tmp_path / "atlas.sqlite")) as watcher:
        (before,) = watcher.execute("pragma data_version").fetchone()

        with Atlases() as databases:
            databases.open(tmp_path)

        (after,) = watcher.execute("pragma data_version").fetchone()

    assert after == before


def test_a_migrated_store_has_the_columns_and_defaults_of_the_code(tmp_path: Path) -> None:
    """
    Arrange: a store that the migrations make, and one that the metadata of the code makes.
    Act: read the columns of each table.
    Assert: each table has the same columns, types, defaults and keys in both, `task.retries` included.
    """
    migrated = tmp_path / "migrated"
    migrated.mkdir()
    with Atlases() as databases:
        databases.open(migrated)
    made = created_by_orm(tmp_path / "made.sqlite")

    migrated_columns = table_columns(migrated / "atlas.sqlite")
    made_columns = table_columns(made)

    assert {name: migrated_columns[name] for name in made_columns} == made_columns
    assert ("retries", "INTEGER", 1, "'0'", 0) in made_columns["task"]


def test_a_store_from_the_oldest_revision_with_claims_keeps_every_claim(tmp_path: Path) -> None:
    """
    Arrange: a store at the oldest revision that holds a claim with its project, with two claims and a verdict
    written as that revision stores them.
    Act: open the store, which migrates it to the head.
    Assert: each claim row and the verdict row stay as they were, and each stored record reads as a claim.
    """
    root = tmp_path / "store"
    root.mkdir()
    path = root / "atlas.sqlite"
    store_at(path, "0002", [], {})
    claims = concepts("churn", "invoice")
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("insert into project (id, origin) values ('shop-0000', 'example.com/acme/shop')")
        connection.executemany(
            "insert into claim (id, project, kind, state, producer_kind, producer_name, evidence_kind, recorded, "
            "record) values (?, 'shop-0000', 'concept', 'unverified', 'person', 'ann', 'report', ?, ?)",
            [(claim.id, claim.recorded.isoformat(), claim.model_dump_json()) for claim in claims],
        )
        connection.execute(
            "insert into verdict (claim, outcome, producer_kind, producer_name, recorded, record) "
            "values (?, 'upheld', 'person', 'ann', '2026-12-02T00:00:00+00:00', '{}')",
            (claims[0].id,),
        )
    before = rows_by_table(path)

    with Atlases() as databases:
        databases.open(root)
    after = rows_by_table(path)
    with closing(sqlite3.connect(path)) as connection:
        records = [
            Claim.model_validate_json(record)
            for (record,) in connection.execute("select record from claim where producer_name = 'ann' order by rowid")
        ]

    assert after["claim"][: len(claims)] == before["claim"]
    assert after["verdict"] == before["verdict"]
    assert records == claims


def test_copy_writes_one_file_that_sqlite_and_the_server_read(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a store with two claims.
    Act: copy it to a new path, read the copy with the sqlite3 module alone, and open it as a store.
    Assert: the answer names the file, its size and the count of claims; the copy is one file with each row of the
    store; the server opens it and reads each claim.
    """
    fill(data_dir, concepts("churn", "invoice"))
    target = tmp_path / "copies" / "atlas.sqlite"
    target.parent.mkdir()

    answer = call_tool("atlas_copy", {"path": str(target)})

    rows = rows_by_table(data_dir / "atlas.sqlite")
    claims = len(rows["claim"])
    assert answer == f"wrote {target}: {target.stat().st_size} bytes, {claims} claims"
    assert sorted(path.name for path in target.parent.iterdir()) == ["atlas.sqlite"]
    assert rows_by_table(target) == rows
    with Atlases() as databases, databases.open(target.parent).reader.connect() as connection:
        assert len(connection.scalars(select(orm.Claim.id)).all()) == claims


def test_copy_refuses_a_path_where_a_file_is(data_dir: Path, tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a store, and a file at the path of the copy.
    Act: copy the store to that path.
    Assert: the tool refuses and names the path, and the file keeps its bytes.
    """
    fill(data_dir, concepts("churn"))
    target = tmp_path / "taken.sqlite"
    target.write_bytes(b"mine")

    refused = refusal(call_tool, "atlas_copy", {"path": str(target)})

    assert refused == f"{target} exists. Give the path of a file that does not exist."
    assert target.read_bytes() == b"mine"


def test_copy_and_export_refuse_a_path_inside_a_tracked_source(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a store with a claim and a tracked repo.
    Act: copy the store and export it to paths in a folder of the repo.
    Assert: each tool refuses with the path and the repo's key and directory, and writes no file.
    """
    fill(data_dir, concepts("churn"))
    repo = tmp_path / "work" / "shop"
    (repo / "dumps").mkdir(parents=True)
    project = locate_project(call_tool, tmp_path / "work")
    call_tool("atlas_track_repo", {"project": project, "path": str(repo), "files": []})

    copied = refusal(call_tool, "atlas_copy", {"path": str(repo / "dumps" / "atlas.sqlite")})
    exported = refusal(call_tool, "atlas_export", {"path": str(repo / "dumps" / "atlas.zip")})

    assert copied.startswith(f"{repo / 'dumps' / 'atlas.sqlite'} is inside the source codebase:shop at {repo}. ")
    assert exported.startswith(f"{repo / 'dumps' / 'atlas.zip'} is inside the source codebase:shop at {repo}. ")
    assert list((repo / "dumps").iterdir()) == []


def test_the_user_setting_names_the_location_of_the_store(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a settings file that names a store outside the data directory.
    Act: call a tool.
    Assert: the store is at the named location, and the data directory holds none.
    """
    store = tmp_path / "elsewhere" / "atlas.sqlite"
    (data_dir / "settings.yaml").write_text(f"vexicon: false\natlas_store: {store}\n")

    locate_project(call_tool, tmp_path / "work")

    assert store.is_file()
    assert not (data_dir / "atlas.sqlite").exists()


def test_tracking_a_folder_that_holds_the_store_is_refused(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a store that the user setting puts inside a repo folder and a notes folder.
    Act: track the repo and the notes folder.
    Assert: each is refused with the location of the store and the folder, and nothing is tracked.
    """
    repo = tmp_path / "shop"
    store = repo / "notes" / "atlas.sqlite"
    store.parent.mkdir(parents=True)
    (data_dir / "settings.yaml").write_text(f"vexicon: false\natlas_store: {store}\n")
    project = locate_project(call_tool, tmp_path)

    repo_refused = refusal(call_tool, "atlas_track_repo", {"project": project, "path": str(repo)})
    notes_refused = refusal(call_tool, "atlas_track_documents", {"project": project, "path": str(store.parent)})

    assert repo_refused.startswith(f"{store} is inside the source at {repo}, which this call would track. ")
    assert notes_refused.startswith(f"{store} is inside the source at {store.parent}, which this call would track. ")
    assert "Nothing is tracked" in call_tool("atlas_tracked", {"project": project})


def test_tracking_the_file_of_the_store_as_a_transcript_is_refused(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a project and its store.
    Act: track the file of the store as a transcript.
    Assert: the tool refuses with the location of the store, and nothing is tracked.
    """
    project = locate_project(call_tool, tmp_path)
    store = data_dir / "atlas.sqlite"

    refused = refusal(call_tool, "atlas_track_transcript", {"project": project, "path": str(store)})

    assert refused.startswith(f"{store} is inside the source at {store}, which this call would track. ")
    assert "Nothing is tracked" in call_tool("atlas_tracked", {"project": project})


def test_a_store_inside_a_source_that_it_tracks_is_refused(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a store that tracks a repo, then a setting that puts the store inside that repo, and the store moved
    there.
    Act: call an atlas tool, and get_settings.
    Assert: the atlas tool refuses with the location and the repo's key and directory, and names the setting, the
    settings file and that the change takes effect at the next start; get_settings answers.
    """
    repo = tmp_path / "shop"
    repo.mkdir()
    project = locate_project(call_tool, tmp_path)
    call_tool("atlas_track_repo", {"project": project, "path": str(repo), "files": []})
    store = repo / "atlas.sqlite"
    call_tool("atlas_copy", {"path": str(tmp_path / "moved.sqlite")})
    (tmp_path / "moved.sqlite").rename(store)
    (data_dir / "settings.yaml").write_text(f"vexicon: false\natlas_store: {store}\n")

    refused = refusal(call_tool, "atlas_tracked", {"project": project})
    settings = call_tool("get_settings", {})

    assert refused.startswith(f"{store} is inside the source codebase:shop at {repo}. ")
    assert refused.endswith(
        f"To use a store elsewhere, name its absolute path in the user setting atlas_store in "
        f"{data_dir / 'settings.yaml'}. The change takes effect at the next start of the server."
    )
    assert f"atlas_store: {store}" in settings


def test_progress_with_no_open_task_truncates_the_log(data_dir: Path, tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a store with claims and no task, a connection that stays open so that the log stays, and a write
    that puts pages in the write-ahead log.
    Act: call atlas_progress.
    Assert: the log is empty and the answer does not speak of it.
    """
    fill(data_dir, concepts("churn", "invoice"))
    project = locate_project(call_tool, tmp_path)
    store = data_dir / "atlas.sqlite"
    wal = data_dir / "atlas.sqlite-wal"
    with closing(sqlite3.connect(store)) as keeper:
        with keeper:
            keeper.execute("update project set origin = origin")
        before = wal.stat().st_size

        answer = call_tool("atlas_progress", {"project": project})

        after = wal.stat().st_size

    assert before > 0
    assert after == 0
    assert "write-ahead log" not in answer


def test_export_says_when_a_reader_keeps_the_log_from_being_truncated(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a store with a claim, and a connection that holds a read transaction open.
    Act: export, then end the read and call checkpoint.
    Assert: the export succeeds and its last line says that the log of the store is not truncated; once the read
    ends, a checkpoint truncates it.
    """
    fill(data_dir, concepts("churn"))
    store = data_dir / "atlas.sqlite"
    with closing(sqlite3.connect(store, isolation_level=None)) as reader:
        reader.execute("begin")
        reader.execute("select count(*) from claim").fetchone()
        with closing(sqlite3.connect(store)) as writer, writer:
            writer.execute("update project set origin = origin")

        answer = call_tool("atlas_export", {"path": str(tmp_path / "atlas.zip")})

        reader.execute("commit")
    truncated = checkpoint(store)

    assert answer.startswith(f"wrote {tmp_path / 'atlas.zip'}: ")
    assert answer.splitlines()[-1].startswith(f"The write-ahead log of {store} is not truncated")
    assert truncated
