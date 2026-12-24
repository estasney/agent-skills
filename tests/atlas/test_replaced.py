import shutil
from concurrent.futures import ThreadPoolExecutor, wait
from functools import partial
from itertools import groupby, pairwise
from pathlib import Path
from threading import Event

import pytest
from sqlalchemy import Connection, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.inventory import git
from agent_skills_mcp.atlas.models.changes import Body, KindChanged
from agent_skills_mcp.atlas.models.entities import Found
from agent_skills_mcp.atlas.models.extraction import NothingLeft, Stage
from agent_skills_mcp.atlas.models.inventory import Kind, Reason, Row, Tag
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.entities import edit_entity, get_entities, get_mentions
from agent_skills_mcp.atlas.tools.extraction import count_ranges, lease_range, mark
from agent_skills_mcp.atlas.tools.inventory import list_inventory, tag_inventory

from .files import build_checked, survey_files, write_files
from .ranges import finish_range, lease_next_range
from .reads import find_inventoried, read_history
from .tools import build_settings, call_store, run_tool, survey_location, watch_write_lock
from .writes import create_entity

type Content = str | dict[str, str]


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


def find_kind(content: Content) -> Kind:
    match content:
        case str():
            return Kind.FILE
        case dict():
            return Kind.DIRECTORY


def find_entity(settings: Settings, path: Path) -> int:
    store = settings.get_engine()
    found = call_store(store, find_inventoried, str(path.resolve()))
    assert found is not None
    return found


def read_bodies(settings: Settings, entity: int) -> list[Body]:
    return call_store(settings.get_engine(), read_history, entity)


def read_kind(connection: Connection, entity: int) -> tuple[Kind, bool, str]:
    kind, version, description = connection.execute(
        select(orm.File.kind, orm.File.version, orm.Entity.description)
        .join(orm.Entity, orm.Entity.id == orm.File.entity)
        .where(orm.File.entity == entity)
    ).one()
    return kind, version is not None, description


def read_aliases(settings: Settings, entity: int) -> list[str]:
    [found] = run_tool(settings, get_entities, [entity]).result
    match found:
        case Found(aliases=held):
            return held


@pytest.mark.parametrize("lister", ["find_listing"])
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
    Assert: the second survey waits for the first, and tag_inventory asks only for the files of the second listing.
    """
    settings, repo = survey_files(tmp_path, files)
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
        first = running.submit(partial(run_tool, settings, list_inventory), str(repo))
        try:
            started = listed.wait(limit)
            write_files(repo, ignored)
            asked = watch_write_lock(settings.get_engine())
            second = running.submit(partial(run_tool, settings, list_inventory), str(repo))
            asked_second = asked.wait(limit)
            waiting = wait([second], timeout=blocked).not_done
        finally:
            released.set()
        first.result(limit)
        second.result(limit)

    assert started
    assert asked_second
    assert waiting == {second}
    assert run_tool(settings, tag_inventory, str(repo), []) == build_checked(expected, [], [])


@pytest.mark.parametrize(
    ("name", "place"),
    [
        pytest.param("thing", "repo", id="surveyed-from-above"),
        pytest.param("thing", "repo/thing", id="surveyed-itself"),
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
    tmp_path: Path, name: str, place: str, alias: str, contents: list[Content]
) -> None:
    """
    Arrange: a surveyed path, with an alias that an agent added.
    Act: replace the path with each content in turn and survey after each, from the folder above or the path itself.
    Assert: it stays one entity with its alias. It has the kind and the description of the last content, and a version
    only as a file. The history has every change of kind and no other.
    """
    settings, path, location = build_settings(tmp_path / "atlas.sqlite3"), tmp_path / "repo" / name, tmp_path / place
    replace_path(path, contents[0])
    survey_location(settings, str(location))
    entity = find_entity(settings, path)
    run_tool(settings, edit_entity, entity, aliases=[alias])

    for content in contents[1:]:
        replace_path(path, content)
        survey_location(settings, str(location))

    kinds = [found for found, _ in groupby(find_kind(each) for each in contents)]
    changed = [each for each in read_bodies(settings, entity) if isinstance(each, KindChanged)]
    assert find_entity(settings, path) == entity
    assert read_aliases(settings, entity) == sorted([alias, name])
    assert [(each.before, each.after) for each in changed] == list(pairwise(kinds))
    assert call_store(settings.get_engine(), read_kind, entity) == (
        kinds[-1],
        kinds[-1] == Kind.FILE,
        f"{kinds[-1]} in the inventory",
    )


def parametrize_replaced_files() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("name", "folder", "limit", "text", "directive", "label", "description"),
        [("thing", {"b.py": ""}, 5, "acct\nmore\n", "text=acct", "ledger", "table of postings")],
    )


def create_half_finished_file(
    base: Path, name: str, folder: dict[str, str], text: str, directive: str, label: str, description: str, limit: int
) -> tuple[Settings, Path, int]:
    settings, repo = survey_files(base, {f"{name}/{each}": found for each, found in folder.items()}, range_max=limit)
    replace_path(repo / name, text)
    survey_location(settings, str(repo))
    entity = create_entity(settings.get_engine(), label, description, [])
    finish_range(settings, lease_next_range(settings), [directive], entity)
    return settings, repo, entity


@parametrize_replaced_files()
def test_a_half_finished_file_that_turns_into_a_folder_keeps_its_mention_and_leases_nothing(
    tmp_path: Path,
    name: str,
    folder: dict[str, str],
    limit: int,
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
    settings, repo, entity = create_half_finished_file(
        tmp_path, name, folder, text, directive, label, description, limit
    )
    before = run_tool(settings, get_mentions, [entity]).result

    replace_path(repo / name, folder)
    survey_location(settings, str(repo))

    assert before
    assert run_tool(settings, get_mentions, [entity]).result == before
    assert run_tool(settings, lease_range) == NothingLeft()


@parametrize_replaced_files()
@pytest.mark.parametrize("rest", ["more\n"])
def test_a_file_that_was_a_folder_for_a_while_goes_on_with_its_ranges(
    tmp_path: Path,
    name: str,
    folder: dict[str, str],
    limit: int,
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
    settings, repo, entity = create_half_finished_file(
        tmp_path, name, folder, text, directive, label, description, limit
    )
    before = run_tool(settings, get_mentions, [entity]).result
    replace_path(repo / name, folder)
    survey_location(settings, str(repo))

    replace_path(repo / name, text)
    survey_location(settings, str(repo))
    leased = lease_next_range(settings)

    assert before
    assert run_tool(settings, get_mentions, [entity]).result == before
    assert (leased.stage, leased.text) == (Stage.MARK, rest)
    assert run_tool(settings, lease_range) == NothingLeft()


def parametrize_kind_changes() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("first", "second", "listed"),
        [
            pytest.param({"a.py": "a", "b/c.py": "c"}, "text", ["."], id="folder-to-file"),
            pytest.param("text", {"a.py": "a", "b/c.py": "c"}, ["a.py", "b/c.py"], id="file-to-folder"),
        ],
    )


def replace_surveyed_location(folder: Path, first: Content, second: Content) -> tuple[Settings, Path]:
    settings, location = build_settings(folder / "atlas.sqlite3"), folder / "repo"
    replace_path(location, first)
    survey_location(settings, str(location))
    replace_path(location, second)
    return settings, location


@parametrize_kind_changes()
def test_a_location_that_changes_kind_asks_only_for_what_is_there(
    tmp_path: Path, first: Content, second: Content, listed: list[str]
) -> None:
    """
    Arrange: a surveyed location that is then replaced by the other kind.
    Act: survey it again.
    Assert: the survey and tag_inventory ask for the new entries only.
    """
    settings, location = replace_surveyed_location(tmp_path, first, second)

    rows = survey_location(settings, str(location)).result

    assert rows == [Row(entry=entry) for entry in listed]
    assert run_tool(settings, tag_inventory, str(location), []) == build_checked(listed, [], [])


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
    settings, location = replace_surveyed_location(tmp_path, first, second)
    survey_location(settings, str(location))

    reply = run_tool(settings, tag_inventory, str(location), [Tag(entry=entry, reason=reason) for entry in listed])

    assert reply == build_checked([], [], [])


def parametrize_finished_files() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("name", "text", "directive", "label", "description"),
        [("gone.txt", "acct\n", "text=acct", "ledger", "table of postings")],
    )


def finish_untagged_file(
    base: Path, name: str, text: str, directive: str, label: str, description: str
) -> tuple[Settings, Path, int, int]:
    settings, repo = survey_files(base, {name: text})
    entity = create_entity(settings.get_engine(), label, description, [])
    finish_range(settings, lease_next_range(settings), [directive], entity)
    return settings, repo, entity, find_entity(settings, repo / name)


@parametrize_finished_files()
@pytest.mark.parametrize(
    ("others", "expected"),
    [pytest.param({"a.py": "a"}, ["a.py"], id="beside-another"), pytest.param({}, [], id="folder-is-empty")],
)
def test_a_deleted_file_is_not_asked_for_and_keeps_its_records(
    tmp_path: Path,
    name: str,
    text: str,
    directive: str,
    label: str,
    description: str,
    others: dict[str, str],
    expected: list[str],
) -> None:
    """
    Arrange: a surveyed folder with an untagged, finished file that has a mention, and the file is then deleted.
    Act: survey again.
    Assert: tag_inventory no longer asks for it. Its history and its mention are unchanged. Status counts it as missing.
    """
    settings, repo, entity, file = finish_untagged_file(tmp_path, name, text, directive, label, description)
    mentions = run_tool(settings, get_mentions, [entity]).result
    history = read_bodies(settings, file)
    write_files(repo, others)
    (repo / name).unlink()

    survey_location(settings, str(repo))

    assert run_tool(settings, tag_inventory, str(repo), []) == build_checked(expected, [], [])
    assert mentions
    assert run_tool(settings, get_mentions, [entity]).result == mentions
    assert history
    assert read_bodies(settings, file) == history
    assert run_tool(settings, count_ranges).files_missing == 1


@parametrize_finished_files()
@pytest.mark.parametrize(("rules", "expected"), [({".gitignore": "gone.txt\n"}, [".gitignore"])])
def test_a_newly_ignored_file_is_not_asked_for_and_keeps_its_records(
    tmp_path: Path,
    name: str,
    text: str,
    directive: str,
    label: str,
    description: str,
    rules: dict[str, str],
    expected: list[str],
) -> None:
    """
    Arrange: a surveyed folder with an untagged, finished file that has a mention, and a new .gitignore that names it.
    Act: survey again.
    Assert: tag_inventory no longer asks for it. Its history and its mention are unchanged. Status does not count it as
    missing.
    """
    settings, repo, entity, file = finish_untagged_file(tmp_path, name, text, directive, label, description)
    mentions = run_tool(settings, get_mentions, [entity]).result
    history = read_bodies(settings, file)
    write_files(repo, rules)

    survey_location(settings, str(repo))

    assert run_tool(settings, tag_inventory, str(repo), []) == build_checked(expected, [], [])
    assert mentions
    assert run_tool(settings, get_mentions, [entity]).result == mentions
    assert history
    assert read_bodies(settings, file) == history
    assert run_tool(settings, count_ranges).files_missing == 0


def parametrize_returned_files() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(("files", "gone", "reason"), [({"a.py": "a", "b.py": "b"}, "b.py", Reason.SOURCE)])


def bring_back_file(
    base: Path, files: dict[str, str], gone: str, tagged: list[str], reason: Reason
) -> tuple[Settings, Path]:
    settings, repo = survey_files(base, files)
    run_tool(settings, tag_inventory, str(repo), [Tag(entry=entry, reason=reason) for entry in tagged])
    (repo / gone).unlink()
    survey_location(settings, str(repo))
    write_files(repo, files)
    return settings, repo


@parametrize_returned_files()
def test_an_untagged_file_that_comes_back_is_asked_for_again(
    tmp_path: Path, files: dict[str, str], gone: str, reason: Reason
) -> None:
    """
    Arrange: a surveyed folder whose files are tagged, except one that was deleted, surveyed as gone and brought back.
    Act: survey again.
    Assert: the survey asks for that file.
    """
    settings, repo = bring_back_file(tmp_path, files, gone, [entry for entry in files if entry != gone], reason)

    asked = survey_location(settings, str(repo)).result

    assert asked == [Row(entry=gone)]


@parametrize_returned_files()
def test_a_tagged_file_that_comes_back_keeps_its_reason(
    tmp_path: Path, files: dict[str, str], gone: str, reason: Reason
) -> None:
    """
    Arrange: a surveyed folder whose files are all tagged, and one was deleted, surveyed as gone and brought back.
    Act: survey again.
    Assert: the survey asks for nothing, because the reason stayed.
    """
    settings, repo = bring_back_file(tmp_path, files, gone, list(files), reason)

    asked = survey_location(settings, str(repo)).result

    assert asked == []


def parametrize_inner_folders() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("files", "inner", "gone"), [({"a.py": "a", "sub/b.py": "b", "sub/c.py": "c"}, "sub", "c.py")]
    )


def delete_from_inner_folder(
    folder: Path, files: dict[str, str], inner: str, gone: str
) -> tuple[Settings, Path, list[str]]:
    settings, repo = survey_files(folder, files)
    listed = [row.entry for row in survey_location(settings, str(repo / inner)).result]
    (repo / inner / gone).unlink()
    return settings, repo, listed


@parametrize_inner_folders()
def test_a_survey_of_the_outer_folder_counts_for_the_inner_one(
    tmp_path: Path, files: dict[str, str], inner: str, gone: str
) -> None:
    """
    Arrange: a folder and a folder in it, both surveyed, and a file in the inner one that is deleted.
    Act: survey the outer folder.
    Assert: the inner folder no longer asks for the deleted file.
    """
    settings, repo, listed = delete_from_inner_folder(tmp_path, files, inner, gone)

    survey_location(settings, str(repo))

    assert run_tool(settings, tag_inventory, str(repo / inner), []) == build_checked(
        [entry for entry in listed if entry != gone], [], []
    )


@parametrize_inner_folders()
def test_a_survey_of_the_inner_folder_replaces_its_listing(
    tmp_path: Path, files: dict[str, str], inner: str, gone: str
) -> None:
    """
    Arrange: a folder and a folder in it, both surveyed, and a file in the inner one that is deleted.
    Act: survey the inner folder.
    Assert: the inner folder no longer asks for the deleted file.
    """
    settings, repo, listed = delete_from_inner_folder(tmp_path, files, inner, gone)

    survey_location(settings, str(repo / inner))

    assert run_tool(settings, tag_inventory, str(repo / inner), []) == build_checked(
        [entry for entry in listed if entry != gone], [], []
    )


def parametrize_held_files() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("name", "text", "folder", "directive"), [("thing", "acct\n", {"b.py": ""}, "text=acct")]
    )


def replace_held_file(base: Path, name: str, text: str, folder: dict[str, str]) -> tuple[Settings, Path, int]:
    settings, repo = survey_files(base, {name: text})
    leased = lease_next_range(settings)
    replace_path(repo / name, folder)
    survey_location(settings, str(repo))
    return settings, repo, leased.range


@parametrize_held_files()
@pytest.mark.parametrize("said", ["is gone since"])
def test_a_mark_is_refused_while_a_folder_is_in_the_place_of_the_file(
    tmp_path: Path, name: str, text: str, folder: dict[str, str], directive: str, said: str
) -> None:
    """
    Arrange: a leased range of a file that is then replaced by a folder and surveyed.
    Act: mark under the lease.
    Assert: the mark is refused because the file is gone.
    """
    settings, _, held = replace_held_file(tmp_path, name, text, folder)

    with pytest.raises(Refusal, match=said):
        run_tool(settings, mark, held, [directive])


@parametrize_held_files()
def test_a_range_held_while_its_file_turns_into_a_folder_goes_on_when_the_file_is_back(
    tmp_path: Path, name: str, text: str, folder: dict[str, str], directive: str
) -> None:
    """
    Arrange: a leased range of a file that was replaced by a folder and surveyed, then brought back and surveyed.
    Act: mark under the same lease.
    Assert: the mark is stored.
    """
    settings, repo, held = replace_held_file(tmp_path, name, text, folder)
    replace_path(repo / name, text)
    survey_location(settings, str(repo))

    [item] = run_tool(settings, mark, held, [directive]).result

    assert item.quotes == [directive.removeprefix("text=")]
