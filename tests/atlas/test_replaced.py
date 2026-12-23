import shutil
from concurrent.futures import ThreadPoolExecutor, wait
from functools import partial
from itertools import groupby
from pathlib import Path
from threading import Event

import pytest

from agent_skills_mcp.atlas import git
from agent_skills_mcp.atlas.chunks import FileChanged, Stage
from agent_skills_mcp.atlas.decisions import Match, Matched
from agent_skills_mcp.atlas.editing import Create
from agent_skills_mcp.atlas.inventory import Reason, Row
from agent_skills_mcp.atlas.leasing import NothingLeft
from agent_skills_mcp.atlas.log import list_changes
from agent_skills_mcp.atlas.lookup import Found
from agent_skills_mcp.atlas.mcp import (
    commit_range,
    count_ranges,
    edit_entity,
    get_entities,
    get_mentions,
    lease_range,
    list_inventory,
    mark_range,
    resolve_range,
    tag_inventory,
)
from agent_skills_mcp.atlas.places import find_inventoried
from agent_skills_mcp.atlas.records import EntityValue, Statement, build_server_agent
from agent_skills_mcp.atlas.tagging import Checked, Tag
from agent_skills_mcp.atlas.vocabulary import Start

from .reads import Step, drop_tables, read_history, write_edits
from .tools import call_store, open_store, run_tool

type Content = str | dict[str, str]


def survey_files(tmp_path: Path, files: dict[str, str]) -> tuple[Path, Path]:
    database, repo = tmp_path / "atlas.sqlite3", tmp_path / "repo"
    write_files(repo, files)
    run_tool(database, list_inventory, str(repo))
    return database, repo


def write_files(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def remove_path(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def replace_path(path: Path, content: Content) -> None:
    remove_path(path)
    match content:
        case str():
            write_files(path.parent, {path.name: content})
        case dict():
            path.mkdir(parents=True)
            write_files(path, content)


def describe_content(content: Content) -> tuple[Start, str]:
    match content:
        case str():
            return Start.FILE, "file in the inventory"
        case dict():
            return Start.DIRECTORY, "directory in the inventory"


def find_entity(database: Path, path: Path) -> str:
    store = open_store(database)
    found = call_store(store, find_inventoried, str(path.resolve()))
    assert found is not None
    return found


def read_steps(database: Path, entity: str) -> list[Step]:
    store = open_store(database)
    return call_store(store, read_history, entity)


def list_kinds(step: Step) -> list[Start]:
    return [Start(value) for each in step.statements for value in list_statement_kinds(each)]


def list_statement_kinds(statement: Statement) -> list[str]:
    match statement:
        case Statement(property=Start.INSTANCE_OF, value=EntityValue(id=found)):
            return [found]
        case _:
            return []


def filter_statements(step: Step, prop: Start) -> list[Statement]:
    return [each for each in step.statements if each.property == prop]


def create_entity(database: Path, label: str, description: str) -> str:
    store = open_store(database)
    [entity] = write_edits(store, build_server_agent(), [Create(label=label, description=description)])
    return entity


def finish_range(database: Path, directive: str, entity: str) -> None:
    leased = run_tool(database, lease_range)
    items = run_tool(database, mark_range, leased.range, [directive])
    run_tool(database, commit_range, leased.range)
    run_tool(
        database, resolve_range, leased.range, [Matched(match=Match(item=each.id, entity=entity)) for each in items]
    )
    run_tool(database, commit_range, leased.range)


def read_aliases(database: Path, entity: str) -> list[str]:
    [found] = run_tool(database, get_entities, [entity])
    match found:
        case Found(aliases=held):
            return held


def drop_listings(database: Path) -> None:
    call_store(open_store(database), drop_tables, "latest_listing", "alembic_version")


def build_reply(missing: list[str]) -> Checked:
    return Checked(done=not missing, missing=missing, extra=[], repeated=[], unopened=[])


def parametrize_lister(name: str) -> pytest.MarkDecorator:
    return pytest.mark.parametrize("lister", [name])


@parametrize_lister(git.find_listing.__name__)
@pytest.mark.parametrize(
    ("files", "ignored", "expected", "blocked", "limit"),
    [
        pytest.param(
            {".gitignore": "", "a.py": "a"}, {".gitignore": "a.py\n"}, [".gitignore"], 0.5, 30, id="newly-ignored"
        )
    ],
)
def test_an_older_listing_never_replaces_a_newer_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    lister: str,
    files: dict[str, str],
    ignored: dict[str, str],
    expected: list[str],
    blocked: float,
    limit: float,
) -> None:
    """
    Arrange: a surveyed folder, and a survey that is held after it listed the disk.
    Act: ignore a file, start a second survey while the first is held, then let the first one go on.
    Assert: the second survey waits for the first, and inventory_tag asks only for the files of the second listing.
    """
    database, repo = survey_files(tmp_path, files)
    listed, released = Event(), Event()
    original = git.find_listing

    def hold_listing(location: Path) -> git.Listing:
        found = original(location)
        if not listed.is_set():
            listed.set()
            assert released.wait(limit)
        return found

    monkeypatch.setattr(git, lister, hold_listing)
    with ThreadPoolExecutor() as running:
        first = running.submit(partial(run_tool, database, list_inventory), str(repo))
        try:
            started = listed.wait(limit)
            write_files(repo, ignored)
            second = running.submit(partial(run_tool, database, list_inventory), str(repo))
            waiting = wait([second], timeout=blocked).not_done
        finally:
            released.set()
        first.result(limit)
        second.result(limit)

    assert started
    assert waiting == {second}
    assert run_tool(database, tag_inventory, str(repo), []) == build_reply(expected)


@pytest.mark.parametrize(
    ("name", "place", "parents"),
    [
        pytest.param("thing", "repo", 1, id="surveyed-from-above"),
        pytest.param("thing", "repo/thing", 0, id="surveyed-itself"),
    ],
)
@pytest.mark.parametrize("alias", ["nickname"])
@pytest.mark.parametrize(
    "contents",
    [
        pytest.param([{"a.py": "a"}, "text", {"a.py": "a"}], id="folder-file-folder"),
        pytest.param(["text", {"a.py": "a"}], id="file-folder"),
        pytest.param(["text", {"a.py": "a"}, "text", {"b.py": "b"}, "other"], id="file-folder-repeated"),
        pytest.param([{"a.py": "a"}, "text", "other"], id="folder-file-edited"),
    ],
)
def test_a_path_that_changes_kind_keeps_its_entity_and_history(
    tmp_path: Path, name: str, place: str, parents: int, alias: str, contents: list[Content]
) -> None:
    """
    Arrange: a surveyed path, with an alias that an agent added.
    Act: replace the path with each content in turn and survey after each, from the folder above or the path itself.
    Assert: it stays one entity with its alias. Every step of its history has one kind, and a content hash only as a
    file. The kinds and the descriptions in the history are those of the contents, in order.
    """
    database, path, location = tmp_path / "atlas.sqlite3", tmp_path / "repo" / name, tmp_path / place
    replace_path(path, contents[0])
    run_tool(database, list_inventory, str(location))
    entity = find_entity(database, path)
    run_tool(database, edit_entity, entity, aliases=[alias])

    for content in contents[1:]:
        replace_path(path, content)
        run_tool(database, list_inventory, str(location))

    history = read_steps(database, entity)
    expected = [found for found, _ in groupby(describe_content(each) for each in contents)]
    assert find_entity(database, path) == entity
    assert read_aliases(database, entity) == sorted([alias, name])
    assert [found for found, _ in groupby(list_kinds(step) for step in history)] == [[kind] for kind, _ in expected]
    assert [found for found, _ in groupby(step.description for step in history)] == [text for _, text in expected]
    assert [len(filter_statements(step, Start.CONTENT_HASH)) for step in history] == [
        int(list_kinds(step) == [Start.FILE]) for step in history
    ]
    assert {len(filter_statements(step, Start.PART_OF)) for step in history} == {parents}


def parametrize_replaced_files() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("name", "folder", "limit", "text", "directive", "label", "description"),
        [("thing", {"b.py": ""}, "5", "acct\nmore\n", "text=acct", "ledger", "table of postings")],
    )


def create_half_finished_file(
    base: Path, name: str, folder: dict[str, str], text: str, directive: str, label: str, description: str
) -> tuple[Path, Path, str]:
    database, repo = survey_files(base, {f"{name}/{each}": found for each, found in folder.items()})
    replace_path(repo / name, text)
    run_tool(database, list_inventory, str(repo))
    entity = create_entity(database, label, description)
    finish_range(database, directive, entity)
    return database, repo, entity


@parametrize_replaced_files()
def test_a_half_finished_file_that_turns_into_a_folder_keeps_its_mention_and_leases_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    folder: dict[str, str],
    limit: str,
    text: str,
    directive: str,
    label: str,
    description: str,
) -> None:
    """
    Arrange: a folder replaced by a file of two ranges, the first of them finished with a mention.
    Act: replace the file with the folder and survey.
    Assert: the mention stays, and nothing is left to lease.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database, repo, entity = create_half_finished_file(tmp_path, name, folder, text, directive, label, description)
    before = run_tool(database, get_mentions, [entity])

    replace_path(repo / name, folder)
    run_tool(database, list_inventory, str(repo))

    assert before
    assert run_tool(database, get_mentions, [entity]) == before
    with pytest.raises(NothingLeft):
        run_tool(database, lease_range)


@parametrize_replaced_files()
@pytest.mark.parametrize("rest", ["more\n"])
def test_a_file_that_was_a_folder_for_a_while_goes_on_with_its_ranges(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    folder: dict[str, str],
    limit: str,
    text: str,
    directive: str,
    label: str,
    description: str,
    rest: str,
) -> None:
    """
    Arrange: a file of two ranges, the first of them finished with a mention, surveyed while a folder was in its place.
    Act: bring the same file back, survey and lease.
    Assert: the mention stays, and only the second range is handed out.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database, repo, entity = create_half_finished_file(tmp_path, name, folder, text, directive, label, description)
    before = run_tool(database, get_mentions, [entity])
    replace_path(repo / name, folder)
    run_tool(database, list_inventory, str(repo))

    replace_path(repo / name, text)
    run_tool(database, list_inventory, str(repo))
    leased = run_tool(database, lease_range)

    assert before
    assert run_tool(database, get_mentions, [entity]) == before
    assert (leased.stage, leased.text) == (Stage.MARK, rest)
    with pytest.raises(NothingLeft):
        run_tool(database, lease_range)


def parametrize_kind_changes() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("first", "second", "listed"),
        [
            pytest.param({"a.py": "a", "b/c.py": "c"}, "text", ["."], id="folder-to-file"),
            pytest.param("text", {"a.py": "a", "b/c.py": "c"}, ["a.py", "b/c.py"], id="file-to-folder"),
        ],
    )


def replace_surveyed_location(folder: Path, first: Content, second: Content) -> tuple[Path, Path]:
    database, location = folder / "atlas.sqlite3", folder / "repo"
    replace_path(location, first)
    run_tool(database, list_inventory, str(location))
    replace_path(location, second)
    return database, location


@parametrize_kind_changes()
def test_a_location_that_changes_kind_asks_only_for_what_is_there(
    tmp_path: Path, first: Content, second: Content, listed: list[str]
) -> None:
    """
    Arrange: a surveyed location that is then replaced by the other kind.
    Act: survey it again.
    Assert: the survey and inventory_tag ask for the new entries only.
    """
    database, location = replace_surveyed_location(tmp_path, first, second)

    rows = run_tool(database, list_inventory, str(location)).result

    assert rows == [Row(entry=entry) for entry in listed]
    assert run_tool(database, tag_inventory, str(location), []) == build_reply(listed)


@parametrize_kind_changes()
@pytest.mark.parametrize("reason", [Reason.SOURCE])
def test_tags_for_a_location_that_changed_kind_complete_the_inventory(
    tmp_path: Path, first: Content, second: Content, listed: list[str], reason: Reason
) -> None:
    """
    Arrange: a surveyed location that is replaced by the other kind and surveyed again.
    Act: tag what the last survey lists.
    Assert: nothing more is asked for.
    """
    database, location = replace_surveyed_location(tmp_path, first, second)
    run_tool(database, list_inventory, str(location))

    reply = run_tool(database, tag_inventory, str(location), [Tag(entry=entry, reason=reason) for entry in listed])

    assert reply == build_reply([])


@pytest.mark.parametrize(("name", "text", "directive"), [("gone.txt", "acct\n", "text=acct")])
@pytest.mark.parametrize(("label", "description"), [("ledger", "table of postings")])
@pytest.mark.parametrize(
    ("others", "ignored", "expected"),
    [
        pytest.param({"a.py": "a"}, {}, ["a.py"], id="deleted"),
        pytest.param({}, {}, [], id="deleted-folder-is-empty"),
        pytest.param({"a.py": "a"}, {".gitignore": "gone.txt\n"}, [".gitignore", "a.py"], id="newly-ignored"),
    ],
)
def test_a_file_that_left_the_listing_is_not_asked_for_and_keeps_its_records(
    tmp_path: Path,
    name: str,
    text: str,
    directive: str,
    label: str,
    description: str,
    others: dict[str, str],
    ignored: dict[str, str],
    expected: list[str],
) -> None:
    """
    Arrange: a surveyed folder with an untagged, finished file that has a mention.
    Act: delete the file, or ignore it, and survey again.
    Assert: inventory_tag no longer asks for it. Its history and its mention are unchanged. Status counts it as missing
    only when it is not on disk.
    """
    database, repo = survey_files(tmp_path, {name: text})
    entity = create_entity(database, label, description)
    finish_range(database, directive, entity)
    file = find_entity(database, repo / name)
    before = (run_tool(database, get_mentions, [entity]), read_steps(database, file)[-1].statements)
    write_files(repo, {**others, **ignored})
    if not ignored:
        (repo / name).unlink()

    run_tool(database, list_inventory, str(repo))

    assert run_tool(database, tag_inventory, str(repo), []) == build_reply(expected)
    assert (run_tool(database, get_mentions, [entity]), read_steps(database, file)[-1].statements) == before
    assert run_tool(database, count_ranges).files_missing == int(not ignored)


@pytest.mark.parametrize(("files", "gone", "reason"), [({"a.py": "a", "b.py": "b"}, "b.py", Reason.SOURCE)])
def test_a_file_that_comes_back_is_asked_for_again_or_keeps_its_reason(
    tmp_path: Path, files: dict[str, str], gone: str, reason: Reason
) -> None:
    """
    Arrange: a surveyed folder whose files are tagged, except one that is deleted and surveyed as gone.
    Act: bring the file back and survey, tag it, then delete it, survey, bring it back and survey once more.
    Assert: it is asked for the first time it is back, and not the second time, because its reason stayed.
    """
    database, repo = survey_files(tmp_path, files)
    run_tool(database, tag_inventory, str(repo), [Tag(entry=entry, reason=reason) for entry in files if entry != gone])
    asks: list[list[Row]] = []

    for _ in files:
        (repo / gone).unlink()
        assert run_tool(database, list_inventory, str(repo)).result == []
        assert run_tool(database, tag_inventory, str(repo), []) == build_reply([])
        write_files(repo, files)
        asks.append(run_tool(database, list_inventory, str(repo)).result)
        run_tool(database, tag_inventory, str(repo), [Tag(entry=row.entry, reason=reason) for row in asks[-1]])

    assert asks == [[Row(entry=gone)], []]


def parametrize_deleted_files() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(("files", "gone"), [({"a.py": "a", "b.py": "b"}, "b.py")])


def delete_unlisted_file(folder: Path, files: dict[str, str], gone: str) -> tuple[Path, Path]:
    database, repo = survey_files(folder, files)
    drop_listings(database)
    (repo / gone).unlink()
    return database, repo


@parametrize_deleted_files()
def test_a_database_without_a_listing_asks_for_every_file(tmp_path: Path, files: dict[str, str], gone: str) -> None:
    """
    Arrange: a database from before listings were stored, and a surveyed file that is deleted since.
    Act: ask with inventory_tag.
    Assert: the answer names every untagged file.
    """
    database, repo = delete_unlisted_file(tmp_path, files, gone)

    reply = run_tool(database, tag_inventory, str(repo), [])

    assert reply == build_reply(sorted(files))


@parametrize_deleted_files()
def test_a_database_without_a_listing_gets_one_from_the_next_survey(
    tmp_path: Path, files: dict[str, str], gone: str
) -> None:
    """
    Arrange: a database from before listings were stored, and a surveyed file that is deleted since.
    Act: survey again.
    Assert: inventory_tag names only the untagged files of the new listing.
    """
    database, repo = delete_unlisted_file(tmp_path, files, gone)

    run_tool(database, list_inventory, str(repo))

    assert run_tool(database, tag_inventory, str(repo), []) == build_reply(sorted(set(files) - {gone}))


@parametrize_deleted_files()
@pytest.mark.parametrize("reason", [Reason.SOURCE])
def test_tags_for_the_first_listing_of_an_older_database_complete_the_inventory(
    tmp_path: Path, files: dict[str, str], gone: str, reason: Reason
) -> None:
    """
    Arrange: a database from before listings were stored, surveyed again after a file was deleted.
    Act: tag the files that are left.
    Assert: nothing more is asked for.
    """
    database, repo = delete_unlisted_file(tmp_path, files, gone)
    run_tool(database, list_inventory, str(repo))

    reply = run_tool(
        database, tag_inventory, str(repo), [Tag(entry=entry, reason=reason) for entry in files if entry != gone]
    )

    assert reply == build_reply([])


@pytest.mark.parametrize(("files", "reason"), [({"a.py": "a", "b/c.py": "c"}, Reason.SOURCE)])
def test_a_tagged_database_without_a_listing_is_done(tmp_path: Path, files: dict[str, str], reason: Reason) -> None:
    """
    Arrange: a database from before listings were stored.
    Act: tag every file.
    Assert: the call reports done.
    """
    database, repo = survey_files(tmp_path, files)
    drop_listings(database)

    assert run_tool(
        database, tag_inventory, str(repo), [Tag(entry=entry, reason=reason) for entry in files]
    ) == build_reply([])


def parametrize_inner_folders() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("files", "inner", "gone"), [({"a.py": "a", "sub/b.py": "b", "sub/c.py": "c"}, "sub", "c.py")]
    )


def delete_from_inner_folder(
    folder: Path, files: dict[str, str], inner: str, gone: str
) -> tuple[Path, Path, list[str]]:
    database, repo = survey_files(folder, files)
    listed = [row.entry for row in run_tool(database, list_inventory, str(repo / inner)).result]
    (repo / inner / gone).unlink()
    return database, repo, listed


@parametrize_inner_folders()
def test_a_survey_of_the_outer_folder_leaves_the_listing_of_the_inner_one(
    tmp_path: Path, files: dict[str, str], inner: str, gone: str
) -> None:
    """
    Arrange: a folder and a folder in it, both surveyed, and a file in the inner one that is deleted.
    Act: survey the outer folder.
    Assert: the inner folder still asks for the deleted file.
    """
    database, repo, listed = delete_from_inner_folder(tmp_path, files, inner, gone)

    run_tool(database, list_inventory, str(repo))

    assert run_tool(database, tag_inventory, str(repo / inner), []) == build_reply(listed)


@parametrize_inner_folders()
def test_a_survey_of_the_inner_folder_replaces_its_listing(
    tmp_path: Path, files: dict[str, str], inner: str, gone: str
) -> None:
    """
    Arrange: a folder and a folder in it, both surveyed, and a file in the inner one that is deleted.
    Act: survey the inner folder.
    Assert: the inner folder no longer asks for the deleted file.
    """
    database, repo, listed = delete_from_inner_folder(tmp_path, files, inner, gone)

    run_tool(database, list_inventory, str(repo / inner))

    assert run_tool(database, tag_inventory, str(repo / inner), []) == build_reply(
        [entry for entry in listed if entry != gone]
    )


def parametrize_held_files() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("name", "text", "folder", "directive"), [("thing", "acct\n", {"b.py": ""}, "text=acct")]
    )


def replace_held_file(base: Path, name: str, text: str, folder: dict[str, str]) -> tuple[Path, Path, str]:
    database, repo = survey_files(base, {name: text})
    leased = run_tool(database, lease_range)
    replace_path(repo / name, folder)
    run_tool(database, list_inventory, str(repo))
    return database, repo, leased.range


@parametrize_held_files()
def test_a_mark_is_refused_while_a_folder_is_in_the_place_of_the_file(
    tmp_path: Path, name: str, text: str, folder: dict[str, str], directive: str
) -> None:
    """
    Arrange: a leased range of a file that is then replaced by a folder and surveyed.
    Act: mark under the lease.
    Assert: the mark is refused because the file changed.
    """
    database, _, held = replace_held_file(tmp_path, name, text, folder)

    with pytest.raises(FileChanged):
        run_tool(database, mark_range, held, [directive])


@parametrize_held_files()
def test_a_range_held_while_its_file_turns_into_a_folder_goes_on_when_the_file_is_back(
    tmp_path: Path, name: str, text: str, folder: dict[str, str], directive: str
) -> None:
    """
    Arrange: a leased range of a file that was replaced by a folder and surveyed, then brought back and surveyed.
    Act: mark under the same lease.
    Assert: the mark is stored.
    """
    database, repo, held = replace_held_file(tmp_path, name, text, folder)
    replace_path(repo / name, text)
    run_tool(database, list_inventory, str(repo))

    [item] = run_tool(database, mark_range, held, [directive])

    assert "".join(item.quotes) in directive


@pytest.mark.parametrize(("files", "database"), [({"a.py": "a", "b/c.py": "c"}, "b/atlas.sqlite3")])
def test_an_open_database_in_the_location_is_never_listed(tmp_path: Path, files: dict[str, str], database: str) -> None:
    """
    Arrange: a folder that holds the database, and another connection that keeps its side files on disk.
    Act: survey the folder twice, before and after the database exists, and ask with inventory_tag after each.
    Assert: neither the surveys nor inventory_tag name the database or its side files.
    """
    repo = tmp_path / "repo"
    write_files(repo, files)
    first = run_tool(repo / database, list_inventory, str(repo)).result
    asks = [run_tool(repo / database, tag_inventory, str(repo), [])]
    with open_store(repo / database).connect().execution_options(begin="BEGIN") as other:
        list_changes(other)
        side = sorted(path.name for path in (repo / database).parent.glob(f"{Path(database).name}-*"))
        second = run_tool(repo / database, list_inventory, str(repo)).result
    asks.append(run_tool(repo / database, tag_inventory, str(repo), []))

    assert side
    assert first == second == [Row(entry=entry) for entry in files]
    assert asks == [build_reply(list(files))] * len(asks)
