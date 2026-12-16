import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pydantic import JsonValue, ValidationError

from data_atlas.inventory import (
    Entry,
    Formats,
    Inventory,
    ModelReason,
    Seen,
    ServerReason,
    SurveySettings,
    Tool,
    survey,
)


@dataclass
class Fake:
    answer: Callable[[list[Seen]], JsonValue]
    model: str = "fake-small"
    calls: list[list[Seen]] = field(default_factory=list)
    tools: list[Tool] = field(default_factory=list)

    def __call__(self, batch: list[Seen], tool: Tool) -> JsonValue:
        self.calls.append(batch)
        self.tools.append(tool)
        return self.answer(batch)


def tag(reason: str) -> Callable[[list[Seen]], JsonValue]:
    return lambda batch: {"tags": [{"entry": each.path, "reason": reason} for each in batch]}


def by_path(inventory: Inventory) -> dict[str, Entry]:
    return {entry.path: entry for entry in inventory.entries}


def tree(root: Path, files: dict[str, bytes]) -> Path:
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return root


def test_entries_sorted_with_facts(tmp_path: Path) -> None:
    tree(tmp_path, {"b.py": b"print(1)\n", "a/z.md": b"# z\n", "a/c.bin": b"x\0y"})
    inventory = survey(tmp_path, Fake(tag("source")))
    assert [entry.path for entry in inventory.entries] == ["a/c.bin", "a/z.md", "b.py"]
    entry = by_path(inventory)["b.py"]
    assert entry.kind == "file"
    assert entry.size == 9
    assert entry.sha256 == hashlib.sha256(b"print(1)\n").hexdigest()
    assert not entry.binary
    assert by_path(inventory)["a/c.bin"].binary
    assert (entry.by, entry.keep, entry.same_as) == ("model", True, None)


def test_binary_only_first_8k(tmp_path: Path) -> None:
    tree(tmp_path, {"late.txt": b"a" * 8192 + b"\0", "early.txt": b"a" * 8191 + b"\0"})
    entries = by_path(survey(tmp_path, Fake(tag("data"))))
    assert not entries["late.txt"].binary
    assert entries["early.txt"].binary


def test_model_sees_only_path_kind_size_binary(tmp_path: Path) -> None:
    tree(tmp_path, {"x.py": b"secret words"})
    fake = Fake(tag("source"))
    survey(tmp_path, fake)
    assert fake.calls == [[Seen(path="x.py", kind="file", size=12, binary=False)]]


def test_gitignore_any_level_without_repo(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            ".gitignore": b"*.log\nbuild/\n",
            "keep.py": b"k",
            "run.log": b"l",
            "build/out.o": b"o",
            "sub/.gitignore": b"local.txt\n!run2.log\n",
            "sub/local.txt": b"t",
            "sub/run2.log": b"r",
            "other/local.txt": b"u",
        },
    )
    fake = Fake(tag("source"))
    entries = by_path(survey(tmp_path, fake))
    assert entries["run.log"].reason == "gitignore"
    assert entries["build"].kind == "dir"
    assert entries["build"].reason == "gitignore"
    assert "build/out.o" not in entries
    assert entries["sub/local.txt"].reason == "gitignore"
    assert entries["sub/run2.log"].reason == "source"
    assert entries["other/local.txt"].reason == "source"
    assert {entry.by for entry in entries.values() if entry.reason == "gitignore"} == {"server"}
    assert all(entry.path not in {"run.log", "build", "sub/local.txt"} for batch in fake.calls for entry in batch)


def test_git_folder_one_entry_and_exclude(tmp_path: Path) -> None:
    tree(tmp_path, {".git/HEAD": b"ref", ".git/info/exclude": b"secret.env\n", "secret.env": b"s", "a.py": b"a"})
    entries = by_path(survey(tmp_path, Fake(tag("source"))))
    assert (entries[".git"].kind, entries[".git"].reason, entries[".git"].by) == ("dir", "vcs", "server")
    assert not any(path.startswith(".git/") for path in entries)
    assert entries["secret.env"].reason == "gitignore"


def test_exclude_ignored_without_git(tmp_path: Path) -> None:
    tree(tmp_path, {"info/exclude": b"a.py\n", "a.py": b"a"})
    assert by_path(survey(tmp_path, Fake(tag("source"))))["a.py"].reason == "source"


def test_links_never_followed(tmp_path: Path) -> None:
    tree(tmp_path, {"real/a.py": b"a"})
    (tmp_path / "to_real").symlink_to(tmp_path / "real")
    (tmp_path / "broken").symlink_to(tmp_path / "missing")
    entries = by_path(survey(tmp_path, Fake(tag("source"))))
    assert entries["to_real"].kind == "link"
    assert entries["to_real"].reason == "source"
    assert not any(path.startswith("to_real/") for path in entries)
    assert (entries["broken"].kind, entries["broken"].reason, entries["broken"].by) == ("link", "unreadable", "server")


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_no_permission_unreadable(tmp_path: Path) -> None:
    tree(tmp_path, {"closed.py": b"c", "shut/a.py": b"a"})
    (tmp_path / "closed.py").chmod(0)
    (tmp_path / "shut").chmod(0)
    try:
        entries = by_path(survey(tmp_path, Fake(tag("source"))))
    finally:
        (tmp_path / "closed.py").chmod(0o644)
        (tmp_path / "shut").chmod(0o755)
    assert entries["closed.py"].reason == "unreadable"
    assert (entries["shut"].kind, entries["shut"].reason) == ("dir", "unreadable")


def test_undecodable_name_unreadable(tmp_path: Path) -> None:
    try:
        Path(os.fsdecode(os.fsencode(tmp_path) + b"/bad\xff.txt")).write_bytes(b"x")
    except OSError:
        pytest.skip("file system refuses the name")
    entries = survey(tmp_path, Fake(tag("source"))).entries
    assert [(entry.reason, entry.by) for entry in entries] == [("unreadable", "server")]
    assert entries[0].model_dump_json()


def test_empty_and_duplicate(tmp_path: Path) -> None:
    tree(tmp_path, {"a.txt": b"same", "b.txt": b"same", "c.txt": b"", "d.txt": b""})
    fake = Fake(tag("data"))
    entries = by_path(survey(tmp_path, fake))
    assert entries["a.txt"].reason == "data"
    assert (entries["b.txt"].reason, entries["b.txt"].same_as, entries["b.txt"].by) == ("duplicate", "a.txt", "server")
    assert entries["c.txt"].reason == "empty"
    assert entries["d.txt"].reason == "empty"
    assert entries["d.txt"].same_as is None
    assert [[seen.path for seen in batch] for batch in fake.calls] == [["a.txt"]]


def test_batches_follow_setting(tmp_path: Path) -> None:
    tree(tmp_path, {f"f{n}.py": str(n).encode() for n in range(5)})
    fake = Fake(tag("source"))
    survey(tmp_path, fake, SurveySettings(batch=2))
    assert [len(batch) for batch in fake.calls] == [2, 2, 1]


def refusals() -> list[Callable[[list[Seen]], JsonValue]]:
    return [
        lambda batch: {"tags": [{"entry": "nope.py", "reason": "source"}]},
        lambda batch: {"tags": [{"entry": each.path, "reason": "source"} for each in batch * 2]},
        lambda batch: {"tags": [{"entry": batch[0].path, "reason": "source"}]},
        lambda batch: {"tags": [{"entry": each.path, "reason": "maybe"} for each in batch]},
        lambda batch: {"tags": [{"entry": each.path, "reason": "source", "keep": False} for each in batch]},
        lambda batch: {"tags": [{"entry": each.path, "reason": "source"} for each in batch], "note": "x"},
        lambda batch: [{"entry": each.path, "reason": "source"} for each in batch],
        lambda batch: "a.py is source, b.py is source",
    ]


@pytest.mark.parametrize(
    "answer",
    refusals(),
    ids=["outside", "twice", "missing", "off-list", "extra-field", "extra-top", "bare-list", "free-text"],
)
def test_refused_batch_retried_then_undecided(tmp_path: Path, answer: Callable[[list[Seen]], JsonValue]) -> None:
    tree(tmp_path, {"a.py": b"a", "b.py": b"b"})
    fake = Fake(answer)
    inventory = survey(tmp_path, fake)
    assert len(fake.calls) == 2
    assert {(entry.reason, entry.by, entry.keep) for entry in inventory.entries} == {("undecided", "server", True)}
    assert inventory.header.counts[ServerReason.UNDECIDED] == 2


def test_retry_count_setting(tmp_path: Path) -> None:
    tree(tmp_path, {"a.py": b"a"})
    fake = Fake(lambda batch: {"tags": []})
    survey(tmp_path, fake, SurveySettings(retries=3))
    assert len(fake.calls) == 4


def test_retry_succeeds(tmp_path: Path) -> None:
    tree(tmp_path, {"a.py": b"a"})
    replies: list[JsonValue] = [{"tags": []}, {"tags": [{"entry": "a.py", "reason": "config"}]}]
    answers = iter(replies)
    entry = survey(tmp_path, Fake(lambda batch: next(answers))).entries[0]
    assert (entry.reason, entry.by) == ("config", "model")


def test_one_refused_batch_keeps_others(tmp_path: Path) -> None:
    tree(tmp_path, {"a.py": b"a", "b.py": b"b"})
    fake = Fake(lambda batch: {"tags": []} if batch[0].path == "b.py" else tag("doc")(batch))
    entries = by_path(survey(tmp_path, fake, SurveySettings(batch=1, retries=0)))
    assert (entries["a.py"].reason, entries["b.py"].reason) == ("doc", "undecided")


@pytest.mark.parametrize(
    ("reason", "keep"),
    [
        ("source", True),
        ("doc", True),
        ("config", True),
        ("data", True),
        ("unknown", True),
        ("generated", False),
        ("vendored", False),
        ("lockfile", False),
        ("test-data", False),
        ("asset", False),
    ],
)
def test_keep_follows_reason(tmp_path: Path, reason: str, *, keep: bool) -> None:
    tree(tmp_path, {"a": b"a"})
    assert survey(tmp_path, Fake(tag(reason))).entries[0].keep is keep


def test_server_reasons_not_kept_by_default(tmp_path: Path) -> None:
    tree(tmp_path, {".gitignore": b"x\n", "x": b"x", "e": b"", "a": b"1", "b": b"1"})
    entries = by_path(survey(tmp_path, Fake(tag("source"))))
    assert [entries[path].keep for path in ["x", "e", "b"]] == [False, False, False]


def test_keep_map_is_a_setting(tmp_path: Path) -> None:
    tree(tmp_path, {"a": b"a"})
    settings = SurveySettings(keep={**SurveySettings().keep, ModelReason.ASSET: True})
    assert survey(tmp_path, Fake(tag("asset")), settings).entries[0].keep


def test_header(tmp_path: Path) -> None:
    tree(tmp_path, {"a.py": b"a", "b.md": b"b", "c": b""})
    fake = Fake(tag("unknown"))
    header = survey(tmp_path, fake).header
    assert header.location == str(tmp_path.resolve())
    assert header.model == "fake-small"
    assert header.time.tzinfo is not None
    assert header.counts[ModelReason.UNKNOWN] == 2
    assert header.counts[ServerReason.EMPTY] == 1
    assert header.counts[ModelReason.SOURCE] == 0


def test_strict_models(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        SurveySettings.model_validate({"batch": 0})
    with pytest.raises(ValidationError):
        SurveySettings.model_validate({"size": 10})
    inventory = survey(tree(tmp_path, {"a": b"a"}), Fake(tag("source")))
    assert Inventory.model_validate_json(inventory.model_dump_json()) == inventory


def test_location_must_be_folder(tmp_path: Path) -> None:
    with pytest.raises(NotADirectoryError):
        survey(tree(tmp_path, {"a": b"a"}) / "a", Fake(tag("source")))


@pytest.mark.parametrize(
    ("name", "data", "reason"),
    [
        ("t.parquet", b"PAR1rest", "data"),
        ("noext", b"PAR1rest", "data"),
        ("db", b"SQLite format 3\0rest", "data"),
        ("x.csv", b"a,b\n1,2\n", "data"),
        ("logo", b"\x89PNG\r\n\x1a\nrest", "asset"),
        ("logo.txt", b"\x89PNG\r\n\x1a\nrest", "asset"),
        ("f.woff2", b"wOF2rest", "asset"),
        ("tool", b"\x7fELFrest", "asset"),
        ("icon.svg", b"<svg/>", "asset"),
        ("uv.lock", b"version = 1\n", "lockfile"),
        ("package-lock.json", b"{}", "lockfile"),
        ("m.pyc", b"\x00\x01", "generated"),
    ],
)
def test_server_decides_known_formats(tmp_path: Path, name: str, data: bytes, reason: str) -> None:
    tree(tmp_path, {name: data})
    fake = Fake(tag("unknown"))
    entry = survey(tmp_path, fake).entries[0]
    assert (entry.reason, entry.by) == (reason, "server")
    assert fake.calls == []


def test_magic_wins_over_extension(tmp_path: Path) -> None:
    tree(tmp_path, {"photo.csv": b"\xff\xd8\xffrest"})
    assert survey(tmp_path, Fake(tag("unknown"))).entries[0].reason == "asset"


def test_format_table_is_a_setting(tmp_path: Path) -> None:
    tree(tmp_path, {"a.sql": b"select 1", "b.csv": b"a"})
    formats = Formats(extensions={".sql": ModelReason.SOURCE}, names={}, magic={})
    fake = Fake(tag("data"))
    entries = by_path(survey(tmp_path, fake, SurveySettings(formats=formats)))
    assert (entries["a.sql"].reason, entries["a.sql"].by) == ("source", "server")
    assert (entries["b.csv"].reason, entries["b.csv"].by) == ("data", "model")


def test_name_needs_judgment_goes_to_model(tmp_path: Path) -> None:
    tree(tmp_path, {"scripts/x.sql": b"select 1", "a.md": b"# a"})
    fake = Fake(tag("test-data"))
    survey(tmp_path, fake)
    assert [[seen.path for seen in batch] for batch in fake.calls] == [["a.md", "scripts/x.sql"]]


def test_tool_schema_enforces_enum_and_entries(tmp_path: Path) -> None:
    tree(tmp_path, {"a.py": b"a", "b.py": b"b"})
    fake = Fake(tag("source"))
    survey(tmp_path, fake)
    tool = fake.tools[0]
    assert tool.name == "tag"
    tags = tool.input_schema["properties"]
    assert isinstance(tags, dict)
    assert tags["tags"] == {
        "type": "array",
        "minItems": 2,
        "maxItems": 2,
        "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["entry", "reason"],
            "properties": {
                "entry": {"enum": ["a.py", "b.py"]},
                "reason": {"enum": [reason.value for reason in ModelReason]},
            },
        },
    }
    assert tool.input_schema["additionalProperties"] is False
