from collections.abc import Callable
from hashlib import sha256
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import update

from agent_skills_mcp.atlas import log, orm
from agent_skills_mcp.atlas.chunks import FileChanged, Stage
from agent_skills_mcp.atlas.decisions import Decided, Match, Matched
from agent_skills_mcp.atlas.editing import Create
from agent_skills_mcp.atlas.leasing import Leased, NothingLeft
from agent_skills_mcp.atlas.lookup import Mentioned
from agent_skills_mcp.atlas.mcp import (
    commit_range,
    count_ranges,
    get_mentions,
    lease_range,
    list_inventory,
    mark_range,
    resolve_range,
    revise_decisions,
)
from agent_skills_mcp.atlas.places import find_inventoried
from agent_skills_mcp.atlas.records import StringValue, Value, build_server_agent
from agent_skills_mcp.atlas.statements import list_statements
from agent_skills_mcp.atlas.vocabulary import Start

from .reads import write_edits
from .tools import call_store, open_store, run_tool


def survey_file(tmp_path: Path, name: str, data: bytes) -> tuple[Path, Path]:
    database, file = tmp_path / "atlas.sqlite3", tmp_path / "repo" / name
    file.parent.mkdir()
    file.write_bytes(data)
    run_tool(database, list_inventory, str(file.parent))
    return database, file


def edit_file(database: Path, file: Path, data: bytes) -> None:
    file.unlink()
    file.write_bytes(data)
    run_tool(database, list_inventory, str(file.parent))


def link_file(database: Path, file: Path, target: str) -> None:
    file.unlink()
    file.symlink_to(target)
    run_tool(database, list_inventory, str(file.parent))


def create_entity(database: Path, label: str, description: str) -> str:
    store = open_store(database)
    [entity] = write_edits(store, build_server_agent(), [Create(label=label, description=description)])
    return entity


def build_match(item: str, entity: str) -> Matched:
    return Matched(match=Match(item=item, entity=entity))


def finish_range(database: Path, leased: Leased, directive: str, entity: str) -> str:
    [item] = run_tool(database, mark_range, leased.range, [directive])
    run_tool(database, commit_range, leased.range)
    run_tool(database, resolve_range, leased.range, [build_match(item.id, entity)])
    run_tool(database, commit_range, leased.range)
    return item.id


def mark_once(database: Path, leased: str, directive: str) -> object:
    return run_tool(database, mark_range, leased, [directive])


def commit_once(database: Path, leased: str, _directive: str) -> object:
    return run_tool(database, commit_range, leased)


def end_leases(database: Path) -> None:
    with open_store(database).begin() as connection:
        connection.execute(update(orm.Lease).values(held_until=0))


def lease_every_range(database: Path) -> list[Leased]:
    found: list[Leased] = []
    while True:
        try:
            found.append(run_tool(database, lease_range))
        except NothingLeft:
            return found


def list_lines(found: list[Mentioned]) -> list[int]:
    return [each.line for each in found]


def require_string(value: Value) -> str:
    match value:
        case StringValue(value=text):
            return text
        case other:
            pytest.fail(f"{other} is not a string")


def read_hashes(database: Path, file: Path) -> tuple[list[str], list[str]]:
    store = open_store(database)
    entity = call_store(store, find_inventoried, str(file.resolve()))
    assert entity is not None
    logged = [
        require_string(each.value)
        for change in call_store(store, log.list_changes)
        if change.entity == entity
        for each in change.body.added
        if each.property == Start.CONTENT_HASH
    ]
    held = [
        require_string(each.value)
        for each in call_store(store, list_statements, entity)
        if each.property == Start.CONTENT_HASH
    ]
    return held, logged


def parametrize_terms() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(("label", "description"), [("ledger", "table of postings")])


@parametrize_terms()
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
    database, file = survey_file(tmp_path, name, first.encode())
    entity = create_entity(database, label, description)
    finish_range(database, run_tool(database, lease_range), directive, entity)
    before = run_tool(database, get_mentions, [entity])
    edit_file(database, file, second.encode())

    leased = run_tool(database, lease_range)
    finish_range(database, leased, directive, entity)

    after = run_tool(database, get_mentions, [entity])
    assert (leased.stage, leased.text) == (Stage.MARK, second)
    assert all(each in after for each in before)
    assert list_lines(after) == expected
    assert lease_every_range(database) == []


@parametrize_terms()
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
    database, file = survey_file(tmp_path, name, b"")
    entity = create_entity(database, label, description)
    read: list[str] = []
    held: list[Mentioned] = []

    for text in texts:
        edit_file(database, file, text.encode())
        leases = lease_every_range(database)
        for leased in leases:
            finish_range(database, leased, directive, entity)
        now = run_tool(database, get_mentions, [entity])
        assert [each.text for each in leases] == ([text] if text and text not in read else [])
        assert all(each in now for each in held)
        assert len(now) == len(held) + len(leases)
        found = run_tool(database, count_ranges)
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
    database, file = survey_file(tmp_path_factory.mktemp(name), name, texts[0])

    for data in texts[1:]:
        edit_file(database, file, data)

    changes = [data for index, data in enumerate(texts) if index == 0 or data != texts[index - 1]]
    assert read_hashes(database, file) == (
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
    Arrange: a file of several ranges. One of them has its mark stage committed and its lease ended. The others are not
    leased.
    Act: edit the file and survey, lease all, then change it back and survey, and lease all.
    Assert: the edited file gives each of its own ranges. The first text goes on where it stopped. The marked range is at
    stage resolve with its item, and the others are at stage mark.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database, file = survey_file(tmp_path, name, first.encode())
    leased = run_tool(database, lease_range)
    marked = run_tool(database, mark_range, leased.range, [directive])
    run_tool(database, commit_range, leased.range)
    end_leases(database)

    edit_file(database, file, second.encode())
    new = lease_every_range(database)
    edit_file(database, file, first.encode())
    back = lease_every_range(database)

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
    database, file = survey_file(tmp_path, name, first.encode())
    run_tool(database, lease_range)
    edit_file(database, file, second.encode())
    file.write_bytes(first.encode())

    found = run_tool(database, count_ranges)
    leases = lease_every_range(database)

    assert (found.not_leased, found.files_changed) == (0, 1)
    assert leases == []


@parametrize_terms()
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
    database, file = survey_file(tmp_path, name, first.encode())
    entity, other = create_entity(database, label, description), create_entity(database, description, label)
    item = finish_range(database, run_tool(database, lease_range), directive, entity)
    [before] = run_tool(database, get_mentions, [entity])
    edit_file(database, file, second.encode())

    result = run_tool(database, revise_decisions, [build_match(item, other)])

    assert result == [Decided(item=item, entity=other)]
    assert run_tool(database, get_mentions, [other]) == [before.model_copy(update={"entity": other})]


def parametrize_edited_texts() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("name", "first", "second", "directive"), [("f.txt", "acct\n", "new acct\n", "text=acct")]
    )


def edit_marked_file(folder: Path, name: str, first: str, second: str, directive: str) -> tuple[Path, str]:
    database, file = survey_file(folder, name, first.encode())
    leased = run_tool(database, lease_range)
    run_tool(database, mark_range, leased.range, [directive])
    edit_file(database, file, second.encode())
    return database, leased.range


@parametrize_edited_texts()
@pytest.mark.parametrize("call", [mark_once, commit_once])
def test_a_lease_on_the_old_version_is_refused_after_the_edit(
    tmp_path: Path, name: str, first: str, second: str, directive: str, call: Callable[[Path, str, str], object]
) -> None:
    """
    Arrange: a leased and marked range of a file that is then edited and surveyed again.
    Act: mark or commit under the old lease.
    Assert: the call is refused because the file changed.
    """
    database, held = edit_marked_file(tmp_path, name, first, second, directive)

    with pytest.raises(FileChanged):
        call(database, held, directive)


@parametrize_edited_texts()
def test_the_next_lease_after_the_edit_has_the_new_text(
    tmp_path: Path, name: str, first: str, second: str, directive: str
) -> None:
    """
    Arrange: a leased and marked range of a file that is then edited and surveyed again.
    Act: lease a range.
    Assert: it has the new text.
    """
    database, _ = edit_marked_file(tmp_path, name, first, second, directive)

    leased = run_tool(database, lease_range)

    assert leased.text == second


@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize("target", ["g.txt", "docs/g.txt"])
def test_a_link_replaced_by_a_file_with_the_same_bytes_is_read(tmp_path: Path, name: str, target: str) -> None:
    """
    Arrange: a surveyed symbolic link, whose content is its target path, replaced by a text file of that same content.
    Act: survey again and lease all.
    Assert: the text of the file is handed out.
    """
    database, file = survey_file(tmp_path, name, b"")
    link_file(database, file, target)
    edit_file(database, file, target.encode())

    leases = lease_every_range(database)

    assert [each.text for each in leases] == [target]


@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize("target", ["g.txt"])
def test_a_file_replaced_by_a_link_with_the_same_bytes_is_not_changed(tmp_path: Path, name: str, target: str) -> None:
    """
    Arrange: a surveyed text file replaced by a symbolic link whose target path is the file's text.
    Act: survey again, read the status and lease all.
    Assert: the link does not count as a changed file, and nothing is handed out.
    """
    database, file = survey_file(tmp_path, name, target.encode())
    link_file(database, file, target)

    found = run_tool(database, count_ranges)
    leases = lease_every_range(database)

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
    database, file = survey_file(tmp_path, name, first.encode())
    lease_every_range(database)
    edit_file(database, file, second.encode())
    lease_every_range(database)
    end_leases(database)

    leases = lease_every_range(database)

    assert [each.text for each in leases] == second.splitlines(keepends=True)


@parametrize_terms()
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
    database, file = survey_file(tmp_path, name, text.encode())
    entity = create_entity(database, label, description)
    finish_range(database, run_tool(database, lease_range), directive, entity)
    before = run_tool(database, get_mentions, [entity])

    for data in (binary, text.encode()):
        edit_file(database, file, data)
        assert lease_every_range(database) == []
        assert run_tool(database, count_ranges).files_changed == 0
        assert run_tool(database, get_mentions, [entity]) == before


@parametrize_terms()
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
    database, file = survey_file(tmp_path, name, first.encode())
    run_tool(database, list_inventory, str(file.parent.parent))
    entity = create_entity(database, label, description)
    finish_range(database, run_tool(database, lease_range), directive, entity)
    file.write_bytes(second.encode())
    for folder in folders:
        run_tool(database, list_inventory, str(file.parent / folder))

    leases = lease_every_range(database)
    for leased in leases:
        finish_range(database, leased, directive, entity)

    assert [each.text for each in leases] == [second]
    assert read_hashes(database, file)[0] == [sha256(second.encode()).hexdigest()]
    assert len(run_tool(database, get_mentions, [entity])) == len([first, second])
