import asyncio
import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from data_atlas.annotate import (
    BadFragment,
    Marked,
    Mention,
    NotListed,
    NotText,
    Refused,
    StaleVersion,
    Status,
    Text,
    Unmatched,
    mark,
    read,
    staged,
)
from data_atlas.inventory import Reason, Tag, survey, tag
from data_atlas.mcp import server
from data_atlas.store import Change, Start, StringValue, opened, store_path


def encoded(term: str) -> str:
    return quote(term, safe="").replace("-", "%2D")


def surveyed(tmp_path: Path, files: dict[str, bytes]) -> tuple[Path, Path]:
    workspace: Path = tmp_path / "ws"
    location: Path = tmp_path / "repo"
    for name, data in files.items():
        (location / name).parent.mkdir(parents=True, exist_ok=True)
        (location / name).write_bytes(data)
    survey(workspace, location)
    return workspace, location


def version_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def changes(workspace: Path) -> list[Change]:
    store = opened(workspace)
    try:
        return store.log()
    finally:
        store.close()


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("a.py", "x = 1\n"),
        ("docs/b.md", "# Title\n\nCafé — naïve ☃\n"),
        ("deep/er/c.txt", ""),
        ("d.cfg", "\ufeffkey = value\r\n"),
    ],
)
def test_read_returns_exact_text_and_version(tmp_path: Path, name: str, text: str) -> None:
    """
    Arrange: a surveyed location that holds one UTF-8 file.
    Act: read the file by its path relative to the location.
    Assert: the text is the decoded file content as written, and the version is the SHA-256 of its bytes.
    """
    data: bytes = text.encode("utf-8")
    workspace, location = surveyed(tmp_path, {name: data})

    result: Text = read(workspace, location, name)

    assert result == Text(text=text, version=version_of(data)), f"read of {name} gave {result}"


@pytest.mark.parametrize("name", ["a.py", "lib/b.js"])
def test_read_version_is_the_inventory_content_hash(tmp_path: Path, name: str) -> None:
    """
    Arrange: a surveyed location with one file that has not changed since the survey.
    Act: read the file.
    Assert: the version equals the content hash the inventory stored for the file.
    """
    workspace, location = surveyed(tmp_path, {name: name.encode()})
    store = opened(workspace)
    try:
        hashes: list[str] = [
            each.value.value
            for each in store.statements(store.with_value(Start.PATH, StringValue(value=name))[0])
            if each.property == Start.CONTENT_HASH and isinstance(each.value, StringValue)
        ]
    finally:
        store.close()

    result: Text = read(workspace, location, name)

    assert [result.version] == hashes, f"version {result.version} is not the stored hash {hashes}"


@pytest.mark.parametrize("reason", list(Reason))
def test_read_offers_a_file_whatever_its_tag(tmp_path: Path, reason: Reason) -> None:
    """
    Arrange: a surveyed location whose one file is tagged with an inventory reason.
    Act: read the file.
    Assert: the file is offered: its text comes back.
    """
    workspace, location = surveyed(tmp_path, {"f.txt": b"hello"})
    tag(workspace, location, [Tag(entry="f.txt", reason=reason)])

    result: Text = read(workspace, location, "f.txt")

    assert result.text == "hello", f"a file tagged {reason} was not offered"


@pytest.mark.parametrize("data", [b"\xff\xfe\x00", b"ok \xc3\x28", b"\x80"])
def test_read_refuses_a_file_that_is_not_utf8(tmp_path: Path, data: bytes) -> None:
    """
    Arrange: a surveyed location with a file whose bytes do not decode as UTF-8.
    Act: read the file.
    Assert: the read fails as not text.
    """
    workspace, location = surveyed(tmp_path, {"bin.dat": data})

    with pytest.raises(NotText):
        read(workspace, location, "bin.dat")


@pytest.mark.parametrize("asked", ["missing.py", "lib", "lib/", "./a.py", "A.py"])
def test_read_refuses_a_path_not_in_the_listing(tmp_path: Path, asked: str) -> None:
    """
    Arrange: a surveyed location with one file in a subdirectory and one at the top.
    Act: read a path that is not a listed file path as the inventory lists it.
    Assert: the read fails as not listed.
    """
    workspace, location = surveyed(tmp_path, {"a.py": b"a", "lib/b.py": b"b"})

    with pytest.raises(NotListed):
        read(workspace, location, asked)


@pytest.mark.parametrize("other", ["elsewhere", "repo/lib"])
def test_read_refuses_a_location_not_surveyed(tmp_path: Path, other: str) -> None:
    """
    Arrange: a surveyed location, and another directory that was not surveyed.
    Act: read a file through the directory that was not surveyed.
    Assert: the read fails as not found.
    """
    workspace, _ = surveyed(tmp_path, {"lib/b.py": b"b"})
    (tmp_path / other).mkdir(exist_ok=True)

    with pytest.raises(FileNotFoundError):
        read(workspace, tmp_path / other, "b.py")


@pytest.mark.parametrize("name", ["a.py", "notes.md"])
def test_read_without_a_store_creates_no_store(tmp_path: Path, name: str) -> None:
    """
    Arrange: a workspace with no store and a directory with one file.
    Act: read the file.
    Assert: the read fails as not found and no store file is made.
    """
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / name).write_text(name)

    with pytest.raises(FileNotFoundError):
        read(tmp_path / "ws", tmp_path / "repo", name)

    assert not store_path(tmp_path / "ws").exists(), "a read made a store"


@pytest.mark.parametrize("text", ["one line\n", "ünïcode ☃ text"])
def test_read_of_a_single_file_location_uses_dot(tmp_path: Path, text: str) -> None:
    """
    Arrange: a location that names one regular file, surveyed.
    Act: read path "." of that location.
    Assert: the text is the file's text.
    """
    target: Path = tmp_path / "one.txt"
    target.write_text(text, encoding="utf-8")
    survey(tmp_path / "ws", target)

    result: Text = read(tmp_path / "ws", target, ".")

    assert result.text == text, f"single-file read gave {result.text!r}"


@pytest.mark.parametrize(
    ("text", "fragment", "start", "end"),
    [
        ("alpha beta gamma", "text=beta", 6, 10),
        ("alpha beta gamma", "text=alpha,gamma", 0, 16),
        ("x = 1\ny = 1\n", "text=y%20%3D%20,-1", 6, 10),
        ("x = 1\ny = 1\n", "text=%0A-,y", 6, 7),
        ("the cat sat, the cat ran", "text=the%20cat,-%20ran", 13, 20),
        ("a-b a-c", "text=a%2Dc", 4, 7),
        ("Café ☃ naïve", "text=%E2%98%83", 5, 6),
        ("Café ☃ naïve", "text=na%C3%AFve", 7, 12),
        ("one, two, three", "text=one%2C,three", 0, 15),
        ("start mid end mid end", "text=start,end", 0, 13),
        ("a b a c", "text=a-,%20,-c", 5, 6),
    ],
)
def test_mark_stores_the_one_position_and_its_quote(
    tmp_path: Path, text: str, fragment: str, start: int, end: int
) -> None:
    """
    Arrange: a surveyed file and a fragment that matches one place in its text.
    Act: mark the fragment at the version that was read.
    Assert: one pending staged mention is stored with that code-point position and the exact quote.
    """
    workspace, location = surveyed(tmp_path, {"f.txt": text.encode()})
    version: str = read(workspace, location, "f.txt").version

    result: Marked = mark(workspace, location, "f.txt", version, [fragment])

    mentions: list[Mention] = staged(workspace)
    assert result == Marked(stored=1, already=0), f"mark gave {result}"
    assert [(each.start, each.end, each.quote, each.status, each.version) for each in mentions] == [
        (start, end, text[start:end], Status.PENDING, version)
    ], f"{fragment} staged {mentions}"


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
def test_mark_refuses_a_fragment_without_exactly_one_match(tmp_path: Path, text: str, fragment: str) -> None:
    """
    Arrange: a surveyed file and a fragment that matches no place, or more than one, under exact matching.
    Act: mark the fragment.
    Assert: the call fails as unmatched and nothing is staged.
    """
    workspace, location = surveyed(tmp_path, {"f.txt": text.encode()})
    version: str = read(workspace, location, "f.txt").version

    with pytest.raises(Refused) as refused:
        mark(workspace, location, "f.txt", version, [fragment])

    assert isinstance(refused.value.failures[fragment], Unmatched), f"{fragment} failed as {refused.value}"
    assert staged(workspace) == [], "a failed mark staged rows"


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
def test_mark_refuses_a_fragment_that_does_not_parse(tmp_path: Path, fragment: str) -> None:
    """
    Arrange: a surveyed file with text that holds each term once.
    Act: mark a fragment that the spec's text directive parsing rejects.
    Assert: the call fails as a bad fragment and nothing is staged.
    """
    workspace, location = surveyed(tmp_path, {"f.txt": "alpha beta be ta béta a b c d e".encode()})
    version: str = read(workspace, location, "f.txt").version

    with pytest.raises(Refused) as refused:
        mark(workspace, location, "f.txt", version, [fragment])

    assert isinstance(refused.value.failures[fragment], BadFragment), f"{fragment} failed as {refused.value}"

    assert staged(workspace) == [], "a failed mark staged rows"


@pytest.mark.parametrize(
    ("good", "bad"),
    [
        (["text=alpha"], ["text=zeta", "text=be ta"]),
        (["text=alpha", "text=gamma"], ["text=a"]),
    ],
)
def test_mark_names_each_failing_fragment_and_stores_nothing(tmp_path: Path, good: list[str], bad: list[str]) -> None:
    """
    Arrange: a surveyed file, fragments that resolve and fragments that fail.
    Act: mark all of them in one call through the MCP server.
    Assert: the call fails, the error names each failing fragment, and nothing is staged.
    """
    workspace, location = surveyed(tmp_path, {"f.txt": b"alpha beta gamma"})
    version: str = read(workspace, location, "f.txt").version

    async def call() -> None:
        async with Client(server()) as client:
            await client.call_tool(
                "annotate_mark",
                {
                    "workspace": str(workspace),
                    "location": str(location),
                    "path": "f.txt",
                    "version": version,
                    "fragments": [*good, *bad],
                },
            )

    with pytest.raises(ToolError) as failure:
        asyncio.run(call())

    assert all(repr(each) in str(failure.value) for each in bad), f"error {failure.value} misses one of {bad}"
    assert not any(repr(each) in str(failure.value) for each in good), f"error {failure.value} names a good fragment"
    assert staged(workspace) == [], "a failed mark staged rows"


@pytest.mark.parametrize(("before", "after"), [(b"old text", b"new text"), (b"same", b"same\n")])
def test_mark_refuses_a_version_that_is_not_current(tmp_path: Path, before: bytes, after: bytes) -> None:
    """
    Arrange: a surveyed file that was read, then changed on disk.
    Act: mark with the version that was read before the change.
    Assert: the call fails as a stale version and nothing is staged.
    """
    workspace, location = surveyed(tmp_path, {"f.txt": before})
    version: str = read(workspace, location, "f.txt").version
    (location / "f.txt").write_bytes(after)

    with pytest.raises(StaleVersion):
        mark(workspace, location, "f.txt", version, ["text=text"])

    assert staged(workspace) == [], "a stale mark staged rows"


@pytest.mark.parametrize(
    ("fragments", "repeat"),
    [
        (["text=beta", "text=beta"], 1),
        (["text=beta", "text=alpha%20-,beta"], 1),
        (["text=beta", "text=gamma"], 2),
        (["text=alpha,beta", "text=alpha,-%20beta"], 3),
    ],
)
def test_mark_stores_each_position_once(tmp_path: Path, fragments: list[str], repeat: int) -> None:
    """
    Arrange: a surveyed file and fragments, some of which resolve to the same position.
    Act: mark the fragments, the same call several times.
    Assert: each distinct position is staged once.
    """
    workspace, location = surveyed(tmp_path, {"f.txt": b"alpha beta gamma"})
    version: str = read(workspace, location, "f.txt").version

    results: list[Marked] = [mark(workspace, location, "f.txt", version, fragments) for _ in range(repeat)]

    positions: list[tuple[int, int]] = [(each.start, each.end) for each in staged(workspace)]
    assert len(positions) == len(set(positions)), f"positions staged twice: {positions}"
    assert results[0].stored == len(positions), f"first call stored {results[0]}, staged {positions}"
    assert all(each.stored == 0 for each in results[1:]), f"repeat calls stored rows: {results}"


@pytest.mark.parametrize("fragments", [["text=alpha"], ["text=alpha", "text=gamma"]])
def test_mark_does_not_write_the_store(tmp_path: Path, fragments: list[str]) -> None:
    """
    Arrange: a surveyed file.
    Act: read the file and mark fragments in it.
    Assert: the store's change log is the same as before.
    """
    workspace, location = surveyed(tmp_path, {"f.txt": b"alpha beta gamma"})
    before: list[Change] = changes(workspace)

    mark(workspace, location, "f.txt", read(workspace, location, "f.txt").version, fragments)

    assert changes(workspace) == before, "annotate wrote the change log"


@pytest.mark.parametrize(("files", "words"), [(4, 6), (2, 15)])
def test_parallel_marks_lose_no_writes(tmp_path: Path, files: int, words: int) -> None:
    """
    Arrange: a surveyed location with several files, each with distinct words.
    Act: mark each word in its own call, all calls in parallel threads.
    Assert: every word is staged once.
    """
    contents: dict[str, bytes] = {
        f"f{index}.txt": " ".join(f"w{index}x{word}y" for word in range(words)).encode() for index in range(files)
    }
    workspace, location = surveyed(tmp_path, contents)
    versions: dict[str, str] = {name: read(workspace, location, name).version for name in contents}
    calls: list[tuple[str, str]] = [
        (name, f"text=w{index}x{word}y") for index, name in enumerate(contents) for word in range(words)
    ]

    def one(call: tuple[str, str]) -> Marked:
        return mark(workspace, location, call[0], versions[call[0]], [call[1]])

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(one, calls))

    assert len(staged(workspace)) == len(calls), f"staged {len(staged(workspace))} of {len(calls)}"


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    st.text(st.characters(exclude_categories=["Cs"]), min_size=1, max_size=40).flatmap(
        lambda text: st.tuples(
            st.just(text),
            st.integers(0, len(text) - 1).flatmap(
                lambda start: st.tuples(st.just(start), st.integers(start + 1, len(text)))
            ),
        )
    )
)
def test_an_encoded_unique_quote_resolves_to_its_position(
    tmp_path_factory: pytest.TempPathFactory, case: tuple[str, tuple[int, int]]
) -> None:
    """
    Arrange: generated text and a span in it, encoded as a fragment by percent-encoding the span.
    Act: mark the fragment.
    Assert: when the span occurs once, the staged quote is the span at its position; otherwise the call fails.
    """
    text, (start, end) = case
    tmp_path: Path = tmp_path_factory.mktemp("prop")
    workspace, location = surveyed(tmp_path, {"f.txt": text.encode()})
    span: str = text[start:end]
    places: int = sum(text.startswith(span, at) for at in range(len(text)))

    version: str = read(workspace, location, "f.txt").version
    if places != 1:
        with pytest.raises(Refused):
            mark(workspace, location, "f.txt", version, [f"text={encoded(span)}"])
        return
    mark(workspace, location, "f.txt", version, [f"text={encoded(span)}"])

    assert [(each.start, each.end, each.quote) for each in staged(workspace)] == [(start, end, span)], (
        f"{span!r} in {text!r} staged {staged(workspace)}"
    )
