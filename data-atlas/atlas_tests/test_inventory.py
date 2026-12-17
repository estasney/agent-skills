import asyncio
import json
import os
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue, ValidationError

from data_atlas.inventory import Checked, GitRefused, Reason, Row, Tag, inventory, source_of, survey, tag
from data_atlas.mcp import server
from data_atlas.store import Change, Start, Store, StringValue, opened


def tree(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def located(tmp_path: Path, files: dict[str, str]) -> tuple[Path, Path]:
    return tmp_path / "ws", tree(tmp_path / "repo", files)


def test_lists_every_file_sorted(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"b.py": "b", "a/z.md": "z", "a/c.csv": "c"})
    assert survey(workspace, repo) == [Row(entry="a/c.csv"), Row(entry="a/z.md"), Row(entry="b.py")]


def test_form_rows_have_blank_reason(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a"})
    assert [row.reason for row in survey(workspace, repo)] == [None]


def test_gitignore_at_any_level(tmp_path: Path) -> None:
    workspace, repo = located(
        tmp_path,
        {
            ".gitignore": "*.log\nbuild/\n",
            "keep.py": "k",
            "run.log": "l",
            "build/out.o": "o",
            "sub/.gitignore": "local.txt\n!run2.log\n",
            "sub/local.txt": "t",
            "sub/run2.log": "r",
            "other/local.txt": "u",
        },
    )
    assert [row.entry for row in survey(workspace, repo)] == [
        ".gitignore",
        "keep.py",
        "other/local.txt",
        "sub/.gitignore",
        "sub/run2.log",
    ]


def test_anchored_pattern_relative_to_its_gitignore(tmp_path: Path) -> None:
    workspace, repo = located(
        tmp_path, {"sub/.gitignore": "/x.py\n", "sub/x.py": "x", "sub/deep/x.py": "x", "x.py": "x"}
    )
    assert [row.entry for row in survey(workspace, repo)] == ["sub/.gitignore", "sub/deep/x.py", "x.py"]


def git_in(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo), *args], check=True, capture_output=True
    )


def committed(repo: Path, add: list[str]) -> Path:
    git_in(repo, "init", "-q")
    git_in(repo, "add", "-f", *add)
    return repo


def entries(workspace: Path, location: Path) -> list[str]:
    return [row.entry for row in survey(workspace, location)]


def test_git_repository_lists_tracked_and_unignored_untracked(tmp_path: Path) -> None:
    workspace, repo = located(
        tmp_path,
        {
            ".gitignore": "*.log\nbuild/\n",
            "kept.log": "tracked although ignored",
            "run.log": "l",
            "build/out.o": "o",
            "sub/.gitignore": "!*.log\n/x.py\n",
            "sub/deep/x.py": "x",
            "sub/x.py": "x",
            "sub/deep/a.log": "a",
            "new.py": "n",
        },
    )
    committed(repo, [".gitignore", "kept.log"])
    assert entries(workspace, repo) == [
        ".gitignore",
        "kept.log",
        "new.py",
        "sub/.gitignore",
        "sub/deep/a.log",
        "sub/deep/x.py",
    ]


def test_folder_inside_git_repository_lists_relative_to_it(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {".gitignore": "*.tmp\n", "sub/a.py": "a", "sub/b.tmp": "b", "top.py": "t"})
    committed(repo, [".gitignore"])
    assert entries(workspace, repo / "sub") == ["a.py"]


def test_deleted_tracked_file_not_listed(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"gone.py": "g", "here.py": "h"})
    committed(repo, ["gone.py", "here.py"])
    (repo / "gone.py").unlink()
    assert entries(workspace, repo) == ["here.py"]


def test_nested_repository_and_submodule_list_nothing_inside(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a", "nested/n.py": "n", "mod/m.py": "m"})
    committed(repo / "mod", ["m.py"])
    git_in(repo / "mod", "commit", "-qm", "m")
    committed(repo / "nested", ["n.py"])
    committed(repo, ["a.py"])
    git_in(repo, "add", "mod")
    assert entries(workspace, repo) == ["a.py"]


def test_symlink_listed_as_entry(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"real/f.py": "f"})
    (repo / "link").symlink_to("real")
    committed(repo, ["real/f.py", "link"])
    assert entries(workspace, repo) == ["link", "real/f.py"]


def test_outside_git_nested_negations_follow_git(tmp_path: Path) -> None:
    workspace, repo = located(
        tmp_path,
        {
            ".gitignore": "*.log\nlogs/*\n!logs/keep/\nbuild/\n",
            "a/.gitignore": "!*.log\n",
            "a/b/.gitignore": "x.log\n",
            "a/b/x.log": "x",
            "a/b/y.log": "y",
            "a/z.log": "z",
            "top.log": "t",
            "logs/drop.txt": "d",
            "logs/keep/k.txt": "k",
            "build/.gitignore": "!out.o\n",
            "build/out.o": "o",
            "nested/n.py": "n",
        },
    )
    git_in(repo / "nested", "init", "-q")
    assert entries(workspace, repo) == [
        ".gitignore",
        "a/.gitignore",
        "a/b/.gitignore",
        "a/b/y.log",
        "a/z.log",
        "logs/keep/k.txt",
    ]


@pytest.mark.parametrize("marker", [None, "gitdir: /missing\n", "junk\n", "gitdir: \n"])
def test_stale_git_marker_listed_as_plain_folder(tmp_path: Path, marker: str | None) -> None:
    workspace, repo = located(tmp_path, {".gitignore": "*.log\n", "a.py": "a", "b.log": "b"})
    match marker:
        case None:
            (repo / ".git").mkdir()
        case text:
            (repo / ".git").write_text(text)
    assert entries(workspace, repo) == [".gitignore", "a.py"]


def test_inherited_git_variables_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a"})
    other = committed(tree(tmp_path / "other", {"o.py": "o"}), ["o.py"])
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    monkeypatch.setenv("GIT_INDEX_FILE", str(other / ".git" / "index"))
    assert entries(workspace, repo) == ["a.py"]


@pytest.mark.parametrize("place", ["repository", "folder"])
@pytest.mark.parametrize(
    "machine",
    [
        {".gitconfig": "[core]\n\texcludesFile = ~/global-ignore\n", "global-ignore": "*.py\n"},
        {".config/git/ignore": "*.py\n"},
    ],
)
def test_machine_git_config_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: str, machine: dict[str, str]
) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a", "b.md": "b"})
    match place:
        case "repository":
            git_in(repo, "init", "-q")
        case _:
            pass
    home = tree(tmp_path / "home", machine)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    assert entries(workspace, repo) == ["a.py", "b.md"]


def test_clone_private_exclude_ignored(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {".gitignore": "*.tmp\n", "a.py": "a", "b.tmp": "b"})
    git_in(repo, "init", "-q")
    (repo / ".git" / "info" / "exclude").write_text("a.py\n")
    assert entries(workspace, repo) == [".gitignore", "a.py"]


@pytest.mark.skipif(os.geteuid() != 0, reason="changing a folder's owner needs root")
def test_location_owned_by_another_user_is_trusted(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {".gitignore": "*.log\n", "kept.log": "k", "run.log": "r", "sub/a.py": "a"})
    committed(repo, [".gitignore", "kept.log"])
    for path in [repo, *repo.rglob("*")]:
        shutil.chown(path, "nobody")
    assert entries(workspace, repo) == [".gitignore", "kept.log", "sub/a.py"]
    assert entries(tmp_path / "ws2", repo / "sub") == ["a.py"]


def test_refused_repository_fails_without_fallback(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a"})
    committed(repo, ["a.py"])
    git_in(repo, "config", "core.repositoryformatversion", "99")
    with pytest.raises(GitRefused, match="git refused"):
        survey(workspace, repo)
    assert not (workspace / "store.sqlite3").exists()


def test_missing_git_fails_in_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a"})
    committed(repo, ["a.py"])
    monkeypatch.setenv("PATH", "")
    with pytest.raises(GitRefused, match="not installed"):
        survey(workspace, repo)


def test_location_may_be_a_file(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {".gitignore": "a.py\n", "a.py": "a"})
    assert survey(workspace, repo / "a.py") == [Row(entry=".")]
    assert tag(workspace, repo / "a.py", [Tag(entry=".", reason=Reason.SOURCE)]).done
    assert inventory(workspace, repo / "a.py") == [Row(entry=".", reason=Reason.SOURCE)]


def test_missing_location_refused(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a"})
    with pytest.raises(FileNotFoundError):
        survey(workspace, repo / "gone")


def test_whole_reply_stores_every_reason(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a", "b.md": "b"})
    survey(workspace, repo)
    checked = tag(workspace, repo, [Tag(entry="a.py", reason=Reason.SOURCE), Tag(entry="b.md", reason=Reason.DOC)])
    assert checked == Checked(done=True, missing=[], extra=[], repeated=[])
    store = opened(workspace)
    source = source_of(store, repo.resolve())
    assert source is not None
    assert StringValue(value=repo.resolve().as_uri()) in [
        each.value for each in store.statements(source) if each.property == Start.LOCATION
    ]
    store.close()
    assert inventory(workspace, repo) == [Row(entry="a.py", reason=Reason.SOURCE), Row(entry="b.md", reason=Reason.DOC)]


def test_missing_named_then_asked_again(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a", "b.md": "b", "c.csv": "c"})
    survey(workspace, repo)
    first = tag(workspace, repo, [Tag(entry="a.py", reason=Reason.SOURCE)])
    assert first == Checked(done=False, missing=["b.md", "c.csv"], extra=[], repeated=[])
    second = tag(workspace, repo, [Tag(entry="b.md", reason=Reason.DOC), Tag(entry="c.csv", reason=Reason.DATA)])
    assert second == Checked(done=True, missing=[], extra=[], repeated=[])
    assert [row.reason for row in inventory(workspace, repo)] == [Reason.SOURCE, Reason.DOC, Reason.DATA]


def test_extra_named_and_not_stored(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a"})
    survey(workspace, repo)
    checked = tag(
        workspace, repo, [Tag(entry="a.py", reason=Reason.SOURCE), Tag(entry="ghost.py", reason=Reason.SOURCE)]
    )
    assert checked == Checked(done=True, missing=[], extra=["ghost.py"], repeated=[])
    assert [row.entry for row in inventory(workspace, repo)] == ["a.py"]


def test_already_filled_row_is_extra(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a", "b.py": "b"})
    survey(workspace, repo)
    tag(workspace, repo, [Tag(entry="a.py", reason=Reason.SOURCE)])
    checked = tag(workspace, repo, [Tag(entry="a.py", reason=Reason.DOC), Tag(entry="b.py", reason=Reason.SOURCE)])
    assert checked == Checked(done=True, missing=[], extra=["a.py"], repeated=[])
    assert inventory(workspace, repo)[0].reason == Reason.SOURCE


def test_repeated_entry_not_stored_and_asked_again(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a", "b.py": "b"})
    survey(workspace, repo)
    checked = tag(
        workspace,
        repo,
        [
            Tag(entry="a.py", reason=Reason.SOURCE),
            Tag(entry="a.py", reason=Reason.TEST_DATA),
            Tag(entry="b.py", reason=Reason.SOURCE),
        ],
    )
    assert checked == Checked(done=False, missing=["a.py"], extra=[], repeated=["a.py"])
    assert inventory(workspace, repo)[0].reason is None


def test_locations_sit_side_by_side(tmp_path: Path) -> None:
    workspace, first = located(tmp_path, {"a.py": "a"})
    second = tree(tmp_path / "other", {"b.md": "b"})
    survey(workspace, first)
    tag(workspace, first, [Tag(entry="a.py", reason=Reason.SOURCE)])
    survey(workspace, second)
    tag(workspace, second, [Tag(entry="b.md", reason=Reason.DOC)])
    assert inventory(workspace, first) == [Row(entry="a.py", reason=Reason.SOURCE)]
    assert inventory(workspace, second) == [Row(entry="b.md", reason=Reason.DOC)]


def test_resurvey_refused_and_keeps_tags(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a"})
    survey(workspace, repo)
    tag(workspace, repo, [Tag(entry="a.py", reason=Reason.SOURCE)])
    tree(repo, {"b.py": "b"})
    with pytest.raises(FileExistsError):
        survey(workspace, repo / ".")
    assert inventory(workspace, repo) == [Row(entry="a.py", reason=Reason.SOURCE)]


def shapes() -> list[dict[str, JsonValue]]:
    return [
        {"entry": "a.py", "reason": "maybe"},
        {"entry": "a.py"},
        {"entry": "a.py", "reason": "source", "keep": False},
        {"reason": "source"},
    ]


@pytest.mark.parametrize("raw", shapes(), ids=["off-enum", "no-reason", "extra-field", "no-entry"])
def test_tag_shape_is_closed(raw: dict[str, JsonValue]) -> None:
    with pytest.raises(ValidationError):
        Tag.model_validate(raw)


def test_reason_enum() -> None:
    assert [reason.value for reason in Reason] == [
        "source",
        "doc",
        "config",
        "data",
        "generated",
        "vendored",
        "test-data",
        "unknown",
    ]


async def tool_schemas() -> dict[str, dict[str, JsonValue]]:
    async with Client(server()) as client:
        return {tool.name: tool.input_schema for tool in await client.list_tools() if tool.name.startswith("inventory")}


def test_tool_schema_static_and_closed() -> None:
    schemas = asyncio.run(tool_schemas())
    tagged = json.dumps(schemas["inventory_tag"])
    assert '"enum": ["source", "doc", "config", "data", "generated", "vendored", "test-data", "unknown"]' in tagged
    assert '"additionalProperties": false' in tagged
    assert set(schemas) == {"inventory_list", "inventory_tag"}


async def round_trip(workspace: Path, repo: Path) -> tuple[JsonValue, bool, JsonValue]:
    async with Client(server()) as client:
        form = await client.call_tool("inventory_list", {"workspace": str(workspace), "location": str(repo)})
        refused = await client.call_tool(
            "inventory_tag",
            {"workspace": str(workspace), "location": str(repo), "tags": [{"entry": "a.py", "reason": "maybe"}]},
            raise_on_error=False,
        )
        checked = await client.call_tool(
            "inventory_tag",
            {"workspace": str(workspace), "location": str(repo), "tags": [{"entry": "a.py", "reason": "source"}]},
        )
        return form.structured_content, refused.is_error, checked.structured_content


def test_tools_round_trip(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a"})
    form, refused, checked = asyncio.run(round_trip(workspace, repo))
    assert form == {"result": [{"entry": "a.py"}]}
    assert refused
    assert checked == {"done": True}
    assert inventory(workspace, repo) == [Row(entry="a.py", reason=Reason.SOURCE)]


def tag_one(workspace: Path, repo: Path, entry: str) -> Checked:
    return tag(workspace, repo, [Tag(entry=entry, reason=Reason.SOURCE)])


@pytest.mark.parametrize("pool", [ThreadPoolExecutor, ProcessPoolExecutor])
def test_parallel_tags_all_land(tmp_path: Path, pool: type[ThreadPoolExecutor | ProcessPoolExecutor]) -> None:
    names = [f"f{number:02}.py" for number in range(24)]
    workspace, repo = located(tmp_path, dict.fromkeys(names, "x"))
    survey(workspace, repo)
    with pool(max_workers=8) as workers:
        list(workers.map(tag_one, [workspace] * len(names), [repo] * len(names), names))
    assert [row.reason for row in inventory(workspace, repo)] == [Reason.SOURCE] * len(names)


def test_interrupted_write_keeps_previous_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a", "b.py": "b", "c.py": "c"})
    survey(workspace, repo)
    tag_one(workspace, repo, "a.py")
    before = inventory(workspace, repo)
    calls: list[int] = []
    original = Store.project

    def cut(store: Store, change: Change) -> None:
        calls.append(1)
        if len(calls) == 2:
            raise OSError("power cut")
        original(store, change)

    monkeypatch.setattr(Store, "project", cut)
    with pytest.raises(OSError, match="power cut"):
        tag(workspace, repo, [Tag(entry="b.py", reason=Reason.SOURCE), Tag(entry="c.py", reason=Reason.SOURCE)])
    monkeypatch.undo()
    assert inventory(workspace, repo) == before


def test_workspace_inside_location_not_listed(tmp_path: Path) -> None:
    repo = tree(tmp_path / "repo", {"a.py": "a", ".atlas/store.sqlite3": "x", ".atlas/notes.md": "n"})
    assert [row.entry for row in survey(repo / ".atlas", repo)] == ["a.py"]


@pytest.mark.parametrize("workspace", [".", ".."])
def test_location_at_or_inside_workspace_refused(tmp_path: Path, workspace: str) -> None:
    repo = tree(tmp_path / "repo", {"a.py": "a"})
    with pytest.raises(ValueError, match="workspace"):
        survey(repo / workspace, repo)
    assert not (repo / workspace / "store.sqlite3").exists()
