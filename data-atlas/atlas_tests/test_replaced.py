import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor, wait
from itertools import groupby
from pathlib import Path
from threading import Event

import pytest

from data_atlas import git
from data_atlas.chunks import FileChanged, Stage
from data_atlas.decisions import Match, Matched
from data_atlas.editing import Create
from data_atlas.inventory import Reason, Row
from data_atlas.leasing import NothingLeft
from data_atlas.lookup import Found
from data_atlas.records import EntityValue, Statement, server_agent
from data_atlas.tagging import Checked, Tag
from data_atlas.vocabulary import Start

from .commands import commit, edit, lease_range, mark, open_store, resolve, survey, tag
from .commands import count_ranges as status
from .commands import find_entities as lookup
from .commands import find_mentions as mentions
from .reads import Step, read_history, write_edits

type Content = str | dict[str, str]


def surveyed(tmp_path: Path, files: dict[str, str]) -> tuple[Path, Path]:
    database, repo = tmp_path / "atlas.sqlite3", tmp_path / "repo"
    written(repo, files)
    survey(database, repo)
    return database, repo


def written(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def removed(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def replaced(path: Path, content: Content) -> None:
    removed(path)
    match content:
        case str():
            written(path.parent, {path.name: content})
        case dict():
            path.mkdir(parents=True)
            written(path, content)


def described(content: Content) -> tuple[Start, str]:
    match content:
        case str():
            return Start.FILE, "file in the inventory"
        case dict():
            return Start.DIRECTORY, "directory in the inventory"


def entity_at(database: Path, path: Path) -> str:
    store = open_store(database)
    try:
        found = store.places.inventoried_at(str(path.resolve()))
        assert found is not None
        return found
    finally:
        store.database.close()


def steps(database: Path, entity: str) -> list[Step]:
    store = open_store(database)
    try:
        return read_history(store, entity)
    finally:
        store.database.close()


def kinds(step: Step) -> list[Start]:
    return [Start(value) for each in step.statements for value in kind_of(each)]


def kind_of(statement: Statement) -> list[str]:
    match statement:
        case Statement(property=Start.INSTANCE_OF, value=EntityValue(id=found)):
            return [found]
        case _:
            return []


def with_property(step: Step, prop: Start) -> list[Statement]:
    return [each for each in step.statements if each.property == prop]


def named(database: Path, label: str, description: str) -> str:
    store = open_store(database)
    try:
        [entity] = write_edits(store, server_agent(), [Create(label=label, description=description)])
        return entity
    finally:
        store.database.close()


def finished(database: Path, directive: str, entity: str) -> None:
    leased = lease_range(database)
    items = mark(database, leased.range, [directive])
    commit(database, leased.range)
    resolve(database, leased.range, [Matched(match=Match(item=each.id, entity=entity)) for each in items])
    commit(database, leased.range)


def aliases(database: Path, entity: str) -> list[str]:
    [found] = lookup(database, [entity])
    match found:
        case Found(aliases=held):
            return held


def without_listing(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute("DROP TABLE latest_listing")
    connection.close()


def asked(missing: list[str]) -> Checked:
    return Checked(done=not missing, missing=missing, extra=[], repeated=[])


def lister(name: str) -> pytest.MarkDecorator:
    return pytest.mark.parametrize("lister", [name])


@lister(git.listing.__name__)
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
    database, repo = surveyed(tmp_path, files)
    listed, released = Event(), Event()
    original = git.listing

    def held(location: Path) -> list[str]:
        found = original(location)
        if not listed.is_set():
            listed.set()
            assert released.wait(limit)
        return found

    monkeypatch.setattr(git, lister, held)
    with ThreadPoolExecutor() as running:
        first = running.submit(survey, database, repo)
        try:
            started = listed.wait(limit)
            written(repo, ignored)
            second = running.submit(survey, database, repo)
            waiting = wait([second], timeout=blocked).not_done
        finally:
            released.set()
        first.result(limit)
        second.result(limit)

    assert started
    assert waiting == {second}
    assert tag(database, repo, []) == asked(expected)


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
    Assert: it stays one entity with its alias; every step of its history has one kind, and a content hash only as a
    file; the kinds and the descriptions in the history are those of the contents, in order.
    """
    database, path, location = tmp_path / "atlas.sqlite3", tmp_path / "repo" / name, tmp_path / place
    replaced(path, contents[0])
    survey(database, location)
    entity = entity_at(database, path)
    edit(database, entity, aliases=[alias])

    for content in contents[1:]:
        replaced(path, content)
        survey(database, location)

    history = steps(database, entity)
    expected = [found for found, _ in groupby(described(each) for each in contents)]
    assert entity_at(database, path) == entity
    assert aliases(database, entity) == sorted([alias, name])
    assert [found for found, _ in groupby(kinds(step) for step in history)] == [[kind] for kind, _ in expected]
    assert [found for found, _ in groupby(step.description for step in history)] == [text for _, text in expected]
    assert [len(with_property(step, Start.CONTENT_HASH)) for step in history] == [
        int(kinds(step) == [Start.FILE]) for step in history
    ]
    assert {len(with_property(step, Start.PART_OF)) for step in history} == {parents}


@pytest.mark.parametrize(
    ("name", "folder", "limit", "text", "directive", "rest"),
    [("thing", {"b.py": ""}, "5", "acct\nmore\n", "text=acct", "more\n")],
)
@pytest.mark.parametrize(("label", "description"), [("ledger", "table of postings")])
def test_a_file_that_was_a_folder_for_a_while_goes_on_with_its_ranges(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    folder: dict[str, str],
    limit: str,
    text: str,
    directive: str,
    rest: str,
    label: str,
    description: str,
) -> None:
    """
    Arrange: a folder replaced by a file of two ranges, the first of them finished with a mention.
    Act: replace the file with the folder and survey, then bring the same file back, survey and lease.
    Assert: the mention stays through both, the folder has nothing to lease, and only the second range is handed out.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database, repo = surveyed(tmp_path, {f"{name}/{each}": found for each, found in folder.items()})
    replaced(repo / name, text)
    survey(database, repo)
    entity = named(database, label, description)
    finished(database, directive, entity)
    before = mentions(database, [entity])

    replaced(repo / name, folder)
    survey(database, repo)
    as_folder = mentions(database, [entity])
    with pytest.raises(NothingLeft):
        lease_range(database)
    replaced(repo / name, text)
    survey(database, repo)
    leased = lease_range(database)

    assert before
    assert (as_folder, mentions(database, [entity])) == (before, before)
    assert (leased.stage, leased.text) == (Stage.MARK, rest)
    with pytest.raises(NothingLeft):
        lease_range(database)


@pytest.mark.parametrize(
    ("first", "second", "listed"),
    [
        pytest.param({"a.py": "a", "b/c.py": "c"}, "text", ["."], id="folder-to-file"),
        pytest.param("text", {"a.py": "a", "b/c.py": "c"}, ["a.py", "b/c.py"], id="file-to-folder"),
    ],
)
@pytest.mark.parametrize("reason", [Reason.SOURCE])
def test_a_location_that_changes_kind_asks_only_for_what_is_there(
    tmp_path: Path, first: Content, second: Content, listed: list[str], reason: Reason
) -> None:
    """
    Arrange: a surveyed location that is then replaced by the other kind.
    Act: survey it again, and tag what the survey lists.
    Assert: the survey and inventory_tag ask for the new entries only, and tagging those completes the inventory.
    """
    database, location = tmp_path / "atlas.sqlite3", tmp_path / "repo"
    replaced(location, first)
    survey(database, location)
    replaced(location, second)

    rows = survey(database, location)

    assert rows == [Row(entry=entry) for entry in listed]
    assert tag(database, location, []) == asked(listed)
    assert tag(database, location, [Tag(entry=entry, reason=reason) for entry in listed]) == asked([])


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
    Assert: inventory_tag no longer asks for it; its history and its mention are unchanged, and status counts it as
    missing only when it is not on disk.
    """
    database, repo = surveyed(tmp_path, {name: text})
    entity = named(database, label, description)
    finished(database, directive, entity)
    file = entity_at(database, repo / name)
    before = (mentions(database, [entity]), steps(database, file)[-1].statements)
    written(repo, {**others, **ignored})
    if not ignored:
        (repo / name).unlink()

    survey(database, repo)

    assert tag(database, repo, []) == asked(expected)
    assert (mentions(database, [entity]), steps(database, file)[-1].statements) == before
    assert status(database).files_missing == int(not ignored)


@pytest.mark.parametrize(("files", "gone", "reason"), [({"a.py": "a", "b.py": "b"}, "b.py", Reason.SOURCE)])
def test_a_file_that_comes_back_is_asked_for_again_or_keeps_its_reason(
    tmp_path: Path, files: dict[str, str], gone: str, reason: Reason
) -> None:
    """
    Arrange: a surveyed folder whose files are tagged, except one that is deleted and surveyed as gone.
    Act: bring the file back and survey, tag it, then delete it, survey, bring it back and survey once more.
    Assert: it is asked for the first time it is back, and not the second time, because its reason stayed.
    """
    database, repo = surveyed(tmp_path, files)
    tag(database, repo, [Tag(entry=entry, reason=reason) for entry in files if entry != gone])
    asks: list[list[Row]] = []

    for _ in files:
        (repo / gone).unlink()
        assert survey(database, repo) == []
        assert tag(database, repo, []) == asked([])
        written(repo, files)
        asks.append(survey(database, repo))
        tag(database, repo, [Tag(entry=row.entry, reason=reason) for row in asks[-1]])

    assert asks == [[Row(entry=gone)], []]


@pytest.mark.parametrize(("files", "gone", "reason"), [({"a.py": "a", "b.py": "b"}, "b.py", Reason.SOURCE)])
def test_a_database_without_a_listing_answers_for_every_file_until_the_next_survey(
    tmp_path: Path, files: dict[str, str], gone: str, reason: Reason
) -> None:
    """
    Arrange: a database from before listings were stored, and a surveyed file that is deleted since.
    Act: ask with inventory_tag, survey again, and ask again.
    Assert: the first answer names every untagged file, the second only those of the new listing.
    """
    database, repo = surveyed(tmp_path, files)
    without_listing(database)
    (repo / gone).unlink()

    before = tag(database, repo, [])
    survey(database, repo)
    after = tag(database, repo, [])

    assert before == asked(sorted(files))
    assert after == asked(sorted(set(files) - {gone}))
    assert tag(database, repo, [Tag(entry=entry, reason=reason) for entry in after.missing]) == asked([])


@pytest.mark.parametrize(("files", "reason"), [({"a.py": "a", "b/c.py": "c"}, Reason.SOURCE)])
def test_a_tagged_database_without_a_listing_is_done(tmp_path: Path, files: dict[str, str], reason: Reason) -> None:
    """
    Arrange: a database from before listings were stored.
    Act: tag every file.
    Assert: the call reports done.
    """
    database, repo = surveyed(tmp_path, files)
    without_listing(database)

    assert tag(database, repo, [Tag(entry=entry, reason=reason) for entry in files]) == asked([])


@pytest.mark.parametrize(("files", "inner", "gone"), [({"a.py": "a", "sub/b.py": "b", "sub/c.py": "c"}, "sub", "c.py")])
def test_each_location_keeps_its_own_listing(tmp_path: Path, files: dict[str, str], inner: str, gone: str) -> None:
    """
    Arrange: a folder and a folder in it, both surveyed, and a file in the inner one that is deleted.
    Act: survey the outer folder, then the inner one, and ask for the inner one after each.
    Assert: only the survey of the inner folder changes what it asks for.
    """
    database, repo = surveyed(tmp_path, files)
    first = [row.entry for row in survey(database, repo / inner)]
    (repo / inner / gone).unlink()

    survey(database, repo)
    outer = tag(database, repo / inner, [])
    survey(database, repo / inner)

    assert outer == asked(first)
    assert tag(database, repo / inner, []) == asked([entry for entry in first if entry != gone])


@pytest.mark.parametrize(("name", "text", "folder", "directive"), [("thing", "acct\n", {"b.py": ""}, "text=acct")])
def test_a_range_held_while_its_file_turns_into_a_folder_goes_on_when_the_file_is_back(
    tmp_path: Path, name: str, text: str, folder: dict[str, str], directive: str
) -> None:
    """
    Arrange: a leased range of a file that is then replaced by a folder and surveyed.
    Act: mark under the lease, then bring the file back, survey, and mark under the same lease.
    Assert: the first mark is refused because the file changed, and the second one is stored.
    """
    database, repo = surveyed(tmp_path, {name: text})
    leased = lease_range(database)
    replaced(repo / name, folder)
    survey(database, repo)

    with pytest.raises(FileChanged):
        mark(database, leased.range, [directive])
    replaced(repo / name, text)
    survey(database, repo)
    [item] = mark(database, leased.range, [directive])

    assert leased.text == text
    assert "".join(item.quotes) in directive


@pytest.mark.parametrize(("files", "database"), [({"a.py": "a", "b/c.py": "c"}, "b/atlas.sqlite3")])
def test_an_open_database_in_the_location_is_never_listed(tmp_path: Path, files: dict[str, str], database: str) -> None:
    """
    Arrange: a folder that holds the database, and another connection that keeps its side files on disk.
    Act: survey the folder twice, before and after the database exists, and ask with inventory_tag after each.
    Assert: neither the surveys nor inventory_tag name the database or its side files.
    """
    repo = tmp_path / "repo"
    written(repo, files)
    first = survey(repo / database, repo)
    asks = [tag(repo / database, repo, [])]
    store = open_store(repo / database)
    try:
        side = sorted(path.name for path in (repo / database).parent.glob(f"{Path(database).name}-*"))
        second = survey(repo / database, repo)
    finally:
        store.database.close()
    asks.append(tag(repo / database, repo, []))

    assert side
    assert first == second == [Row(entry=entry) for entry in files]
    assert asks == [asked(list(files))] * len(asks)
