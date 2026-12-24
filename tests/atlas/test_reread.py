from collections.abc import Callable
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

import hypothesis
import pytest
from hypothesis import HealthCheck, given
from hypothesis import strategies as st
from sqlalchemy import Connection, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.models.changes import Rehashed
from agent_skills_mcp.atlas.models.entities import Mentioned
from agent_skills_mcp.atlas.models.extraction import Decided, Item, Stage
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.entities import get_mentions
from agent_skills_mcp.atlas.tools.extraction import commit, count_ranges, mark, revise

from .files import survey_files
from .ranges import build_match, commit_once, finish_range, lease_every_range, lease_next_range, mark_once
from .reads import find_inventoried, read_history
from .tools import call_store, run_tool, survey_location
from .writes import create_entity, end_leases


def survey_file(tmp_path: Path, name: str, data: bytes, **chosen: object) -> tuple[Settings, Path]:
    settings, location = survey_files(tmp_path, {name: data}, **chosen)
    return settings, location / name


def edit_file(settings: Settings, file: Path, data: bytes) -> None:
    file.unlink()
    file.write_bytes(data)
    survey_location(settings, str(file.parent))


def link_file(settings: Settings, file: Path, target: str) -> None:
    file.unlink()
    file.symlink_to(target)
    survey_location(settings, str(file.parent))


def list_lines(found: list[Mentioned]) -> list[int]:
    return [each.line for each in found]


def read_hash(connection: Connection, entity: int) -> str | None:
    return connection.scalar(
        select(orm.Version.hash).join(orm.File, orm.File.version == orm.Version.id).where(orm.File.entity == entity)
    )


def read_hashes(settings: Settings, file: Path) -> tuple[str | None, list[tuple[str, str]]]:
    store = settings.get_engine()
    entity = call_store(store, find_inventoried, str(file.resolve()))
    assert entity is not None
    changed = [
        (each.before, each.after) for each in call_store(store, read_history, entity) if isinstance(each, Rehashed)
    ]
    return call_store(store, read_hash, entity), changed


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
    settings, file = survey_file(tmp_path, name, first.encode())
    entity = create_entity(settings.get_engine(), label, description, [])
    finish_range(settings, lease_next_range(settings), [directive], entity)
    before = run_tool(settings, get_mentions, [entity]).result
    edit_file(settings, file, second.encode())

    leased = lease_next_range(settings)
    finish_range(settings, leased, [directive], entity)

    after = run_tool(settings, get_mentions, [entity]).result
    assert (leased.stage, leased.text) == (Stage.MARK, second)
    assert all(each in after for each in before)
    assert list_lines(after) == expected
    assert lease_every_range(settings) == []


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
    settings, file = survey_file(tmp_path, name, b"")
    entity = create_entity(settings.get_engine(), label, description, [])
    read: list[str] = []
    held: list[Mentioned] = []

    for text in texts:
        edit_file(settings, file, text.encode())
        leases = lease_every_range(settings)
        for leased in leases:
            finish_range(settings, leased, [directive], entity)
        now = run_tool(settings, get_mentions, [entity]).result
        assert [each.text for each in leases] == ([text] if text and text not in read else [])
        assert all(each in now for each in held)
        assert len(now) == len(held) + len(leases)
        found = run_tool(settings, count_ranges)
        assert (found.not_leased, found.files_changed, found.files_missing, found.done) == (0, 0, 0, int(bool(text)))
        read.append(text)
        held = now


@hypothesis.settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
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
    settings, file = survey_file(tmp_path_factory.mktemp(name), name, texts[0])

    for data in texts[1:]:
        edit_file(settings, file, data)

    hashes = [sha256(data).hexdigest() for data in texts]
    assert read_hashes(settings, file) == (
        hashes[-1],
        [(before, after) for before, after in pairwise(hashes) if before != after],
    )


def mark_first_range(
    base: Path, name: str, first: str, limit: int, directive: str
) -> tuple[Settings, Path, list[Item]]:
    settings, file = survey_file(base, name, first.encode(), range_max=limit)
    leased = lease_next_range(settings)
    marked = run_tool(settings, mark, leased.range, [directive]).result
    run_tool(settings, commit, leased.range)
    end_leases(settings)
    return settings, file, marked


@pytest.mark.parametrize(("name", "limit", "directive"), [("f.txt", 2, "text=a")])
@pytest.mark.parametrize(
    ("first", "second"),
    [pytest.param("a\nb\nc\n", "x\ny\nz\n", id="same-cuts"), pytest.param("a\nb\n", "x\ny\nz\n", id="more-ranges")],
)
def test_an_edited_file_gives_the_ranges_of_its_new_text(
    tmp_path: Path, name: str, limit: int, directive: str, first: str, second: str
) -> None:
    """
    Arrange: a file of several ranges, one with its mark stage committed and its lease ended. The file is then edited
    and surveyed.
    Act: lease all.
    Assert: each range of the new text is handed out, and none of the old text.
    """
    settings, file, _ = mark_first_range(tmp_path, name, first, limit, directive)
    edit_file(settings, file, second.encode())

    leases = lease_every_range(settings)

    assert [each.text for each in leases] == second.splitlines(keepends=True)


@pytest.mark.parametrize(("name", "limit", "directive"), [("f.txt", 2, "text=a")])
@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        pytest.param(
            "a\nb\nc\n",
            "x\ny\nz\n",
            [(Stage.RESOLVE, "a\n"), (Stage.MARK, "b\n"), (Stage.MARK, "c\n")],
            id="same-cuts",
        ),
        pytest.param("a\nb\n", "x\ny\nz\n", [(Stage.RESOLVE, "a\n"), (Stage.MARK, "b\n")], id="more-ranges"),
    ],
)
def test_unfinished_ranges_of_an_old_version_go_on_when_it_is_back(
    tmp_path: Path, name: str, limit: int, directive: str, first: str, second: str, expected: list[tuple[Stage, str]]
) -> None:
    """
    Arrange: a file of several ranges, one with its mark stage committed and its lease ended. The file is edited and
    surveyed, then changed back and surveyed.
    Act: lease all.
    Assert: the first text goes on where it stopped. The marked range is at stage resolve with its item, and the others
    are at stage mark.
    """
    settings, file, marked = mark_first_range(tmp_path, name, first, limit, directive)
    edit_file(settings, file, second.encode())
    edit_file(settings, file, first.encode())

    leases = lease_every_range(settings)

    assert [(each.stage, each.text) for each in leases] == expected
    assert [item.id for each in leases for item in each.items] == [each.id for each in marked]


@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize(("first", "second"), [("a\nb\n", "x\ny\n")])
def test_ranges_of_an_old_version_are_not_leased_before_the_next_survey(
    tmp_path: Path, name: str, first: str, second: str
) -> None:
    """
    Arrange: a file cut into ranges, surveyed again after an edit, then changed back on disk without a survey.
    Act: lease, and read the status.
    Assert: no range is handed out, and the file counts as changed, because the latest survey found the other version.
    """
    settings, file = survey_file(tmp_path, name, first.encode(), range_max=len(first) // 2)
    lease_next_range(settings)
    edit_file(settings, file, second.encode())
    file.write_bytes(first.encode())

    leases = lease_every_range(settings)

    found = run_tool(settings, count_ranges)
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
    settings, file = survey_file(tmp_path, name, first.encode())
    entity, other = (
        create_entity(settings.get_engine(), label, description, []),
        create_entity(settings.get_engine(), description, label, []),
    )
    item = finish_range(settings, lease_next_range(settings), [directive], entity)
    [before] = run_tool(settings, get_mentions, [entity]).result
    edit_file(settings, file, second.encode())

    result = run_tool(settings, revise, [build_match(item, other)]).result

    assert result == [Decided(item=item, entity=other)]
    assert run_tool(settings, get_mentions, [other]).result == [before.model_copy(update={"entity": other})]


def parametrize_edited_texts() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("name", "first", "second", "directive"), [("f.txt", "acct\n", "new acct\n", "text=acct")]
    )


def edit_marked_file(folder: Path, name: str, first: str, second: str, directive: str) -> tuple[Settings, int]:
    settings, file = survey_file(folder, name, first.encode())
    leased = lease_next_range(settings)
    run_tool(settings, mark, leased.range, [directive])
    edit_file(settings, file, second.encode())
    return settings, leased.range


@parametrize_edited_texts()
@pytest.mark.parametrize("said", ["changed since"])
@pytest.mark.parametrize("call", [mark_once, commit_once])
def test_a_lease_on_the_old_version_is_refused_after_the_edit(
    tmp_path: Path,
    name: str,
    first: str,
    second: str,
    directive: str,
    call: Callable[[Settings, int, str], object],
    said: str,
) -> None:
    """
    Arrange: a leased and marked range of a file that is then edited and surveyed again.
    Act: mark or commit under the old lease.
    Assert: the call is refused because the file changed.
    """
    settings, held = edit_marked_file(tmp_path, name, first, second, directive)

    with pytest.raises(Refusal, match=said):
        call(settings, held, directive)


@parametrize_edited_texts()
def test_the_next_lease_after_the_edit_has_the_new_text(
    tmp_path: Path, name: str, first: str, second: str, directive: str
) -> None:
    """
    Arrange: a leased and marked range of a file that is then edited and surveyed again.
    Act: lease a range.
    Assert: it has the new text.
    """
    settings, _ = edit_marked_file(tmp_path, name, first, second, directive)

    leased = lease_next_range(settings)

    assert leased.text == second


@pytest.mark.parametrize("name", ["f.txt"])
@pytest.mark.parametrize("limit", [2])
@pytest.mark.parametrize(("first", "second"), [("a\nb\n", "x\ny\n"), ("a\nb\nc\n", "x\n")])
def test_unfinished_ranges_of_an_old_version_do_not_hide_the_new_ones(
    tmp_path: Path, name: str, limit: int, first: str, second: str
) -> None:
    """
    Arrange: a file with unfinished ranges, edited and surveyed again, whose new ranges are leased until the leases end.
    Act: lease all.
    Assert: each range of the new version is handed out again, and none of the old version.
    """
    settings, file = survey_file(tmp_path, name, first.encode(), range_max=limit)
    lease_every_range(settings)
    edit_file(settings, file, second.encode())
    lease_every_range(settings)
    end_leases(settings)

    leases = lease_every_range(settings)

    assert [each.text for each in leases] == second.splitlines(keepends=True)


@parametrize_terms()
@pytest.mark.parametrize(("name", "text", "directive"), [("f.txt", "acct\n", "text=acct")])
@pytest.mark.parametrize(
    "later",
    [pytest.param([b"\xff\xfe"], id="binary"), pytest.param([b"\xff\xfe", b"acct\n"], id="binary-then-the-text-again")],
)
def test_a_finished_text_file_that_turns_binary_keeps_its_mentions(
    tmp_path: Path, label: str, description: str, name: str, text: str, directive: str, later: list[bytes]
) -> None:
    """
    Arrange: a finished text file with a mention. Its bytes are replaced by binary data and surveyed, and in one case
    the text is then restored and surveyed.
    Act: lease all.
    Assert: nothing is handed out, the file does not count as changed, and the mentions stay as they are.
    """
    settings, file = survey_file(tmp_path, name, text.encode())
    entity = create_entity(settings.get_engine(), label, description, [])
    finish_range(settings, lease_next_range(settings), [directive], entity)
    before = run_tool(settings, get_mentions, [entity]).result
    for data in later:
        edit_file(settings, file, data)

    leases = lease_every_range(settings)

    assert before
    assert leases == []
    assert run_tool(settings, count_ranges).files_changed == 0
    assert run_tool(settings, get_mentions, [entity]).result == before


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
    settings, file = survey_file(tmp_path, name, first.encode())
    survey_location(settings, str(file.parent.parent))
    entity = create_entity(settings.get_engine(), label, description, [])
    finish_range(settings, lease_next_range(settings), [directive], entity)
    file.write_bytes(second.encode())
    for folder in folders:
        survey_location(settings, str(file.parent / folder))

    leases = lease_every_range(settings)
    for leased in leases:
        finish_range(settings, leased, [directive], entity)

    assert [each.text for each in leases] == [second]
    assert read_hashes(settings, file)[0] == sha256(second.encode()).hexdigest()
    assert len(run_tool(settings, get_mentions, [entity]).result) == len([first, second])
