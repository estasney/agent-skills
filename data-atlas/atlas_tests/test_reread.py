import sqlite3
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from data_atlas.chunks import FileChanged, Stage
from data_atlas.decisions import Decided, Match, Matched
from data_atlas.editing import Create
from data_atlas.leasing import Leased, NothingLeft
from data_atlas.lookup import Mentioned
from data_atlas.records import StringValue, Value, server_agent
from data_atlas.vocabulary import Start

from .commands import commit, lease_range, mark, open_store, resolve, revise, survey
from .commands import count_ranges as status
from .commands import find_mentions as mentions
from .reads import write_edits


def surveyed(tmp_path: Path, name: str, data: bytes) -> tuple[Path, Path]:
    database, file = tmp_path / "atlas.sqlite3", tmp_path / "repo" / name
    file.parent.mkdir()
    file.write_bytes(data)
    survey(database, file.parent)
    return database, file


def edited(database: Path, file: Path, data: bytes) -> None:
    file.unlink()
    file.write_bytes(data)
    survey(database, file.parent)


def linked(database: Path, file: Path, target: str) -> None:
    file.unlink()
    file.symlink_to(target)
    survey(database, file.parent)


def made(database: Path, label: str, description: str) -> str:
    store = open_store(database)
    try:
        [entity] = write_edits(store, server_agent(), [Create(label=label, description=description)])
        return entity
    finally:
        store.database.close()


def matched(item: str, entity: str) -> Matched:
    return Matched(match=Match(item=item, entity=entity))


def finished(database: Path, leased: Leased, directive: str, entity: str) -> str:
    [item] = mark(database, leased.range, [directive])
    commit(database, leased.range)
    resolve(database, leased.range, [matched(item.id, entity)])
    commit(database, leased.range)
    return item.id


def marking(database: Path, leased: str, directive: str) -> object:
    return mark(database, leased, [directive])


def committing(database: Path, leased: str, _directive: str) -> object:
    return commit(database, leased)


def leases_ended(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE lease SET held_until = 0")
    connection.close()


def every_lease(database: Path) -> list[Leased]:
    found: list[Leased] = []
    while True:
        try:
            found.append(lease_range(database))
        except NothingLeft:
            return found


def lines(found: list[Mentioned]) -> list[int]:
    return [each.line for each in found]


def string(value: Value) -> str:
    match value:
        case StringValue(value=text):
            return text
        case other:
            pytest.fail(f"{other} is not a string")


def hashes(database: Path, file: Path) -> tuple[list[str], list[str]]:
    store = open_store(database)
    try:
        entity = store.places.inventoried_at(str(file.resolve()))
        assert entity is not None
        logged = [
            string(each.value)
            for change in store.log.log()
            if change.entity == entity
            for each in change.body.added
            if each.property == Start.CONTENT_HASH
        ]
        held = [
            string(each.value) for each in store.statements.statements(entity) if each.property == Start.CONTENT_HASH
        ]
        return held, logged
    finally:
        store.database.close()


def terms() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(("label", "description"), [("ledger", "table of postings")])


@terms()
@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize(
    ("first", "second", "directive", "expected"),
    [
        pytest.param("see acct\n", "new\nsee acct\n", "text=acct", [1, 2], id="moved"),
        pytest.param("acct\n", "acct\nmore\n", "text=acct", [1, 1], id="same-place"),
    ],
)
def test_an_edited_finished_file_is_read_again_and_keeps_its_old_mentions(
    tmp_path: Path,
    label: str,
    description: str,
    name: str,
    first: str,
    second: str,
    directive: str,
    expected: list[int],
) -> None:
    """
    Arrange: a finished file with one mention, that is then edited and surveyed again.
    Act: lease, mark and resolve the new text.
    Assert: the lease has the new text, the old mention is unchanged and the new one is added, and the file is done.
    """
    database, file = surveyed(tmp_path, name, first.encode())
    entity = made(database, label, description)
    finished(database, lease_range(database), directive, entity)
    before = mentions(database, [entity])
    edited(database, file, second.encode())

    leased = lease_range(database)
    finished(database, leased, directive, entity)

    after = mentions(database, [entity])
    assert (leased.stage, leased.text) == (Stage.MARK, second)
    assert all(each in after for each in before)
    assert lines(after) == expected
    assert every_lease(database) == []


@terms()
@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize("directive", ["text=acct"])
@pytest.mark.parametrize(
    "texts",
    [
        pytest.param(["a acct\n", "b acct\n", "a acct\n", "b acct\n"], id="back-and-forth"),
        pytest.param(["a acct\n", "b acct\n", "a acct\n"], id="back-to-first"),
        pytest.param(["b acct\n", "a acct\n", "b acct\n"], id="back-to-first-other-hash-order"),
        pytest.param(["a acct\n", "b acct\n", "c acct\n", "a acct\n"], id="twice-then-back"),
        pytest.param(["a acct\n", "b acct\n", "a acct\n", "b acct\n", "d acct\n"], id="back-and-forth-then-new"),
        pytest.param(["a acct\n", "", "a acct\n"], id="emptied-then-back"),
    ],
)
def test_the_latest_survey_decides_the_version_in_any_sequence_of_edits(
    tmp_path: Path, label: str, description: str, name: str, directive: str, texts: list[str]
) -> None:
    """
    Arrange: a surveyed file and an entity.
    Act: for each text in turn, write it, survey, and finish every range that is handed out.
    Assert: each text that is not empty is handed out the first time only, no mention is ever lost, and status counts
    the file as neither changed nor missing.
    """
    database, file = surveyed(tmp_path, name, b"")
    entity = made(database, label, description)
    read: list[str] = []
    held: list[Mentioned] = []

    for text in texts:
        edited(database, file, text.encode())
        leases = every_lease(database)
        for leased in leases:
            finished(database, leased, directive, entity)
        now = mentions(database, [entity])
        assert [each.text for each in leases] == ([text] if text and text not in read else [])
        assert all(each in now for each in held)
        assert len(now) == len(held) + len(leases)
        found = status(database)
        assert (found.not_leased, found.files_changed, found.files_missing, found.done) == (0, 0, 0, int(bool(text)))
        read.append(text)
        held = now


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(texts=st.lists(st.sampled_from([b"a\n", b"b\n", b"c\n", b"", b"\xff"]), min_size=1, max_size=8))
@pytest.mark.parametrize("name", ["f.txt"])
def test_one_current_hash_and_every_change_logged(
    tmp_path_factory: pytest.TempPathFactory, name: str, texts: list[bytes]
) -> None:
    """
    Arrange: a surveyed file and a generated sequence of contents, repeats included.
    Act: write each content in turn and survey.
    Assert: the file has one content hash, that of the last content, and the change log has one per change of bytes.
    """
    database, file = surveyed(tmp_path_factory.mktemp(name), name, texts[0])

    for data in texts[1:]:
        edited(database, file, data)

    changes = [data for index, data in enumerate(texts) if index == 0 or data != texts[index - 1]]
    assert hashes(database, file) == (
        [sha256(texts[-1]).hexdigest()],
        [sha256(data).hexdigest() for data in changes],
    )


@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize("limit", ["2"])
@pytest.mark.parametrize(
    ("first", "second", "taken", "directive"),
    [
        pytest.param("a\nb\nc\n", "x\ny\nz\n", 1, "text=a", id="same-cuts"),
        pytest.param("a\nb\n", "x\ny\nz\n", 1, "text=a", id="more-ranges"),
    ],
)
def test_unfinished_ranges_of_an_old_version_wait_until_it_is_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    limit: str,
    first: str,
    second: str,
    taken: int,
    directive: str,
) -> None:
    """
    Arrange: a file of several ranges, one of them with its mark stage committed and its lease ended, the others not
    leased.
    Act: edit the file and survey, lease all, then change it back and survey, and lease all.
    Assert: the edited file gives each of its own ranges, and the first text goes on where it stopped: the marked range
    at stage resolve with its item, the others at stage mark.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database, file = surveyed(tmp_path, name, first.encode())
    leased = lease_range(database)
    marked = mark(database, leased.range, [directive])
    commit(database, leased.range)
    leases_ended(database)

    edited(database, file, second.encode())
    new = every_lease(database)
    edited(database, file, first.encode())
    back = every_lease(database)

    texts = first.splitlines(keepends=True)
    assert [each.text for each in new] == second.splitlines(keepends=True)
    assert [(each.stage, each.text) for each in back] == [
        (Stage.RESOLVE if index < taken else Stage.MARK, text) for index, text in enumerate(texts)
    ]
    assert [item.id for each in back for item in each.items] == [each.id for each in marked]


@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize(("first", "second"), [("a\nb\n", "x\ny\n")])
def test_ranges_of_an_old_version_are_not_leased_before_the_next_survey(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, first: str, second: str
) -> None:
    """
    Arrange: a file cut into ranges, surveyed again after an edit, then changed back on disk without a survey.
    Act: read the status and lease.
    Assert: the file counts as changed, and no range is handed out, because the latest survey found the other version.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", str(len(first) // 2))
    database, file = surveyed(tmp_path, name, first.encode())
    lease_range(database)
    edited(database, file, second.encode())
    file.write_bytes(first.encode())

    found = status(database)
    leases = every_lease(database)

    assert (found.not_leased, found.files_changed) == (0, 1)
    assert leases == []


@terms()
@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize(("first", "second", "directive"), [("acct\n", "new acct\n", "text=acct")])
def test_an_item_of_an_old_version_can_be_revised(
    tmp_path: Path, label: str, description: str, name: str, first: str, second: str, directive: str
) -> None:
    """
    Arrange: a finished file that is edited and surveyed again, and a second entity.
    Act: revise the match of the old item to the second entity.
    Assert: the old mention moves to the second entity, with its line and quote as they were.
    """
    database, file = surveyed(tmp_path, name, first.encode())
    entity, other = made(database, label, description), made(database, description, label)
    item = finished(database, lease_range(database), directive, entity)
    [before] = mentions(database, [entity])
    edited(database, file, second.encode())

    result = revise(database, [matched(item, other)])

    assert result == [Decided(item=item, entity=other)]
    assert mentions(database, [other]) == [before.model_copy(update={"entity": other})]


@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize(("first", "second", "directive"), [("acct\n", "new acct\n", "text=acct")])
@pytest.mark.parametrize("call", [marking, committing])
def test_a_lease_on_the_old_version_is_refused_after_the_edit(
    tmp_path: Path, name: str, first: str, second: str, directive: str, call: Callable[[Path, str, str], object]
) -> None:
    """
    Arrange: a leased and marked range of a file that is then edited and surveyed again.
    Act: mark or commit under the old lease.
    Assert: the call is refused because the file changed, and the next lease has the new text.
    """
    database, file = surveyed(tmp_path, name, first.encode())
    leased = lease_range(database)
    mark(database, leased.range, [directive])
    edited(database, file, second.encode())

    with pytest.raises(FileChanged):
        call(database, leased.range, directive)

    assert lease_range(database).text == second


@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize("target", ["g.txt", "docs/g.txt"])
def test_a_link_replaced_by_a_file_with_the_same_bytes_is_read(tmp_path: Path, name: str, target: str) -> None:
    """
    Arrange: a surveyed symbolic link, whose content is its target path, replaced by a text file of that same content.
    Act: survey again and lease all.
    Assert: the text of the file is handed out.
    """
    database, file = surveyed(tmp_path, name, b"")
    linked(database, file, target)
    edited(database, file, target.encode())

    leases = every_lease(database)

    assert [each.text for each in leases] == [target]


@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize("target", ["g.txt"])
def test_a_file_replaced_by_a_link_with_the_same_bytes_is_not_changed(tmp_path: Path, name: str, target: str) -> None:
    """
    Arrange: a surveyed text file replaced by a symbolic link whose target path is the file's text.
    Act: survey again, read the status and lease all.
    Assert: the link does not count as a changed file, and nothing is handed out.
    """
    database, file = surveyed(tmp_path, name, target.encode())
    linked(database, file, target)

    found = status(database)
    leases = every_lease(database)

    assert found.files_changed == 0
    assert leases == []


@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize("limit", ["2"])
@pytest.mark.parametrize(("first", "second"), [("a\nb\n", "x\ny\n"), ("a\nb\nc\n", "x\n")])
def test_unfinished_ranges_of_an_old_version_do_not_hide_the_new_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, limit: str, first: str, second: str
) -> None:
    """
    Arrange: a file with unfinished ranges, edited and surveyed again, whose new ranges are leased until the leases end.
    Act: lease all.
    Assert: each range of the new version is handed out again, and none of the old version.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database, file = surveyed(tmp_path, name, first.encode())
    every_lease(database)
    edited(database, file, second.encode())
    every_lease(database)
    leases_ended(database)

    leases = every_lease(database)

    assert [each.text for each in leases] == second.splitlines(keepends=True)


@terms()
@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize(("text", "binary", "directive"), [("acct\n", b"\xff\xfe", "text=acct")])
def test_a_text_file_that_turns_binary_and_back_keeps_its_mentions(
    tmp_path: Path, label: str, description: str, name: str, text: str, binary: bytes, directive: str
) -> None:
    """
    Arrange: a finished text file and its mentions.
    Act: replace its bytes with binary data and survey, then restore the text and survey, and lease all after each.
    Assert: nothing is handed out, the file does not count as changed, and the mentions stay as they are.
    """
    database, file = surveyed(tmp_path, name, text.encode())
    entity = made(database, label, description)
    finished(database, lease_range(database), directive, entity)
    before = mentions(database, [entity])

    for data in (binary, text.encode()):
        edited(database, file, data)
        assert every_lease(database) == []
        assert status(database).files_changed == 0
        assert mentions(database, [entity]) == before


@terms()
@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize(("first", "second", "directive"), [("acct\n", "new acct\n", "text=acct")])
@pytest.mark.parametrize("folders", [(".", ".."), ("..", ".")], ids=["inner-then-outer", "outer-then-inner"])
def test_an_edit_seen_from_two_nested_folders_is_read_once(
    tmp_path: Path,
    label: str,
    description: str,
    name: str,
    first: str,
    second: str,
    directive: str,
    folders: tuple[str, ...],
) -> None:
    """
    Arrange: a finished file, surveyed from its folder and the folder above, that is then edited.
    Act: survey both folders, in either order, and finish every range that is handed out.
    Assert: the new text is handed out once, the file has one content hash, and both mentions are held.
    """
    database, file = surveyed(tmp_path, name, first.encode())
    survey(database, file.parent.parent)
    entity = made(database, label, description)
    finished(database, lease_range(database), directive, entity)
    file.write_bytes(second.encode())
    for folder in folders:
        survey(database, file.parent / folder)

    leases = every_lease(database)
    for leased in leases:
        finished(database, leased, directive, entity)

    assert [each.text for each in leases] == [second]
    assert hashes(database, file)[0] == [sha256(second.encode()).hexdigest()]
    assert len(mentions(database, [entity])) == len([first, second])
