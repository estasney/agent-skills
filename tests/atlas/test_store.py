import multiprocessing
import signal
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from hashlib import sha256
from multiprocessing.synchronize import Event
from pathlib import Path

import hypothesis
import pytest
from hypothesis import HealthCheck, given
from hypothesis import strategies as st
from sqlalchemy import Connection, Nullable, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.models.changes import build_worker_agent
from agent_skills_mcp.atlas.models.extraction import Counts
from agent_skills_mcp.atlas.models.inventory import Kind, Row, Survey
from agent_skills_mcp.atlas.tools.extraction import count_ranges

from .files import create_location, write_files
from .reads import list_changes, list_entities, read_history, read_label
from .tools import build_settings, call_store, create_database, run_tool, survey_location
from .writes import insert_entities


def read_base(connection: Connection) -> str:
    return connection.scalars(select(orm.Setting.value).where(orm.Setting.name == "base")).one()


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_opening_a_store_again_changes_nothing(tmp_path: Path, name: str) -> None:
    """
    Arrange: a new store.
    Act: open it again.
    Assert: the base of the exported ids is the same, and no change is written.
    """
    base = call_store(build_settings(tmp_path / name).engine, read_base)

    again = build_settings(tmp_path / name)

    assert call_store(again.engine, read_base) == base
    assert list_changes(again) == []


@pytest.mark.parametrize("folders", [["a", "b", "c"], ["x", "x/y"]], ids=["siblings", "nested"])
@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize(("prefix", "suffix"), [("urn:data-atlas:", ":")])
def test_each_store_has_its_own_base(tmp_path: Path, folders: list[str], name: str, prefix: str, suffix: str) -> None:
    """
    Arrange: several new stores.
    Act: read the base of the exported ids of each.
    Assert: they all differ, and each has the form urn:data-atlas:<id>:.
    """
    bases = [call_store(build_settings(tmp_path / folder / name).engine, read_base) for folder in folders]

    assert len(set(bases)) == len(folders)
    assert all(base.startswith(prefix) and base.endswith(suffix) for base in bases)


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_a_new_store_counts_no_ranges(tmp_path: Path, name: str) -> None:
    """
    Arrange: a new store.
    Act: count its ranges.
    Assert: every count is zero.
    """
    settings = create_database(tmp_path / name)

    result = run_tool(settings, count_ranges)

    assert result == Counts(**dict.fromkeys(Counts.model_fields, 0))


def survey_apart(database: Path, location: str) -> Survey:
    return survey_location(build_settings(database), location)


def write_until_killed(database: Path, batch: int, writing: Event) -> None:
    store = build_settings(database).engine
    entities = [(f"name {index}", "thing", [f"alias {index}"]) for index in range(batch)]
    call_store(store, insert_entities, build_worker_agent(), entities)
    with store.begin() as connection:
        insert_entities(connection, build_worker_agent(), entities)
        writing.set()
        signal.pause()


@pytest.mark.parametrize(
    ("batch", "kills", "limit"), [pytest.param(50, 3, 60, id="large-batches"), pytest.param(7, 5, 60, id="small")]
)
@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_a_killed_writer_leaves_whole_batches(tmp_path: Path, name: str, batch: int, kills: int, limit: float) -> None:
    """
    Arrange: a process that stores a batch of entities and then is in the middle of the next one.
    Act: kill it with SIGKILL, several times, and open the store.
    Assert: the store has one whole batch for each kill, and every entity has its label and its history.
    """
    settings = create_database(tmp_path / name)
    context = multiprocessing.get_context("spawn")
    started: list[bool] = []

    for _ in range(kills):
        writing = context.Event()
        process = context.Process(target=write_until_killed, args=(settings.database, batch, writing))
        process.start()
        started.append(writing.wait(limit))
        process.kill()
        process.join()

    store = settings.engine
    entities = call_store(store, list_entities)
    assert started == [True] * kills
    assert len(entities) == kills * batch
    assert all(call_store(store, read_label, entity) for entity in entities)
    assert {len(call_store(store, read_history, entity)) for entity in entities} == {2}


@pytest.mark.parametrize(
    ("surveyed", "added", "processes", "paths"),
    [
        pytest.param({}, {"a.py": "a"}, 4, ["", "a.py"], id="first-survey"),
        pytest.param({"a.py": "a"}, {"b/c.md": "c"}, 2, ["", "a.py", "b", "b/c.md"], id="second-survey-of-two"),
        pytest.param({"a/b.py": "b"}, {"a/c.md": "c", "d.md": "d"}, 6, ["", "a", "a/b.py", "a/c.md", "d.md"], id="six"),
    ],
)
def test_parallel_surveys_of_one_location_make_one_entity_per_path(
    tmp_path: Path, surveyed: dict[str, str], added: dict[str, str], processes: int, paths: list[str]
) -> None:
    """
    Arrange: a location with new files. It was surveyed before in the cases that have earlier files.
    Act: survey it from several processes at the same time.
    Assert: every survey lists every file, and the store has one entity for each path.
    """
    settings, location = create_location(tmp_path, surveyed)
    settings.engine.dispose()
    if surveyed:
        survey_location(settings, str(location))
    write_files(location, added)

    with ProcessPoolExecutor(max_workers=processes, mp_context=multiprocessing.get_context("spawn")) as workers:
        outcomes = list(workers.map(partial(survey_apart, settings.database), [str(location)] * processes))

    store = settings.engine
    assert [each.result for each in outcomes] == [
        [Row(entry=entry) for entry in sorted({**surveyed, **added})]
    ] * processes
    assert sorted(call_store(store, read_label, entity) for entity in call_store(store, list_entities)) == [
        str(location.resolve() / path) for path in paths
    ]


def draw_entries() -> st.SearchStrategy[str]:
    return st.lists(st.text(alphabet="abcd", min_size=1, max_size=2), min_size=1, max_size=4).map("/".join)


def write_tree(location: Path, files: dict[str, bytes]) -> dict[Path, bytes]:
    written: dict[Path, bytes] = {}
    for name, data in files.items():
        path = location / name
        if path.is_dir() or not written.keys().isdisjoint(path.parents):
            continue
        write_files(location, {name: data})
        written[path] = data
    return written


def select_files(connection: Connection) -> dict[Path, tuple[Kind, str | None]]:
    return {
        Path(path): (kind, found)
        for path, kind, found in connection.execute(
            select(orm.File.path, orm.File.kind, Nullable(orm.Version.hash)).outerjoin(
                orm.Version, orm.Version.id == orm.File.version
            )
        )
    }


@hypothesis.settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.dictionaries(draw_entries(), st.binary(max_size=64), min_size=1, max_size=12))
def test_a_survey_stores_every_file_and_folder(
    tmp_path_factory: pytest.TempPathFactory, files: dict[str, bytes]
) -> None:
    """
    Arrange: a generated tree of files with random bytes.
    Act: survey the tree.
    Assert: each file has one row with its hash, and the location and each folder on the way have one row without one.
    """
    settings, location = create_location(tmp_path_factory.mktemp("tree").resolve(), {})
    written = write_tree(location, files)

    survey_location(settings, str(location))

    folders = {folder for path in written for folder in path.parents if folder.is_relative_to(location)}
    assert call_store(settings.engine, select_files) == {
        **dict.fromkeys(folders, (Kind.DIRECTORY, None)),
        **{path: (Kind.FILE, sha256(data).hexdigest()) for path, data in written.items()},
    }
