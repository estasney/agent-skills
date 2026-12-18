import hashlib
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import quote

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from data_atlas.fragments import Directive
from data_atlas.inventory import survey
from data_atlas.linking import spans
from data_atlas.marking import MarkResult, Range, TextChanged, UnknownRange, lease_range, mark_range
from data_atlas.store import Start, Store, StringValue, UnknownEntity, opened
from data_atlas.supervisor import remaining
from data_atlas.work import NothingOpen

from .conftest import Clock

Atlas = Callable[[Mapping[str, str | bytes]], tuple[Store, str]]


def lease_all(store: Store, scope: str | None) -> list[Range]:
    found: list[Range] = []
    while True:
        try:
            got = lease_range(store, scope)
        except NothingOpen:
            return found
        mark_range(store, got.id, [])
        found.append(got)


def stored(store: Store) -> list[tuple[int, int, str]]:
    return [(each.start, each.stop, each.quote) for each in spans(store, "1 = 1")]


def fragment(prefix: str, start: str, end: str, suffix: str) -> str:
    def encoded(term: str) -> str:
        return quote(term, safe="").replace("-", "%2D")

    terms = [
        *([f"{encoded(prefix)}-"] if prefix else []),
        encoded(start),
        *([encoded(end)] if end else []),
        *([f"-{encoded(suffix)}"] if suffix else []),
    ]
    return "text=" + ",".join(terms)


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [
        ("ab\ncd\nef\n", 7, [(0, 6), (6, 9)]),
        ("abcdef", 4, [(0, 4), (4, 6)]),
        ("\u2603\u2603\n\u00e9\u00e9\n", 4, [(0, 3), (3, 6)]),
        ("one\n", 100, [(0, 4)]),
    ],
)
def test_ranges_hand_out_the_text_in_limited_pieces(
    monkeypatch: pytest.MonkeyPatch, atlas: Atlas, text: str, limit: int, expected: list[tuple[int, int]]
) -> None:
    """
    Arrange: a surveyed text and a range limit in code points.
    Act: lease a range and mark it with no fragments, until the lease fails.
    Assert: the ranges are the expected ones, in order, each within the limit and ending at a line end where the
    limit allows, and their texts join to the whole text.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", str(limit))
    store, source = atlas({"f.txt": text})
    found = lease_all(store, source)
    assert [(each.start, each.end) for each in found] == expected, f"ranges {found}"
    assert "".join(each.text for each in found) == text, f"ranges do not join to the text: {found}"


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(text=st.text(st.sampled_from("ab \n\u00e9\u2603"), min_size=1, max_size=40), limit=st.integers(1, 9))
def test_generated_texts_are_covered_by_ranges(tmp_path_factory: pytest.TempPathFactory, text: str, limit: int) -> None:
    """
    Arrange: generated text with line ends and multi-byte code points, and a generated range limit.
    Act: lease a range and mark it with no fragments, until the lease fails.
    Assert: the ranges are consecutive from offset 0, each within the limit, they join to the whole text, and no
    text is left in remaining.
    """
    folder = tmp_path_factory.mktemp("ranges")
    (folder / "repo").mkdir()
    (folder / "repo" / "f.txt").write_bytes(text.encode())
    with pytest.MonkeyPatch.context() as patched:
        patched.setenv("DATA_ATLAS_RANGE_MAX", str(limit))
        database = folder / "data-atlas.sqlite3"
        source = survey(database, folder / "repo").source
        store = opened(database)
        try:
            found = lease_all(store, source)
            left = remaining(store, source).texts
        finally:
            store.close()
    assert [each.start for each in found] == [0, *[each.end for each in found[:-1]]], f"gaps in {found}"
    assert all(0 < each.end - each.start <= limit for each in found), f"a range breaks the limit: {found}"
    assert "".join(each.text for each in found) == text, f"ranges do not join: {found}"
    assert left == 0, "a covered text is still remaining"


@st.composite
def pieces(draw: st.DrawFn) -> tuple[str, Directive]:
    text: str = draw(st.text(st.sampled_from("ab -,&%\n\u00e9\u2603"), min_size=1, max_size=30))
    start: int = draw(st.integers(0, len(text) - 1))
    end: int = draw(st.integers(start + 1, len(text)))
    before: int = draw(st.integers(0, start))
    after: int = draw(st.integers(end, len(text)))
    cut: int = draw(st.integers(start + 1, end))
    return text, Directive(text[before:start], text[start:cut], text[cut:end], text[end:after])


def by_rule_m(text: str, wanted: Directive) -> list[tuple[int, int]]:
    prefix, start, end, suffix = (each or "" for each in wanted)
    found: list[tuple[int, int]] = []
    for at in range(len(text)):
        if not text.startswith(start, at) or not text[:at].endswith(prefix):
            continue
        stop: int = at + len(start)
        if end:
            later: int = text.find(end, stop)
            if later < 0:
                continue
            stop = later + len(end)
        if text.startswith(suffix, stop):
            found.append((at, stop))
    return found


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(case=pieces())
def test_generated_fragments_resolve_by_rule_m(
    tmp_path_factory: pytest.TempPathFactory, case: tuple[str, Directive]
) -> None:
    """
    Arrange: generated text over a small alphabet that forces repeats, and a fragment for a span in it, with
    the text just before as prefix, the text just after as suffix, and the span split into start and end terms,
    each of the optional terms present or empty.
    Act: lease the whole text as one range and mark the fragment.
    Assert: when the terms have exactly one position by rule M, that position and its quote are stored; otherwise
    the fragment fails alone and nothing is stored.
    """
    text, terms = case
    folder = tmp_path_factory.mktemp("rule-m")
    (folder / "repo").mkdir()
    (folder / "repo" / "f.txt").write_bytes(text.encode())
    database = folder / "data-atlas.sqlite3"
    source = survey(database, folder / "repo").source
    store = opened(database)
    try:
        got = lease_range(store, source)
        result = mark_range(store, got.id, [fragment(*(each or "" for each in terms))])
        found = stored(store)
    finally:
        store.close()
    expected = by_rule_m(text, terms)
    match expected:
        case [(at, stop)]:
            assert found == [(at, stop, text[at:stop])], f"{terms} in {text!r} stored {found}"
            assert result == MarkResult(stored=1), f"{terms} in {text!r} gave {result}"
        case _:
            assert found == [], f"{terms} in {text!r} stored {found} for {expected}"
            assert result.stored == 0 and len(result.failed) == 1, f"{terms} in {text!r} gave {result}"


@pytest.mark.parametrize(
    ("text", "fragments", "count", "bad"),
    [
        ("the order_total column\n", ["text=order_total", "text=missing"], 1, ["text=missing"]),
        ("a b a\n", ["text=a", "text=b", "text=b"], 1, ["text=a"]),
        ("plain\n", [], 0, []),
    ],
)
def test_mark_stores_each_good_fragment_and_names_each_failed_one(
    atlas: Atlas, text: str, fragments: list[str], count: int, bad: list[str]
) -> None:
    """
    Arrange: a leased range and fragments, some that match one place and some that match none or many.
    Act: mark the range with them.
    Assert: the result counts the stored mentions, names each failed fragment, and the range is marked either way.
    """
    store, source = atlas({"f.txt": text})
    got = lease_range(store, source)
    result = mark_range(store, got.id, fragments)
    assert result.stored == count, f"stored {result.stored}, expected {count}"
    assert [each.fragment for each in result.failed] == bad, f"failed {result.failed}"
    assert remaining(store, source).texts == 0, "the range is not marked"


@pytest.mark.parametrize(("text", "fragments"), [("x customer y\n", ["text=customer"]), ("a\nb\n", [])])
def test_mark_again_returns_the_same_result_and_stores_nothing_twice(
    atlas: Atlas, text: str, fragments: list[str]
) -> None:
    """
    Arrange: a range marked once.
    Act: mark the same range again with the same fragments.
    Assert: the second result equals the first, and each mention is stored once.
    """
    store, source = atlas({"f.txt": text})
    got = lease_range(store, source)
    first = mark_range(store, got.id, fragments)
    before = stored(store)
    second = mark_range(store, got.id, fragments)
    assert second == first, f"{second} differs from {first}"
    assert stored(store) == before, "the second mark stored mentions again"


@pytest.mark.parametrize(("text", "tampered"), [("abc\n", "abd\n"), ("\u2603\n", "\u2603\u2603\n")])
def test_mark_fails_and_stores_nothing_when_the_stored_text_does_not_match_its_version(
    atlas: Atlas, text: str, tampered: str
) -> None:
    """
    Arrange: a leased range whose stored text was changed so that it no longer hashes to its version.
    Act: mark the range.
    Assert: the mark raises TextChanged, stores nothing and leaves the range not marked.
    """
    store, source = atlas({"f.txt": text})
    got = lease_range(store, source)
    store.connection.execute("UPDATE text SET body = ? WHERE version = ?", (tampered, got.version))
    with pytest.raises(TextChanged):
        mark_range(store, got.id, [f"text={quote(text[0])}"])
    assert stored(store) == [], "a failed mark stored mentions"
    assert remaining(store, source).texts == 1, "a failed mark marked the range"


@pytest.mark.parametrize(("before", "after"), [("first text\n", "other text!\n"), ("x\n", "y\n")])
def test_a_file_changed_on_disk_after_listing_is_leased_from_the_stored_text(
    atlas: Atlas, tmp_path: Path, before: str, after: str
) -> None:
    """
    Arrange: a surveyed text file whose bytes on disk change after listing.
    Act: lease a range.
    Assert: the range holds the listed text and its version is the hash of the listed bytes.
    """
    store, source = atlas({"f.txt": before})
    (tmp_path / "repo1" / "f.txt").write_text(after)
    got = lease_range(store, source)
    assert got.text == before, f"leased {got.text!r}, expected the listed text {before!r}"
    assert got.version == hashlib.sha256(before.encode()).hexdigest(), "the version is not the listed one"


@pytest.mark.parametrize(("before", "after", "wanted"), [("the key\n", "the lock\n", "key"), ("a b\n", "c d\n", "b")])
def test_a_file_changed_on_disk_after_listing_is_marked_against_the_listed_version(
    atlas: Atlas, tmp_path: Path, before: str, after: str, wanted: str
) -> None:
    """
    Arrange: a leased range of a text file whose bytes on disk change before the mark.
    Act: mark a fragment of the listed text.
    Assert: the mention is stored with its quote from the listed text.
    """
    store, source = atlas({"f.txt": before})
    got = lease_range(store, source)
    (tmp_path / "repo1" / "f.txt").write_text(after)
    assert mark_range(store, got.id, [f"text={wanted}"]) == MarkResult(stored=1)
    at = before.index(wanted)
    assert stored(store) == [(at, at + len(wanted), wanted)], f"stored {stored(store)}"


@pytest.mark.parametrize(("text", "limit"), [("ab\ncd\nef\n", 3), ("x\ny\n", 2)])
def test_a_leased_range_is_not_leased_again_until_its_lease_ends(
    monkeypatch: pytest.MonkeyPatch, atlas: Atlas, clock: Clock, text: str, limit: int
) -> None:
    """
    Arrange: a surveyed text, a range limit, and a clock.
    Act: lease ranges without marking them until the lease fails, then move the clock past the lease and lease again.
    Assert: the held ranges do not overlap and cover the text, the failure gives the time the first lease ends, and
    after it ends the first range is leased again with its id.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", str(limit))
    store, source = atlas({"f.txt": text})
    held: list[Range] = []
    while sum(each.end - each.start for each in held) < len(text):
        held.append(lease_range(store, source))
    with pytest.raises(NothingOpen, match="first lease ends"):
        lease_range(store, source)
    assert "".join(each.text for each in held) == text, f"held ranges overlap or leave gaps: {held}"
    clock.now += 601
    assert lease_range(store, source) == held[0], "the expired range was not leased again"


@pytest.mark.parametrize("files", [{"a.txt": "a\n"}, {"x/b.md": "b\n", "c.txt": "c\n"}])
def test_lease_fails_with_a_reason_when_nothing_is_open(atlas: Atlas, files: dict[str, str]) -> None:
    """
    Arrange: a source whose texts are all marked.
    Act: lease a range with the source as scope and with no scope.
    Assert: both leases raise NothingOpen.
    """
    store, source = atlas(files)
    lease_all(store, source)
    with pytest.raises(NothingOpen):
        lease_range(store, source)
    with pytest.raises(NothingOpen):
        lease_range(store, None)


@pytest.mark.parametrize(
    ("files", "folder", "inside"),
    [
        ({"a/one.txt": "1\n", "b/two.txt": "2\n"}, "a", ["a/one.txt"]),
        ({"d/x.md": "x\n", "d/e/y.md": "y\n", "z.md": "z\n"}, "d", ["d/e/y.md", "d/x.md"]),
    ],
)
def test_a_scope_leases_only_texts_inside_it_in_path_order(
    atlas: Atlas, files: dict[str, str], folder: str, inside: list[str]
) -> None:
    """
    Arrange: a source with texts in several directories.
    Act: lease ranges with one directory as scope until the lease fails.
    Assert: the ranges come from the texts inside that directory, in path order, and remaining counts the rest.
    """
    store, _ = atlas(files)
    [scope] = store.with_value(Start.PATH, StringValue(value=folder))
    found = lease_all(store, scope)
    assert [each.path for each in found] == inside, f"leased {[each.path for each in found]}"
    assert remaining(store, None).texts == len(files) - len(inside), "remaining does not count the other texts"


@pytest.mark.parametrize("scope", ["Q999", "P999"])
def test_an_unknown_scope_is_refused(atlas: Atlas, scope: str) -> None:
    """
    Arrange: a surveyed source and an entity id that does not exist.
    Act: lease a range with it as scope.
    Assert: the lease raises UnknownEntity.
    """
    store, _ = atlas({"a.txt": "a\n"})
    with pytest.raises(UnknownEntity):
        lease_range(store, scope)


@pytest.mark.parametrize("range_id", ["999", "x1"])
def test_mark_refuses_a_range_no_lease_returned(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a surveyed source and a range id that no lease returned.
    Act: mark it.
    Assert: the mark raises UnknownRange.
    """
    store, _ = atlas({"a.txt": "a\n"})
    with pytest.raises(UnknownRange):
        mark_range(store, range_id, [])


@pytest.mark.parametrize(
    ("files", "count"),
    [({"a.txt": "a\n", "e.txt": ""}, 1), ({"b.bin": b"\xff\xfe", "c.txt": "c\n", "d.txt": "d\n"}, 2)],
)
def test_remaining_counts_texts_with_code_points_not_marked(
    atlas: Atlas, files: dict[str, str | bytes], count: int
) -> None:
    """
    Arrange: a source with text files, empty files and files that are not text.
    Act: read remaining.
    Assert: it counts the texts with code points not marked, and an empty text or a file that is not text is not
    counted.
    """
    store, source = atlas(files)
    assert remaining(store, source).texts == count, f"remaining {remaining(store, source)}"
