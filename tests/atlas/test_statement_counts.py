from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import Connection, event, insert, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.rows import execute_each
from agent_skills_mcp.atlas.export.graph import build_graph
from agent_skills_mcp.atlas.models.extraction import Leased, Stage
from agent_skills_mcp.atlas.models.inventory import Reason, Survey, Tag
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.entities import get_entities, get_mentions, merge_entities, search_entities
from agent_skills_mcp.atlas.tools.extraction import count_ranges, revise
from agent_skills_mcp.atlas.tools.inventory import list_inventory, tag_inventory

from .files import create_location, survey_files, write_files, write_pair
from .ranges import build_match, lease_next_range
from .tools import build_settings, call_store, create_database, run_tool
from .writes import create_entities

parametrize_sizes = pytest.mark.parametrize(("small", "large"), [pytest.param(3, 300, id="3-and-300")])


def count_statements(settings: Settings, act: Callable[[], object]) -> int:
    sent: list[str] = []

    def keep(_connection: Connection, _cursor: object, statement: str, *_rest: object) -> None:
        sent.append(statement)

    engine = settings.engine
    event.listen(engine, "before_cursor_execute", keep)
    try:
        act()
    finally:
        event.remove(engine, "before_cursor_execute", keep)
    return len(sent)


def build_contents(count: int, word: str = "first") -> dict[str, str]:
    return {f"folder {number % 3}/{number}/README.md": f"{word} {number}\n" for number in range(count)}


def store_items(connection: Connection, entity: int, marks: int) -> None:
    """Match one item of each text file to the entity. Each item has the same number of marks."""
    chunks = list(connection.scalars(select(orm.Chunk.id).where(orm.Chunk.stage == Stage.MARK)))
    connection.execute(update(orm.Chunk).values(stage=Stage.DONE))
    execute_each(
        connection, insert(orm.Lease), [{"id": number, "chunk": number, "held_until": 0.0} for number in chunks]
    )
    execute_each(
        connection,
        insert(orm.Item),
        [
            {
                "id": number,
                "chunk": number,
                "lease": number,
                "name": "ledger",
                "committed": True,
                "entity": entity,
                "decided_in": number,
            }
            for number in chunks
        ],
    )
    execute_each(
        connection,
        insert(orm.Mention),
        [
            {"item": number, "lease": number, "start": mark, "stop": mark + 1, "line": 1, "quote": "ledger"}
            for number in chunks
            for mark in range(marks)
        ],
    )


def create_mentioned(folder: Path, files: int, marks: int) -> tuple[Settings, int, int]:
    settings, _ = survey_files(folder, build_contents(files))
    store = settings.engine
    entity, other = create_entities(store, [("ledger", "a table"), ("orders", "a file")])
    call_store(store, store_items, entity, marks)
    return settings, entity, other


@parametrize_sizes
def test_first_survey_sends_the_same_number_of_statements(tmp_path: Path, small: int, large: int) -> None:
    """
    Arrange: a folder with a few files and a folder with many files, each with an empty database.
    Act: survey each folder.
    Assert: every file is new, and both surveys send the same number of statements.
    """

    def survey_first(size: int) -> int:
        settings, location = create_location(tmp_path / str(size), build_contents(size))
        surveys: list[Survey] = []
        sent = count_statements(settings, lambda: surveys.append(run_tool(settings, list_inventory, str(location))))
        assert [len(each.result) for each in surveys] == [size]
        return sent

    assert survey_first(small) == survey_first(large)


@parametrize_sizes
@pytest.mark.parametrize("names", [("README.md", "readme.md")])
def test_surveys_of_pairs_send_the_same_number_of_statements(
    tmp_path: Path, small: int, large: int, names: tuple[str, str]
) -> None:
    """
    Arrange: a folder with a few pairs of files whose names differ in letter case only, and one with many pairs.
    Act: survey each folder twice.
    Assert: every file is listed, and the surveys of both folders send the same number of statements.
    """

    def survey_twice(size: int) -> list[int]:
        contents = {f"{number}/{name}": f"{name} {number}" for number in range(size) for name in names}
        settings, location = create_database(tmp_path / f"{size}.sqlite3"), write_pair(tmp_path / str(size), contents)
        surveys: list[Survey] = []
        sent = [
            count_statements(settings, lambda: surveys.append(run_tool(settings, list_inventory, str(location))))
            for _ in range(2)
        ]
        assert [len(each.result) for each in surveys] == [len(contents)] * 2
        return sent

    assert survey_twice(small) == survey_twice(large)


@parametrize_sizes
@pytest.mark.parametrize("word", ["first", "second"])
def test_next_survey_sends_the_same_number_of_statements(tmp_path: Path, small: int, large: int, word: str) -> None:
    """
    Arrange: a surveyed folder with a few files and one with many files. The files keep their text or get another.
    Act: survey each folder again.
    Assert: both surveys send the same number of statements.
    """

    def survey_again(size: int) -> int:
        settings, location = survey_files(tmp_path / str(size), build_contents(size))
        write_files(location, build_contents(size, word))
        return count_statements(settings, lambda: run_tool(settings, list_inventory, str(location)))

    assert survey_again(small) == survey_again(large)


@parametrize_sizes
@pytest.mark.parametrize("reason", [Reason.SOURCE])
def test_tags_send_the_same_number_of_statements(tmp_path: Path, small: int, large: int, reason: Reason) -> None:
    """
    Arrange: a surveyed folder with a few files and one with many files.
    Act: tag every file of each folder in one call.
    Assert: both calls send the same number of statements.
    """

    def tag_all(size: int) -> int:
        contents = build_contents(size)
        settings, location = survey_files(tmp_path / str(size), contents)
        tags = [Tag(entry=entry, reason=reason) for entry in contents]
        return count_statements(settings, lambda: run_tool(settings, tag_inventory, str(location), tags))

    assert tag_all(small) == tag_all(large)


@parametrize_sizes
def test_status_sends_the_same_number_of_statements(tmp_path: Path, small: int, large: int) -> None:
    """
    Arrange: a surveyed folder with a few files and one with many files. One file of each has leased ranges.
    Act: ask for the status of each.
    Assert: both calls send the same number of statements.
    """

    def ask_status(size: int) -> int:
        settings, _ = survey_files(tmp_path / str(size), build_contents(size))
        lease_next_range(settings)
        return count_statements(settings, lambda: run_tool(settings, count_ranges))

    assert ask_status(small) == ask_status(large)


@parametrize_sizes
def test_lease_that_skips_files_sends_the_same_number_of_statements(tmp_path: Path, small: int, large: int) -> None:
    """
    Arrange: a surveyed folder with a few files and one with many files. Only the last file is still on the disk.
    Act: lease a range of each.
    Assert: the range is of the last file, and both calls send the same number of statements.
    """

    def lease_last(size: int) -> int:
        contents = build_contents(size)
        settings, location = survey_files(tmp_path / str(size), contents)
        *gone, last = sorted(contents, key=lambda entry: (len(Path(entry).parts), entry))
        for entry in gone:
            (location / entry).unlink()
        leased: list[Leased] = []
        sent = count_statements(settings, lambda: leased.append(lease_next_range(settings)))
        assert [each.path for each in leased] == [str(location / last)]
        return sent

    assert lease_last(small) == lease_last(large)


@parametrize_sizes
@pytest.mark.parametrize("name", ["long.txt"])
def test_lease_of_a_long_file_sends_the_same_number_of_statements(
    tmp_path: Path, small: int, large: int, name: str
) -> None:
    """
    Arrange: a surveyed file with a few ranges and one with many ranges.
    Act: lease the first range of each.
    Assert: the file is cut into all its ranges, and both calls send the same number of statements.
    """

    def lease_first(size: int) -> int:
        settings, _ = survey_files(tmp_path / str(size), {name: "ledger 01\n" * size}, range_max=10)
        sent = count_statements(settings, lambda: lease_next_range(settings))
        status = run_tool(settings, count_ranges)
        assert (status.held, status.not_leased) == (1, size - 1)
        return sent

    assert lease_first(small) == lease_first(large)


@parametrize_sizes
@pytest.mark.parametrize("name", ["README.md"])
def test_search_sends_the_same_number_of_statements(tmp_path: Path, small: int, large: int, name: str) -> None:
    """
    Arrange: a few files and many files with the same name in different folders, all surveyed.
    Act: search for that name.
    Assert: every file is found, and both searches send the same number of statements.
    """

    def search_name(size: int) -> int:
        settings, _ = survey_files(tmp_path / str(size), build_contents(size))
        assert len(run_tool(settings, search_entities, name).result) == size
        return count_statements(settings, lambda: run_tool(settings, search_entities, name).result)

    assert search_name(small) == search_name(large)


@parametrize_sizes
def test_lookup_of_mentions_sends_the_same_number_of_statements(tmp_path: Path, small: int, large: int) -> None:
    """
    Arrange: an entity with a mention in each of a few files, and one with a mention in each of many files.
    Act: ask for the mentions of each.
    Assert: every mention is in the reply, and both calls send the same number of statements.
    """

    def ask_mentions(size: int) -> int:
        settings, entity, _ = create_mentioned(tmp_path / str(size), files=size, marks=1)
        assert len(run_tool(settings, get_mentions, [entity]).result) == size
        return count_statements(settings, lambda: run_tool(settings, get_mentions, [entity]).result)

    assert ask_mentions(small) == ask_mentions(large)


@parametrize_sizes
def test_lookup_of_entities_sends_the_same_number_of_statements(tmp_path: Path, small: int, large: int) -> None:
    """
    Arrange: a store with a few entities and one with many.
    Act: ask for all of them in one call.
    Assert: every entity is in the reply, and both calls send the same number of statements.
    """

    def ask_entities(size: int) -> int:
        settings = build_settings(tmp_path / str(size) / "atlas.sqlite3")
        made = create_entities(settings.engine, [(f"name {n}", "a") for n in range(size)])
        assert [each.id for each in run_tool(settings, get_entities, made).result] == made
        return count_statements(settings, lambda: run_tool(settings, get_entities, made).result)

    assert ask_entities(small) == ask_entities(large)


@parametrize_sizes
@pytest.mark.parametrize("item", [1])
def test_a_match_of_many_marks_sends_the_same_number_of_statements(
    tmp_path: Path, small: int, large: int, item: int
) -> None:
    """
    Arrange: a finished item with a few marks and one with many marks.
    Act: match each item with another entity.
    Assert: the other entity has every mention, and both calls send the same number of statements.
    """

    def match_other(size: int) -> int:
        settings, _, other = create_mentioned(tmp_path / str(size), files=1, marks=size)
        sent = count_statements(settings, lambda: run_tool(settings, revise, [build_match(item, other)]).result)
        assert len(run_tool(settings, get_mentions, [other]).result) == size
        return sent

    assert match_other(small) == match_other(large)


@parametrize_sizes
def test_merge_sends_the_same_number_of_statements(tmp_path: Path, small: int, large: int) -> None:
    """
    Arrange: an entity with a few mentions and one with many mentions, and another entity for each to merge with.
    Act: merge the two entities.
    Assert: the kept entity has every mention, and both merges send the same number of statements.
    """

    def merge_both(size: int) -> int:
        settings, entity, other = create_mentioned(tmp_path / str(size), files=size, marks=1)
        sent = count_statements(settings, lambda: run_tool(settings, merge_entities, [entity, other]))
        assert len(run_tool(settings, get_mentions, [entity]).result) == size
        return sent

    assert merge_both(small) == merge_both(large)


@parametrize_sizes
def test_export_sends_the_same_number_of_statements(tmp_path: Path, small: int, large: int) -> None:
    """
    Arrange: a surveyed folder with a few files and one with many files.
    Act: build the graph of each.
    Assert: both exports send the same number of statements.
    """

    def export_all(size: int) -> int:
        settings, _ = survey_files(tmp_path / str(size), build_contents(size))
        return count_statements(settings, lambda: call_store(settings.engine, build_graph))

    assert export_all(small) == export_all(large)
