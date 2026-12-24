import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Connection, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.errors import FileMissing, PathTaken
from agent_skills_mcp.atlas.inventory.survey import create_entries
from agent_skills_mcp.atlas.mcp import (
    commit_range,
    count_ranges,
    edit_entity,
    get_mentions,
    mark_range,
    merge_entities,
    resolve_range,
    revise_decisions,
    search_entities,
    tag_inventory,
)
from agent_skills_mcp.atlas.models.changes import build_server_agent
from agent_skills_mcp.atlas.models.inventory import Checked, Kind, Reason, State, Tag

from .files import create_location, run_git, survey_files, write_files
from .ranges import build_create, build_match, lease_every_range, lease_next_range
from .reads import Filed, list_aliases, list_rows, read_inventory
from .tools import call_store, open_store, run_tool, survey_location
from .writes import create_entities, create_loose_entity, create_store, end_leases


def list_texts(database: Path) -> list[str]:
    return [each.text for each in lease_every_range(database)]


def select_states(connection: Connection) -> dict[str, State | None]:
    return dict(connection.execute(select(orm.File.path, orm.File.state)).all())


def read_state(database: Path, path: Path) -> State | None:
    return call_store(open_store(database), select_states)[str(path.absolute())]


@pytest.mark.parametrize(
    ("name", "contents"), [pytest.param("x.txt", ["first ledger\n", "second\n", "third\n"], id="edited-twice")]
)
def test_an_edited_file_is_read_again_after_each_unfinished_lease(
    tmp_path: Path, name: str, contents: list[str]
) -> None:
    """
    Arrange: a file that is edited and surveyed again two times, each time after a lease on it ended unfinished.
    Act: lease every range.
    Assert: each lease had the text of its survey, and nothing else is open or counted as changed.
    """
    database, location = create_location(tmp_path, {})
    read: list[list[str]] = []
    for content in contents:
        write_files(location, {name: content})
        survey_location(database, str(location))
        read.append(list_texts(database))
        end_leases(database)

    counts = run_tool(database, count_ranges)

    assert read == [[content] for content in contents]
    assert (counts.not_leased, counts.files_changed) == (1, 0)


@pytest.mark.parametrize(("name", "target"), [("l", "t.txt")])
def test_a_link_that_becomes_a_file_with_the_same_bytes_is_leased(tmp_path: Path, name: str, target: str) -> None:
    """
    Arrange: a surveyed link, then a normal file in its place whose text is the target of the link.
    Act: survey again and lease every range.
    Assert: the text of the file is leased.
    """
    database, location = create_location(tmp_path, {})
    (location / name).symlink_to(target)
    survey_location(database, str(location))
    (location / name).unlink()
    write_files(location, {name: target})

    survey_location(database, str(location))

    assert list_texts(database) == [target]


@pytest.mark.parametrize(("name", "target"), [("l", "t.txt")])
def test_a_file_that_becomes_a_link_with_the_same_bytes_is_not_changed(tmp_path: Path, name: str, target: str) -> None:
    """
    Arrange: a surveyed file, then a link in its place whose target is the text of the file.
    Act: survey again and lease every range.
    Assert: nothing is leased, and the file does not count as changed.
    """
    database, location = survey_files(tmp_path, {name: target})
    (location / name).unlink()
    (location / name).symlink_to(target)

    survey_location(database, str(location))

    assert list_texts(database) == []
    assert run_tool(database, count_ranges).files_changed == 0


@pytest.mark.parametrize("order", [("r", "."), (".", "r")], ids=["inner-first", "outer-first"])
@pytest.mark.parametrize(("outer", "inner"), [({"a.txt": "outer"}, {"b.txt": "inner"})])
def test_a_survey_leaves_the_files_of_a_repository_that_git_did_not_enter(
    tmp_path: Path, order: tuple[str, str], outer: dict[str, str], inner: dict[str, str]
) -> None:
    """
    Arrange: a git repository inside another one.
    Act: survey both, in either order.
    Assert: the files of both are leased.
    """
    database, location = create_location(tmp_path, outer)
    write_files(location / max(order), inner)
    for each in order:
        run_git(location / each, "init", "-q")

    for each in order:
        survey_location(database, str(location / each))

    assert sorted(list_texts(database)) == sorted([*outer.values(), *inner.values()])


@pytest.mark.parametrize("contents", [{"a.txt": "a", "c/.gitignore": "*.log\n", "c/b.txt": "b"}])
@pytest.mark.parametrize("closed", ["c", "c/.gitignore"])
@pytest.mark.parametrize("file", ["c/b.txt"])
def test_a_known_file_in_a_closed_folder_is_unreadable(
    user_path: Path, close_path: Callable[[Path], Callable[[], None]], contents: dict[str, str], closed: str, file: str
) -> None:
    """
    Arrange: a surveyed folder, then a folder in it or the rules of that folder closed.
    Act: survey again.
    Assert: the known file below it is unreadable, and the count names it.
    """
    database, location = survey_files(user_path, contents)
    close_path(location / closed)

    survey_location(database, str(location))

    found = call_store(open_store(database), select_states)
    assert found[str(location.resolve() / file)] == State.UNREADABLE
    assert run_tool(database, count_ranges).files_unreadable == list(found.values()).count(State.UNREADABLE)


@pytest.mark.parametrize(
    ("text", "label", "descriptions"), [("see ledger\n", "ledger", ["a first guess", "a table of postings"])]
)
def test_the_entity_of_a_lost_lease_is_not_found_after_the_next_decision(
    tmp_path: Path, text: str, label: str, descriptions: list[str]
) -> None:
    """
    Arrange: a range at stage resolve.
    Act: under one lease after the other, create an entity for its item.
    Assert: a search finds only the last one.
    """
    database, _ = survey_files(tmp_path, {f"{label}s.txt": text})
    leased = lease_next_range(database)
    [item] = run_tool(database, mark_range, leased.range, [f"text={label}"])
    run_tool(database, commit_range, leased.range)
    for description in descriptions:
        end_leases(database)
        leased = lease_next_range(database)
        run_tool(database, resolve_range, leased.range, [build_create(item.id, label, description)])

    found = run_tool(database, search_entities, label)

    assert [each.description for each in found] == descriptions[-1:]


@pytest.mark.parametrize(
    ("kept", "gone"), [(("ledger", "table of postings"), ("stock", "table of goods"))], ids=["two-tables"]
)
def test_a_kept_entity_can_take_the_terms_of_the_merged_one(
    tmp_path: Path, kept: tuple[str, str], gone: tuple[str, str]
) -> None:
    """
    Arrange: two entities, merged.
    Act: give the kept one the label and the description that the other one had.
    Assert: it has them.
    """
    store = create_store(tmp_path)
    database = Path(tmp_path / "atlas.sqlite3")
    ids = create_entities(store, [kept, gone])
    run_tool(database, merge_entities, ids)

    found = run_tool(database, edit_entity, ids[0], label=gone[0], description=gone[1])

    assert (found.id, found.label, found.description) == (ids[0], *gone)


@pytest.mark.parametrize(
    ("entities", "aliases"),
    [
        ([("stock", "goods"), ("ledger", "table of postings"), ("ledger", "book")], ["ledger"]),
        ([("ledger", "goods"), ("ledger", "table of postings"), ("ledger", "book")], []),
    ],
    ids=["two-share-a-name", "all-share-a-name"],
)
def test_entities_with_the_same_name_merge_in_one_call(
    tmp_path: Path, entities: list[tuple[str, str]], aliases: list[str]
) -> None:
    """
    Arrange: three entities. Some have the same name.
    Act: merge them in one call.
    Assert: the kept entity has each name once.
    """
    store = create_store(tmp_path)
    ids = create_entities(store, entities)

    found = run_tool(tmp_path / "atlas.sqlite3", merge_entities, ids)

    assert (found.id, found.aliases) == (ids[0], aliases)
    assert call_store(store, list_aliases, ids[0]) == aliases


@pytest.mark.parametrize("names", [["ledger", "stock", "orders"]])
@pytest.mark.parametrize("description", ["a table"])
def test_a_match_on_the_oldest_id_of_a_merged_chain_lands_on_the_last_target(
    tmp_path: Path, names: list[str], description: str
) -> None:
    """
    Arrange: a finished file with three entities, merged one after another into a lower id.
    Act: revise a mention with the id that was merged first.
    Assert: the decision and every mention stand on the entity that is left.
    """
    database, _ = survey_files(tmp_path, {"names.txt": " ".join(names)})
    leased = lease_next_range(database)
    items = [each.id for each in run_tool(database, mark_range, leased.range, [f"text={name}" for name in names])]
    run_tool(database, commit_range, leased.range)
    decisions = [build_create(item, name, description) for item, name in zip(items, names, strict=True)]
    lowest, middle, first = [
        each.entity for each in run_tool(database, resolve_range, leased.range, [*decisions]).decided
    ]
    run_tool(database, commit_range, leased.range)
    run_tool(database, merge_entities, [middle, first])
    run_tool(database, merge_entities, [lowest, middle])

    [decided] = run_tool(database, revise_decisions, [build_match(items[-1], first)])

    assert (decided.entity, decided.redirected_from) == (lowest, first)
    assert sorted(each.quote for each in run_tool(database, get_mentions, [lowest])) == sorted(names)


@pytest.mark.parametrize(("contents", "gone", "reason"), [({"x.txt": "x", "y.txt": "y"}, "x.txt", Reason.DOC)])
def test_a_reason_for_a_file_that_a_lease_found_missing_is_stored(
    tmp_path: Path, contents: dict[str, str], gone: str, reason: Reason
) -> None:
    """
    Arrange: a surveyed folder. One file is deleted, and then every range is leased.
    Act: send the reason of the deleted file.
    Assert: it is stored, and only the other file is asked for.
    """
    database, location = survey_files(tmp_path, contents)
    (location / gone).unlink()
    lease_every_range(database)
    rest = sorted(contents.keys() - {gone})

    checked = run_tool(database, tag_inventory, str(location), [Tag(entry=gone, reason=reason)])

    assert checked == Checked(done=False, missing=rest, extra=[], repeated=[], unopened=[])
    assert Filed(entry=gone, reason=reason) in read_inventory(database, location)


@pytest.mark.parametrize("description", ["directory in the inventory"])
@pytest.mark.parametrize(("name", "text", "below"), [("x", "a file", "x/y.txt")])
def test_a_file_that_becomes_a_folder_does_not_take_the_terms_of_an_entity(
    tmp_path: Path, name: str, text: str, below: str, description: str
) -> None:
    """
    Arrange: a surveyed file, an entity with its path as label and the description of a folder, and then a folder in
    the place of the file.
    Act: survey again.
    Assert: the survey is refused, and no table changed.
    """
    database, location = survey_files(tmp_path, {name: text})
    store = open_store(database)
    create_loose_entity(store, str(location.resolve() / name), description)
    (location / name).unlink()
    write_files(location, {below: text})
    before = call_store(store, list_rows)

    with pytest.raises(PathTaken):
        survey_location(database, str(location))

    assert call_store(store, list_rows) == before


@pytest.mark.parametrize(("name", "text", "directive"), [("x.txt", "see ledger\n", "text=ledger")])
def test_a_pipe_in_the_place_of_a_file_is_a_missing_file(tmp_path: Path, name: str, text: str, directive: str) -> None:
    """
    Arrange: a leased file, and then a named pipe in its place that nobody writes to.
    Act: mark a name in the range and survey again.
    Assert: the mark says that the file is gone, the survey ends, and the file counts as missing.
    """
    database, location = survey_files(tmp_path, {name: text})
    leased = lease_next_range(database)
    (location / name).unlink()
    os.mkfifo(location / name)

    with pytest.raises(FileMissing):
        run_tool(database, mark_range, leased.range, [directive])
    survey_location(database, str(location))

    assert run_tool(database, count_ranges).files_missing == 1


@pytest.mark.parametrize(("name", "inside", "text"), [("x", "x/y.txt", "text")])
def test_a_folder_that_becomes_a_file_is_leased(tmp_path: Path, name: str, inside: str, text: str) -> None:
    """
    Arrange: a surveyed folder in a location, and then a file in its place.
    Act: survey again.
    Assert: the file is listed and leased, and the file that was in the folder is missing.
    """
    database, location = survey_files(tmp_path, {inside: inside})
    (location / inside).unlink()
    (location / name).rmdir()
    write_files(location, {name: text})

    survey_location(database, str(location))

    assert list_texts(database) == [text]
    assert (read_state(database, location / name), read_state(database, location / inside)) == (
        State.LISTED,
        State.MISSING,
    )


@pytest.mark.parametrize(("folder", "file"), [("x", "x/y.txt")])
def test_a_deleted_folder_has_no_state(tmp_path: Path, folder: str, file: str) -> None:
    """
    Arrange: a surveyed folder in a location, and then the folder deleted.
    Act: survey again.
    Assert: its file is missing, and the folder itself has no state.
    """
    database, location = survey_files(tmp_path, {file: file})
    (location / file).unlink()
    (location / folder).rmdir()

    survey_location(database, str(location))

    assert (read_state(database, location / folder), read_state(database, location / file)) == (None, State.MISSING)


@pytest.mark.parametrize("state", list(State))
@pytest.mark.parametrize("name", ["x.txt"])
def test_a_file_whose_text_is_the_name_of_a_state_is_leased(tmp_path: Path, name: str, state: State) -> None:
    """
    Arrange: a surveyed file whose whole text is the name of a state.
    Act: lease every range and commit the mark stage.
    Assert: the text is leased, and the commit is taken.
    """
    database, _ = survey_files(tmp_path, {name: state.value})

    [leased] = lease_every_range(database)
    run_tool(database, commit_range, leased.range)

    assert leased.text == state.value


def test_the_root_folder_gets_no_empty_name(tmp_path: Path) -> None:
    """
    Arrange: a new store.
    Act: create the entry of the root folder.
    Assert: it has no alias, because its path has no file name.
    """
    store = create_store(tmp_path)

    entries = call_store(store, create_entries, build_server_agent(), {Path(os.sep): Kind.DIRECTORY}, datetime.now(UTC))

    assert call_store(store, list_aliases, entries[Path(os.sep)]) == []
