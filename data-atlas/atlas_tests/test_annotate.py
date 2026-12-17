import asyncio
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from data_atlas import annotate
from data_atlas.annotate import (
    BadFragment,
    FileChanged,
    FileMissing,
    Marked,
    Mention,
    NothingLeft,
    NotJudged,
    NotListed,
    NotText,
    Pending,
    Refused,
    StaleVersion,
    State,
    Status,
    Text,
    UnknownRange,
    Unmatched,
    files,
    mark,
    read,
    staged,
)
from data_atlas.inventory import Reason, Tag, survey, tag
from data_atlas.mcp import server
from data_atlas.store import Change, Start, StringValue, opened, store_path


def names() -> pytest.MarkDecorator:
    return pytest.mark.parametrize("name", ["f.txt", "sub dir/g-h.md"])


def encoded(term: str) -> str:
    return quote(term, safe="").replace("-", "%2D")


def directive(prefix: str, start: str, end: str, suffix: str) -> str:
    terms: list[str] = [
        *([f"{encoded(prefix)}-"] if prefix else []),
        encoded(start),
        *([encoded(end)] if end else []),
        *([f"-{encoded(suffix)}"] if suffix else []),
    ]
    return "text=" + ",".join(terms)


def placed(root: Path, contents: dict[str, bytes]) -> Path:
    for name, data in contents.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return root


def surveyed(tmp_path: Path, contents: dict[str, bytes]) -> tuple[Path, Path]:
    workspace: Path = tmp_path / "ws"
    location: Path = placed(tmp_path / "repo", contents)
    survey(workspace, location)
    return workspace, location


def paths(workspace: Path, location: Path) -> list[str]:
    return [each.path for each in files(workspace, location)]


def listed_before_text_records(workspace: Path) -> None:
    connection = sqlite3.connect(store_path(workspace))
    try:
        connection.execute("DROP TABLE listed_text")
        connection.commit()
    finally:
        connection.close()


def changes(workspace: Path) -> list[Change]:
    store = opened(workspace)
    try:
        return store.log()
    finally:
        store.close()


def stored_hash(workspace: Path, path: str) -> str:
    store = opened(workspace)
    try:
        return next(
            each.value.value
            for entity in store.with_value(Start.PATH, StringValue(value=path))
            for each in store.statements(entity)
            if each.property == Start.CONTENT_HASH and isinstance(each.value, StringValue)
        )
    finally:
        store.close()


@pytest.mark.parametrize(
    ("contents", "expected"),
    [
        pytest.param(
            {"a.py": b"x = 1\n", "docs/b.md": "Caf\u00e9\n".encode(), "img.png": b"\x89PNG\xff\x00"},
            ["a.py", "docs/b.md"],
            id="binary-left-out",
        ),
        pytest.param(
            {"empty.txt": b"", "bad.txt": b"ok \xc3\x28", "ok.txt": b"k"}, ["ok.txt"], id="empty-done-bad-utf8-out"
        ),
        pytest.param({"z.cfg": b"k=v", "y/x.toml": b"a = 1"}, ["y/x.toml", "z.cfg"], id="all-text"),
    ],
)
def test_files_returns_each_text_file_in_the_listing(
    tmp_path: Path, contents: dict[str, bytes], expected: list[str]
) -> None:
    """
    Arrange: a surveyed location with text files and files that do not decode as UTF-8.
    Act: ask for the text files.
    Assert: the result is the listed path of each text file, and only those.
    """
    workspace, location = surveyed(tmp_path, contents)

    result: list[str] = paths(workspace, location)

    assert result == expected, f"text files {result}, expected {expected}"


@pytest.mark.parametrize(("name", "data"), [("f.txt", b"hello"), ("src/m.py", b"pass\n")])
@pytest.mark.parametrize("reason", list(Reason))
def test_files_does_not_skip_by_tag(tmp_path: Path, name: str, data: bytes, reason: Reason) -> None:
    """
    Arrange: a surveyed location whose one text file is tagged with an inventory reason.
    Act: ask for the text files.
    Assert: the file is returned whatever its tag.
    """
    workspace, location = surveyed(tmp_path, {name: data})
    tag(workspace, location, [Tag(entry=name, reason=reason)])

    result: list[str] = paths(workspace, location)

    assert result == [name], f"a file tagged {reason} was skipped: {result}"


@pytest.mark.parametrize(
    ("target", "link", "data"),
    [("real.txt", "alias.txt", b"content"), ("docs/a.md", "b.md", b"# A\n")],
)
def test_symbolic_links_are_not_text_files(tmp_path: Path, target: str, link: str, data: bytes) -> None:
    """
    Arrange: a location with a text file and a symbolic link to it, surveyed.
    Act: ask for the text files.
    Assert: the target is returned and the link is not.
    """
    location: Path = placed(tmp_path / "repo", {target: data})
    (location / link).symlink_to(location / target)
    survey(tmp_path / "ws", location)

    result: list[str] = paths(tmp_path / "ws", location)

    assert result == [target], f"text files {result} should hold only the target"


@pytest.mark.parametrize(
    ("target", "link", "data"),
    [("real.txt", "alias.txt", b"content"), ("docs/a.md", "b.md", b"# A\n")],
)
def test_read_refuses_a_symbolic_link(tmp_path: Path, target: str, link: str, data: bytes) -> None:
    """
    Arrange: a location with a text file and a symbolic link to it, surveyed.
    Act: read the link by its listed path.
    Assert: the read fails as not text.
    """
    location: Path = placed(tmp_path / "repo", {target: data})
    (location / link).symlink_to(location / target)
    survey(tmp_path / "ws", location)

    with pytest.raises(NotText):
        read(tmp_path / "ws", location, link)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("a.py", "x = 1\n"),
        ("docs/b.md", "# Title\n\nCaf\u00e9 \u2014 na\u00efve \u2603\n"),
        ("deep/er/c.txt", "x"),
        ("d.cfg", "\ufeffkey = value\r\n"),
    ],
)
def test_read_returns_exact_text_and_the_stored_version(tmp_path: Path, name: str, text: str) -> None:
    """
    Arrange: a surveyed location that holds one UTF-8 file, unchanged since the survey.
    Act: read the file by its path relative to the location.
    Assert: one range covers the whole text, its text is the decoded content as written, and the version is the
    content hash stored for the file.
    """
    workspace, location = surveyed(tmp_path, {name: text.encode()})

    result: Text = read(workspace, location, name)

    assert result == Text(version=stored_hash(workspace, name), start=0, end=len(text), text=text), (
        f"read of {name} gave {result}"
    )


@pytest.mark.parametrize(
    ("name", "before", "after"),
    [("f.txt", b"old text", b"new text"), ("lib/m.py", b"same", b"same\n"), ("n.md", b"x", b"")],
)
def test_read_refuses_a_file_changed_since_listing(tmp_path: Path, name: str, before: bytes, after: bytes) -> None:
    """
    Arrange: a surveyed file whose bytes on disk changed after the survey.
    Act: read the file.
    Assert: the read fails as changed since listing.
    """
    workspace, location = surveyed(tmp_path, {name: before})
    (location / name).write_bytes(after)

    with pytest.raises(FileChanged):
        read(workspace, location, name)


@pytest.mark.parametrize(("name", "data"), [("bin.dat", b"\xff\xfe\x00"), ("x.txt", b"ok \xc3\x28"), ("y", b"\x80")])
def test_read_refuses_a_file_that_is_not_utf8(tmp_path: Path, name: str, data: bytes) -> None:
    """
    Arrange: a surveyed location with a file whose bytes do not decode as UTF-8.
    Act: read the file.
    Assert: the read fails as not text.
    """
    workspace, location = surveyed(tmp_path, {name: data})

    with pytest.raises(NotText):
        read(workspace, location, name)


@pytest.mark.parametrize(
    ("contents", "asked"),
    [
        ({"a.py": b"a", "lib/b.py": b"b"}, "missing.py"),
        ({"a.py": b"a", "lib/b.py": b"b"}, "lib"),
        ({"a.py": b"a", "lib/b.py": b"b"}, "./a.py"),
        ({"a.py": b"a"}, "A.py"),
        ({"x/y.md": b"y"}, "y.md"),
    ],
)
def test_read_refuses_a_path_not_in_the_listing(tmp_path: Path, contents: dict[str, bytes], asked: str) -> None:
    """
    Arrange: a surveyed location.
    Act: read a path that is not a listed file path as the inventory lists it.
    Assert: the read fails as not listed.
    """
    workspace, location = surveyed(tmp_path, contents)

    with pytest.raises(NotListed):
        read(workspace, location, asked)


@pytest.mark.parametrize(("other", "name"), [("elsewhere", "b.py"), ("repo/lib", "b.py"), ("other", "c.md")])
def test_read_refuses_a_location_not_surveyed(tmp_path: Path, other: str, name: str) -> None:
    """
    Arrange: a surveyed location, and another directory that was not surveyed.
    Act: read a file through the directory that was not surveyed.
    Assert: the read fails as not found.
    """
    workspace, location = surveyed(tmp_path, {name: name.encode()})
    placed(location / "lib", {name: name.encode()})
    (tmp_path / other).mkdir(exist_ok=True)

    with pytest.raises(FileNotFoundError):
        read(workspace, tmp_path / other, name)


@pytest.mark.parametrize(("name", "data"), [("a.py", b"a"), ("notes.md", b"# n")])
def test_read_without_a_store_creates_no_store(tmp_path: Path, name: str, data: bytes) -> None:
    """
    Arrange: a workspace with no store and a directory with one file.
    Act: read the file.
    Assert: the read fails as not found and no store file is made.
    """
    location: Path = placed(tmp_path / "repo", {name: data})

    with pytest.raises(FileNotFoundError):
        read(tmp_path / "ws", location, name)

    assert not store_path(tmp_path / "ws").exists(), "a read made a store"


@pytest.mark.parametrize(("name", "text"), [("one.txt", "one line\n"), ("u.md", "\u00fcn\u00efcode \u2603 text")])
def test_a_single_file_location_is_offered_and_read(tmp_path: Path, name: str, text: str) -> None:
    """
    Arrange: a location that names one regular file, surveyed.
    Act: ask for the text files, then read each one returned.
    Assert: one path is returned, and its text is the file's text.
    """
    target: Path = placed(tmp_path, {name: text.encode()}) / name
    survey(tmp_path / "ws", target)

    found: list[str] = paths(tmp_path / "ws", target)

    assert [read(tmp_path / "ws", target, each).text for each in found] == [text], f"single-file gave {found}"


@names()
@pytest.mark.parametrize(
    ("text", "fragment", "start", "end"),
    [
        ("alpha beta gamma", "text=beta", 6, 10),
        ("alpha beta gamma", "text=alpha,gamma", 0, 16),
        ("x = 1\ny = 1\n", "text=y%20%3D%20,-1", 6, 10),
        ("x = 1\ny = 1\n", "text=%0A-,y", 6, 7),
        ("the cat sat, the cat ran", "text=the%20cat,-%20ran", 13, 20),
        ("a-b a-c", "text=a%2Dc", 4, 7),
        ("Caf\u00e9 \u2603 na\u00efve", "text=%E2%98%83", 5, 6),
        ("Caf\u00e9 \u2603 na\u00efve", "text=na%C3%AFve", 7, 12),
        ("one, two, three", "text=one%2C,three", 0, 15),
        ("start mid end mid end", "text=start,end", 0, 13),
        ("a b a c", "text=a-,%20,-c", 5, 6),
    ],
)
def test_mark_stores_the_one_position_and_its_quote(
    tmp_path: Path, name: str, text: str, fragment: str, start: int, end: int
) -> None:
    """
    Arrange: a surveyed file and a fragment that matches one place in its text.
    Act: mark the fragment at the version that was read.
    Assert: one pending staged mention is stored with that code-point position, the exact quote and the version.
    """
    workspace, location = surveyed(tmp_path, {name: text.encode()})
    got: Text = read(workspace, location, name)
    version: str = got.version

    result: Marked = mark(workspace, location, name, version, got.start, got.end, [fragment])

    mentions: list[Mention] = staged(workspace)
    assert result == Marked(stored=1, already=0), f"mark gave {result}"
    assert [(each.start, each.end, each.quote, each.status, each.version) for each in mentions] == [
        (start, end, text[start:end], Status.PENDING, version)
    ], f"{fragment} staged {mentions}"


@names()
@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("Alpha", "text=alpha"),
        ("a  b", "text=a%20b"),
        ("ab ab", "text=ab"),
        ("x y x", "text=x"),
        ("aaa", "text=aa"),
        ("start no finish", "text=start,end"),
        ("pre start", "text=pre-,start"),
        ("start post", "text=start,-post"),
        ("tab\there", "text=tab%20here"),
    ],
)
def test_mark_refuses_a_fragment_without_exactly_one_match(tmp_path: Path, name: str, text: str, fragment: str) -> None:
    """
    Arrange: a surveyed file and a fragment that matches no place, or more than one, under exact matching.
    Act: mark the fragment.
    Assert: the call fails, naming the fragment as unmatched, and nothing is staged.
    """
    workspace, location = surveyed(tmp_path, {name: text.encode()})
    got: Text = read(workspace, location, name)
    version: str = got.version

    with pytest.raises(Refused) as refused:
        mark(workspace, location, name, version, got.start, got.end, [fragment])

    assert isinstance(refused.value.failures[fragment], Unmatched), f"{fragment} failed as {refused.value}"
    assert staged(workspace) == [], "a failed mark staged rows"


@names()
@pytest.mark.parametrize(
    "fragment",
    [
        "beta",
        "#:~:text=beta",
        "text=",
        "text=be ta",
        "text=be&ta",
        "text=be-ta",
        "text=a,b,c",
        "text=a-,b,c,-d,e",
        "text=a-",
        "text=-a",
        "text=a-,-b",
        "text=a--,b",
        "text=%FF",
        "text=b\u00e9ta",
        'text="beta"',
        "text=beta,",
    ],
)
@pytest.mark.parametrize("text", ["alpha beta be ta b\u00e9ta a b c d e", "beta a,b,c be-ta"])
def test_mark_refuses_a_fragment_that_does_not_parse(tmp_path: Path, name: str, text: str, fragment: str) -> None:
    """
    Arrange: a surveyed file.
    Act: mark a fragment that the spec's text directive parsing rejects.
    Assert: the call fails, naming the fragment as a bad fragment, and nothing is staged.
    """
    workspace, location = surveyed(tmp_path, {name: text.encode()})
    got: Text = read(workspace, location, name)
    version: str = got.version

    with pytest.raises(Refused) as refused:
        mark(workspace, location, name, version, got.start, got.end, [fragment])

    assert isinstance(refused.value.failures[fragment], BadFragment), f"{fragment} failed as {refused.value}"
    assert staged(workspace) == [], "a failed mark staged rows"


@names()
@pytest.mark.parametrize(
    ("text", "good", "bad"),
    [
        ("alpha beta gamma", ["text=alpha"], ["text=zeta", "text=be ta"]),
        ("alpha beta gamma", ["text=alpha", "text=gamma"], ["text=a"]),
        ("x y z", ["text=y"], ["text=X", "text=x-", "text=z,x"]),
    ],
)
def test_mark_names_each_failing_fragment_and_stores_nothing(
    tmp_path: Path, name: str, text: str, good: list[str], bad: list[str]
) -> None:
    """
    Arrange: a surveyed file, fragments that resolve and fragments that fail.
    Act: mark all of them in one call through the MCP server.
    Assert: the call fails, the error names each failing fragment and no good one, and nothing is staged.
    """
    workspace, location = surveyed(tmp_path, {name: text.encode()})
    got: Text = read(workspace, location, name)
    version: str = got.version

    async def call() -> None:
        async with Client(server()) as client:
            await client.call_tool(
                "annotate_mark",
                {
                    "workspace": str(workspace),
                    "location": str(location),
                    "path": name,
                    "version": version,
                    "start": got.start,
                    "end": got.end,
                    "fragments": [*good, *bad],
                },
            )

    with pytest.raises(ToolError) as failure:
        asyncio.run(call())

    assert all(repr(each) in str(failure.value) for each in bad), f"error {failure.value} misses one of {bad}"
    assert not any(repr(each) in str(failure.value) for each in good), f"error {failure.value} names a good fragment"
    assert staged(workspace) == [], "a failed mark staged rows"


@names()
@pytest.mark.parametrize(
    ("before", "after", "fragment"),
    [(b"old text", b"new text", "text=text"), (b"same", b"same\n", "text=same"), (b"a b", b"b a", "text=b")],
)
def test_mark_refuses_a_file_changed_since_listing(
    tmp_path: Path, name: str, before: bytes, after: bytes, fragment: str
) -> None:
    """
    Arrange: a surveyed file that was read, then changed on disk.
    Act: mark with the version that was read.
    Assert: the call fails as changed since listing and nothing is staged.
    """
    workspace, location = surveyed(tmp_path, {name: before})
    got: Text = read(workspace, location, name)
    version: str = got.version
    (location / name).write_bytes(after)

    with pytest.raises(FileChanged):
        mark(workspace, location, name, version, got.start, got.end, [fragment])

    assert staged(workspace) == [], "a mark on a changed file staged rows"


@names()
@pytest.mark.parametrize(
    ("text", "version", "fragment"),
    [("alpha", "0" * 64, "text=alpha"), ("beta gamma", "f" * 64, "text=gamma")],
)
def test_mark_refuses_a_version_not_in_the_store(
    tmp_path: Path, name: str, text: str, version: str, fragment: str
) -> None:
    """
    Arrange: a surveyed, unchanged file, read, and a version that is not its stored content hash.
    Act: mark the range read with that version.
    Assert: the call fails as a stale version and nothing is staged.
    """
    workspace, location = surveyed(tmp_path, {name: text.encode()})
    got: Text = read(workspace, location, name)

    with pytest.raises(StaleVersion):
        mark(workspace, location, name, version, got.start, got.end, [fragment])

    assert staged(workspace) == [], "a stale mark staged rows"


@names()
@pytest.mark.parametrize(
    ("text", "fragments", "repeat"),
    [
        ("alpha beta gamma", ["text=beta", "text=beta"], 1),
        ("alpha beta gamma", ["text=beta", "text=alpha%20-,beta"], 1),
        ("alpha beta gamma", ["text=beta", "text=gamma"], 2),
        ("alpha beta gamma", ["text=alpha,beta", "text=alpha,-%20beta"], 3),
        ("x y", ["text=x", "text=x,-%20"], 2),
    ],
)
def test_mark_stores_each_position_once(
    tmp_path: Path, name: str, text: str, fragments: list[str], repeat: int
) -> None:
    """
    Arrange: a surveyed file and fragments, some of which resolve to the same position.
    Act: mark the fragments, the same call several times.
    Assert: each distinct position is staged once.
    """
    workspace, location = surveyed(tmp_path, {name: text.encode()})
    got: Text = read(workspace, location, name)
    version: str = got.version

    results: list[Marked] = [
        mark(workspace, location, name, version, got.start, got.end, fragments) for _ in range(repeat)
    ]

    positions: list[tuple[int, int]] = [(each.start, each.end) for each in staged(workspace)]
    assert len(positions) == len(set(positions)), f"positions staged twice: {positions}"
    assert results[0].stored == len(positions), f"first call stored {results[0]}, staged {positions}"
    assert all(each.stored == 0 for each in results[1:]), f"repeat calls stored rows: {results}"


@names()
@pytest.mark.parametrize(
    ("text", "fragments"),
    [("alpha beta gamma", ["text=alpha"]), ("alpha beta gamma", ["text=alpha", "text=gamma"]), ("q", ["text=q"])],
)
def test_annotate_does_not_write_the_store(tmp_path: Path, name: str, text: str, fragments: list[str]) -> None:
    """
    Arrange: a surveyed file.
    Act: list text files, read each one and mark fragments in the range read.
    Assert: the store's change log is the same as before.
    """
    workspace, location = surveyed(tmp_path, {name: text.encode()})
    before: list[Change] = changes(workspace)

    for path in paths(workspace, location):
        got: Text = read(workspace, location, path)
        mark(workspace, location, path, got.version, got.start, got.end, fragments)

    assert changes(workspace) == before, "annotate wrote the change log"


@pytest.mark.parametrize(("count", "words"), [(4, 6), (2, 15)])
def test_parallel_marks_lose_no_writes(tmp_path: Path, count: int, words: int) -> None:
    """
    Arrange: a surveyed location with several files, each with distinct words.
    Act: mark each word in its own call, all calls in parallel threads.
    Assert: every word is staged once.
    """
    contents: dict[str, bytes] = {
        f"f{index}.txt": " ".join(f"w{index}x{word}y" for word in range(words)).encode() for index in range(count)
    }
    workspace, location = surveyed(tmp_path, contents)
    reads: dict[str, Text] = {name: read(workspace, location, name) for name in contents}
    calls: list[tuple[str, str]] = [
        (name, f"text=w{index}x{word}y") for index, name in enumerate(contents) for word in range(words)
    ]

    def one(call: tuple[str, str]) -> Marked:
        got: Text = reads[call[0]]
        return mark(workspace, location, call[0], got.version, got.start, got.end, [call[1]])

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(one, calls))

    assert len(staged(workspace)) == len(calls), f"staged {len(staged(workspace))} of {len(calls)}"


@st.composite
def spans(draw: st.DrawFn) -> tuple[str, tuple[str, str, str, str]]:
    text: str = draw(st.text(st.sampled_from("ab -,&%\n\u00e9\u2603"), min_size=1, max_size=30))
    start: int = draw(st.integers(0, len(text) - 1))
    end: int = draw(st.integers(start + 1, len(text)))
    before: int = draw(st.integers(0, start))
    after: int = draw(st.integers(end, len(text)))
    cut: int = draw(st.integers(start + 1, end))
    return text, (text[before:start], text[start:cut], text[cut:end], text[end:after])


def by_rule_m(text: str, prefix: str, start: str, end: str, suffix: str) -> list[tuple[int, int]]:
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


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(case=spans(), name=st.sampled_from(["f.txt", "sub/g.md"]))
def test_generated_fragments_resolve_by_rule_m(
    tmp_path_factory: pytest.TempPathFactory, case: tuple[str, tuple[str, str, str, str]], name: str
) -> None:
    """
    Arrange: generated text over a small alphabet that forces repeats, and a fragment for a span in it, with
    the text just before as prefix, the text just after as suffix, and the span split into start and end terms,
    each of the optional terms present or empty.
    Act: mark the fragment.
    Assert: when the terms have exactly one position by rule M, that position and its quote are staged; otherwise
    the call fails and nothing is staged.
    """
    text, terms = case
    fragment: str = directive(*terms)
    workspace, location = surveyed(tmp_path_factory.mktemp("rule-m"), {name: text.encode()})
    got: Text = read(workspace, location, name)
    version: str = got.version
    expected: list[tuple[int, int]] = by_rule_m(text, *terms)

    try:
        mark(workspace, location, name, version, got.start, got.end, [fragment])
    except Refused:
        assert len(expected) != 1, f"{fragment} in {text!r} failed but has one position {expected}"
        assert staged(workspace) == [], "a failed mark staged rows"
        return

    assert [(each.start, each.end, each.quote) for each in staged(workspace)] == [
        (at, stop, text[at:stop]) for at, stop in expected
    ], f"{fragment} in {text!r} staged {staged(workspace)}, expected {expected}"


@pytest.mark.parametrize(
    ("contents", "changed", "removed", "expected"),
    [
        pytest.param(
            {"a.py": b"a", "b.py": b"b", "c.py": b"c"},
            {"b.py": b"BB"},
            ["c.py"],
            [
                Pending(path="a.py", size=1, status=State.READY),
                Pending(path="b.py", size=2, status=State.CHANGED),
                Pending(path="c.py", size=None, status=State.MISSING),
            ],
            id="one-of-each",
        ),
        pytest.param(
            {"x/y.md": b"y", "w.txt": b"w"},
            {"w.txt": "\u2603".encode()},
            ["x/y.md"],
            [
                Pending(path="w.txt", size=3, status=State.CHANGED),
                Pending(path="x/y.md", size=None, status=State.MISSING),
            ],
            id="changed-and-missing-nested",
        ),
    ],
)
def test_files_reports_ready_changed_and_missing(
    tmp_path: Path,
    contents: dict[str, bytes],
    changed: dict[str, bytes],
    removed: list[str],
    expected: list[Pending],
) -> None:
    """
    Arrange: a surveyed location, then some files changed on disk and some removed.
    Act: ask for the text files.
    Assert: each file not done comes with its size on disk and ready, changed or missing, judged against its
    version in the store; a missing file has no size.
    """
    workspace, location = surveyed(tmp_path, contents)
    placed(location, changed)
    for name in removed:
        (location / name).unlink()

    result: list[Pending] = files(workspace, location)

    assert result == expected, f"files gave {result}"


@pytest.mark.parametrize(
    ("contents", "finished", "expected"),
    [
        ({"a.py": b"a", "b.py": b"b"}, ["a.py"], ["b.py"]),
        ({"a.py": b"a", "b.py": b"b"}, ["a.py", "b.py"], []),
        ({"d/e.md": b"e", "f.txt": b"f", "g.txt": b"g"}, ["f.txt"], ["d/e.md", "g.txt"]),
    ],
)
def test_files_leaves_out_files_done(
    tmp_path: Path, contents: dict[str, bytes], finished: list[str], expected: list[str]
) -> None:
    """
    Arrange: a surveyed location where some files were read whole and marked with no fragments.
    Act: ask for the text files.
    Assert: only the files not done are returned.
    """
    workspace, location = surveyed(tmp_path, contents)
    for name in finished:
        got: Text = read(workspace, location, name)
        mark(workspace, location, name, got.version, got.start, got.end, [])

    result: list[str] = paths(workspace, location)

    assert result == expected, f"files gave {result}, expected {expected}"


@pytest.mark.parametrize(("name", "data"), [("gone.py", b"x"), ("d/gone.md", b"# g")])
def test_read_refuses_a_missing_file_with_its_own_reason(tmp_path: Path, name: str, data: bytes) -> None:
    """
    Arrange: a surveyed file that was then removed from disk.
    Act: read the file.
    Assert: the read fails as missing, not as not text.
    """
    workspace, location = surveyed(tmp_path, {name: data})
    (location / name).unlink()

    with pytest.raises(FileMissing):
        read(workspace, location, name)


@pytest.mark.parametrize(("target", "link"), [("real.txt", "alias.txt"), ("docs/a.md", "b.md")])
def test_a_broken_symbolic_link_is_not_missing(tmp_path: Path, target: str, link: str) -> None:
    """
    Arrange: a surveyed symbolic link whose target was then removed.
    Act: ask for the text files, and read the link.
    Assert: the link is not offered, and reading it fails as not text.
    """
    location: Path = placed(tmp_path / "repo", {target: target.encode()})
    (location / link).symlink_to(location / target)
    survey(tmp_path / "ws", location)
    (location / target).unlink()

    offered: list[str] = paths(tmp_path / "ws", location)

    assert link not in offered, f"broken link offered: {offered}"
    with pytest.raises(NotText):
        read(tmp_path / "ws", location, link)


@pytest.mark.parametrize(
    "contents",
    [{"a.py": b"a", "b.md": "\u2603".encode()}, {"big.txt": b"x" * 70000, "d/u.txt": "\u00e9t\u00e9".encode()}],
)
def test_files_gives_each_size_in_bytes(tmp_path: Path, contents: dict[str, bytes]) -> None:
    """
    Arrange: a surveyed location of unchanged text files of different sizes and encodings.
    Act: ask for the text files.
    Assert: each comes with the byte length of the file, not its length in code points.
    """
    workspace, location = surveyed(tmp_path, contents)

    result: dict[str, int | None] = {each.path: each.size for each in files(workspace, location)}

    assert result == {name: len(data) for name, data in contents.items()}, f"sizes {result}"


@pytest.mark.parametrize(
    ("name", "data", "after"),
    [
        ("img.png", b"\x89PNG\xff", b"now text"),
        ("blob.bin", b"\xff\xfe", b"\x00\xff"),
        ("x.dat", b"\x80", None),
    ],
)
def test_a_file_not_text_at_listing_is_never_offered(
    tmp_path: Path, name: str, data: bytes, after: bytes | None
) -> None:
    """
    Arrange: a surveyed file that did not decode as UTF-8 when listed, then changed or removed on disk.
    Act: ask for the text files.
    Assert: the file is not offered with any status.
    """
    workspace, location = surveyed(tmp_path, {name: data})
    match after:
        case None:
            (location / name).unlink()
        case bytes():
            (location / name).write_bytes(after)

    result: list[str] = paths(workspace, location)

    assert result == [], f"a file that was not text at listing was offered: {result}"


@pytest.mark.parametrize(("name", "data"), [("a.py", b"x = 1"), ("d/b.md", b"# B")])
@pytest.mark.parametrize("replacement", ["directory", "symbolic link"])
def test_files_reports_not_regular_when_the_path_is_no_longer_a_file(
    tmp_path: Path, name: str, data: bytes, replacement: str
) -> None:
    """
    Arrange: a surveyed text file whose path then holds a directory or a symbolic link instead.
    Act: ask for the text files, and read the path.
    Assert: the file stays on the list with status not regular and no size, and reading it fails as not text.
    """
    workspace, location = surveyed(tmp_path, {name: data})
    (location / name).unlink()
    match replacement:
        case "directory":
            (location / name).mkdir()
        case _:
            (location / name).symlink_to(tmp_path)

    result: list[Pending] = files(workspace, location)

    assert result == [Pending(path=name, size=None, status=State.NOT_REGULAR)], f"files gave {result}"
    with pytest.raises(NotText):
        read(workspace, location, name)


@pytest.mark.parametrize(
    ("contents", "link", "expected"),
    [
        ({"a.py": b"x = 1", "img.png": b"\x89PNG\xff"}, "", [("a.py", 5)]),
        ({"d/b.md": "\u2603".encode(), "c.txt": b"cc"}, "e.txt", [("c.txt", 2), ("d/b.md", 3)]),
    ],
)
def test_a_store_listed_before_text_records_is_judged_from_unchanged_disk(
    tmp_path: Path, contents: dict[str, bytes], link: str, expected: list[tuple[str, int]]
) -> None:
    """
    Arrange: a location surveyed before text files were recorded, with text files, binary files and possibly a
    symbolic link, all unchanged on disk.
    Act: ask for the text files.
    Assert: each text file is offered as ready with its size, and binary files and symbolic links are not offered.
    """
    location: Path = placed(tmp_path / "repo", contents)
    if link:
        (location / link).symlink_to(location / next(iter(contents)))
    survey(tmp_path / "ws", location)
    listed_before_text_records(tmp_path / "ws")

    result: list[Pending] = files(tmp_path / "ws", location)

    assert result == [Pending(path=name, size=size, status=State.READY) for name, size in expected], f"gave {result}"


@pytest.mark.parametrize(
    ("name", "before", "after"),
    [("a.py", b"x = 1", b"x = 2!"), ("b.bin", b"\xff\xfe", b"text now"), ("d/c.md", b"# c", b"\xff")],
)
def test_a_changed_file_never_judged_is_reported_not_judged(
    tmp_path: Path, name: str, before: bytes, after: bytes
) -> None:
    """
    Arrange: a location surveyed before text files were recorded, then one file changed on disk.
    Act: ask for the text files, and read the file.
    Assert: the file is offered as not judged with its size on disk, and reading it fails as not judged.
    """
    workspace, location = surveyed(tmp_path, {name: before})
    listed_before_text_records(workspace)
    (location / name).write_bytes(after)

    result: list[Pending] = files(workspace, location)

    assert result == [Pending(path=name, size=len(after), status=State.NOT_JUDGED)], f"files gave {result}"
    with pytest.raises(NotJudged):
        read(workspace, location, name)


@pytest.mark.parametrize(("name", "data"), [("a.py", b"x"), ("d/b.bin", b"\xff")])
def test_a_missing_file_never_judged_is_reported_not_judged(tmp_path: Path, name: str, data: bytes) -> None:
    """
    Arrange: a location surveyed before text files were recorded, then one file removed from disk.
    Act: ask for the text files.
    Assert: the file is offered as not judged with no size.
    """
    workspace, location = surveyed(tmp_path, {name: data})
    listed_before_text_records(workspace)
    (location / name).unlink()

    result: list[Pending] = files(workspace, location)

    assert result == [Pending(path=name, size=None, status=State.NOT_JUDGED)], f"files gave {result}"


@pytest.mark.parametrize(("name", "text"), [("a.py", "x = 1"), ("d/b.md", "\u00e9t\u00e9")])
def test_a_judgement_from_disk_holds_after_the_file_changes(tmp_path: Path, name: str, text: str) -> None:
    """
    Arrange: a location surveyed before text files were recorded, judged from unchanged disk by a files call,
    then the file changed on disk.
    Act: ask for the text files again.
    Assert: the file is offered as changed, judged by the recorded result, not as not judged.
    """
    workspace, location = surveyed(tmp_path, {name: text.encode()})
    listed_before_text_records(workspace)
    files(workspace, location)
    (location / name).write_bytes(text.encode() * 2)

    result: list[Pending] = files(workspace, location)

    assert result == [Pending(path=name, size=len(text.encode()) * 2, status=State.CHANGED)], f"files gave {result}"


def read_all(workspace: Path, location: Path, name: str) -> list[Text]:
    ranges: list[Text] = []
    while True:
        try:
            got: Text = read(workspace, location, name)
        except NothingLeft:
            return ranges
        mark(workspace, location, name, got.version, got.start, got.end, [])
        ranges.append(got)


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [
        ("ab\ncd\nef\n", 7, [(0, 6), (6, 9)]),
        ("ab\ncd\nef\n", 2, [(0, 2), (2, 3), (3, 5), (5, 6), (6, 8), (8, 9)]),
        ("abcdef", 4, [(0, 4), (4, 6)]),
        ("\u2603\u2603\n\u00e9\u00e9\n", 4, [(0, 3), (3, 6)]),
        ("one\n", 100, [(0, 4)]),
    ],
)
def test_reads_hand_out_the_text_in_limited_ranges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, limit: int, expected: list[tuple[int, int]]
) -> None:
    """
    Arrange: a surveyed text file and a read limit in code points.
    Act: read a range and mark it with no fragments, until nothing is left.
    Assert: the ranges are the expected ones, in order, each within the limit and ending at a line end where the
    limit allows, and their texts join to the whole text.
    """
    monkeypatch.setenv("DATA_ATLAS_READ_LIMIT", str(limit))
    workspace, location = surveyed(tmp_path, {"f.txt": text.encode()})

    ranges: list[Text] = read_all(workspace, location, "f.txt")

    assert [(each.start, each.end) for each in ranges] == expected, f"ranges {ranges}"
    assert "".join(each.text for each in ranges) == text, f"ranges do not join to the text: {ranges}"


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    text=st.text(st.sampled_from("ab \n\u00e9\u2603"), min_size=1, max_size=40),
    limit=st.integers(1, 9),
)
def test_generated_texts_are_covered_by_ranges(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, text: str, limit: int
) -> None:
    """
    Arrange: generated text with line ends and multi-byte code points, and a generated read limit.
    Act: read a range and mark it with no fragments, until nothing is left.
    Assert: the ranges are consecutive from offset 0, each within the limit, each one that stops short of the next
    has no line end it could have ended on later, they join to the whole text, and the file is then done.
    """
    monkeypatch.setenv("DATA_ATLAS_READ_LIMIT", str(limit))
    workspace, location = surveyed(tmp_path_factory.mktemp("ranges"), {"f.txt": text.encode()})

    ranges: list[Text] = read_all(workspace, location, "f.txt")

    assert [each.start for each in ranges] == [0, *[each.end for each in ranges[:-1]]], f"gaps in {ranges}"
    assert all(0 < each.end - each.start <= limit for each in ranges), f"a range breaks the limit: {ranges}"
    assert all(each.text.endswith("\n") or "\n" not in each.text or each.end == len(text) for each in ranges), (
        f"a range does not end at a line end it held: {ranges}"
    )
    assert "".join(each.text for each in ranges) == text, f"ranges do not join: {ranges}"
    assert paths(workspace, location) == [], "a covered file is still offered"


@pytest.mark.parametrize(("text", "limit"), [("ab\ncd\nef\n", 3), ("x\ny\n", 2)])
def test_a_held_range_is_not_handed_out_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, limit: int
) -> None:
    """
    Arrange: a surveyed text file, a read limit, and a long lease.
    Act: read ranges without marking them, until the read fails.
    Assert: the ranges do not overlap and cover the text, and the next read fails as nothing left.
    """
    monkeypatch.setenv("DATA_ATLAS_READ_LIMIT", str(limit))
    workspace, location = surveyed(tmp_path, {"f.txt": text.encode()})
    ranges: list[Text] = []
    while sum(each.end - each.start for each in ranges) < len(text):
        ranges.append(read(workspace, location, "f.txt"))

    with pytest.raises(NothingLeft):
        read(workspace, location, "f.txt")

    assert "".join(each.text for each in ranges) == text, f"held ranges overlap or leave gaps: {ranges}"


@pytest.mark.parametrize(("text", "lease"), [("ab\ncd\n", 0.05), ("one line", 0.1)])
def test_a_range_whose_lease_ended_is_handed_out_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, lease: float
) -> None:
    """
    Arrange: a surveyed text file and a short lease, with one range read and not marked.
    Act: wait past the lease and read again.
    Assert: the same range is handed out again.
    """
    monkeypatch.setenv("DATA_ATLAS_LEASE_SECONDS", str(lease))
    workspace, location = surveyed(tmp_path, {"f.txt": text.encode()})
    first: Text = read(workspace, location, "f.txt")
    time.sleep(lease * 2)

    again: Text = read(workspace, location, "f.txt")

    assert again == first, f"after the lease, read gave {again}, not {first}"


@pytest.mark.parametrize(("text", "start", "end"), [("alpha beta", 0, 5), ("alpha beta", 1, 10), ("xy", 0, 1)])
def test_mark_refuses_a_range_no_read_returned(tmp_path: Path, text: str, start: int, end: int) -> None:
    """
    Arrange: a surveyed text file, read once.
    Act: mark a range that the read did not return.
    Assert: the call fails as an unknown range and nothing is staged.
    """
    workspace, location = surveyed(tmp_path, {"f.txt": text.encode()})
    got: Text = read(workspace, location, "f.txt")

    with pytest.raises(UnknownRange):
        mark(workspace, location, "f.txt", got.version, start, end, ["text=a"])

    assert staged(workspace) == [], "a mark of an unknown range staged rows"


@pytest.mark.parametrize(
    ("text", "limit", "fragment", "expected"),
    [
        ("a b\na c\n", 4, "text=a", (4, 5)),
        ("cat\ncat dog\n", 4, "text=cat", (4, 7)),
        ("x\n\u2603y\n", 2, "text=y", (3, 4)),
    ],
)
def test_fragments_resolve_within_the_range_and_store_whole_text_offsets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, limit: int, fragment: str, expected: tuple[int, int]
) -> None:
    """
    Arrange: a surveyed text file whose first range was read and marked, and whose second range was read; the
    fragment matches once in the second range and also in the first.
    Act: mark the fragment in the second range.
    Assert: the staged position is the offset into the whole text, with the quote cut from the whole text.
    """
    monkeypatch.setenv("DATA_ATLAS_READ_LIMIT", str(limit))
    workspace, location = surveyed(tmp_path, {"f.txt": text.encode()})
    first: Text = read(workspace, location, "f.txt")
    mark(workspace, location, "f.txt", first.version, first.start, first.end, [])
    second: Text = read(workspace, location, "f.txt")

    mark(workspace, location, "f.txt", second.version, second.start, second.end, [fragment])

    assert [(each.start, each.end, each.quote) for each in staged(workspace)] == [
        (*expected, text[expected[0] : expected[1]])
    ], f"staged {staged(workspace)}"


@pytest.mark.parametrize(("before", "after"), [(b"alpha beta", b"alpha bets"), (b"x = 1\n", b"y = 1\n")])
def test_a_same_size_change_with_the_old_mtime_is_still_caught(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: bytes, after: bytes
) -> None:
    """
    Arrange: a surveyed file whose full check was recorded by a read, then rewritten with bytes of the same size and
    its old modification time put back.
    Act: read the file.
    Assert: the read fails as changed since listing.
    """
    monkeypatch.setattr(annotate, "racy_seconds", lambda: 0)
    workspace, location = surveyed(tmp_path, {"f.txt": before})
    read(workspace, location, "f.txt")
    old: os.stat_result = (location / "f.txt").stat()
    (location / "f.txt").write_bytes(after)
    os.utime(location / "f.txt", ns=(old.st_atime_ns, old.st_mtime_ns))

    with pytest.raises(FileChanged):
        read(workspace, location, "f.txt")


@pytest.mark.parametrize(
    ("text", "limit"), [("ab\ncd\nef\n", 3), ("\u2603\u00e9x\n" * 5, 4), ("no line end at all", 5)]
)
def test_ranges_read_from_a_trusted_check_join_to_the_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, limit: int
) -> None:
    """
    Arrange: a surveyed text file whose full check is trusted from the second read on, and a read limit.
    Act: read a range and mark it with no fragments, until nothing is left.
    Assert: the ranges join to the whole text.
    """
    monkeypatch.setattr(annotate, "racy_seconds", lambda: 0)
    monkeypatch.setenv("DATA_ATLAS_READ_LIMIT", str(limit))
    workspace, location = surveyed(tmp_path, {"f.txt": text.encode()})

    ranges: list[Text] = read_all(workspace, location, "f.txt")

    assert "".join(each.text for each in ranges) == text, f"ranges do not join: {ranges}"
