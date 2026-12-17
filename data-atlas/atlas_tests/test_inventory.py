import asyncio
import json
import subprocess
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue, ValidationError

from data_atlas.inventory import Checked, Reason, Row, Tag, load, survey, tag
from data_atlas.mcp import server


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


def test_git_folder_not_listed(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {".git/HEAD": "ref", "a.py": "a"})
    assert [row.entry for row in survey(workspace, repo)] == ["a.py"]


def committed(repo: Path, add: list[str]) -> Path:
    run = ["git", "-C", str(repo)]
    subprocess.run([*run, "init", "-q"], check=True)
    subprocess.run([*run, "add", "-f", *add], check=True)
    return repo


def git_listed(location: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(location), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True,
        check=True,
    ).stdout.decode()
    return sorted(entry for entry in out.split("\0") if entry)


def test_git_repository_listing_equals_git(tmp_path: Path) -> None:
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
    assert [row.entry for row in survey(workspace, repo)] == git_listed(repo)
    assert "kept.log" in git_listed(repo)


def test_folder_inside_git_repository_lists_what_git_lists_there(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {".gitignore": "*.tmp\n", "sub/a.py": "a", "sub/b.tmp": "b", "top.py": "t"})
    committed(repo, [".gitignore"])
    assert [row.entry for row in survey(workspace, repo / "sub")] == git_listed(repo / "sub") == ["a.py"]


def test_location_must_be_folder(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a"})
    with pytest.raises(NotADirectoryError):
        survey(workspace, repo / "a.py")


def test_whole_reply_stores_every_reason(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a", "b.md": "b"})
    survey(workspace, repo)
    checked = tag(workspace, repo, [Tag(entry="a.py", reason=Reason.SOURCE), Tag(entry="b.md", reason=Reason.DOC)])
    assert checked == Checked(done=True, missing=[], extra=[], repeated=[])
    stored = load(workspace, repo)
    assert stored.location == str(repo.resolve())
    assert stored.rows == [Row(entry="a.py", reason=Reason.SOURCE), Row(entry="b.md", reason=Reason.DOC)]


def test_missing_named_then_asked_again(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a", "b.md": "b", "c.csv": "c"})
    survey(workspace, repo)
    first = tag(workspace, repo, [Tag(entry="a.py", reason=Reason.SOURCE)])
    assert first == Checked(done=False, missing=["b.md", "c.csv"], extra=[], repeated=[])
    second = tag(workspace, repo, [Tag(entry="b.md", reason=Reason.DOC), Tag(entry="c.csv", reason=Reason.DATA)])
    assert second == Checked(done=True, missing=[], extra=[], repeated=[])
    assert [row.reason for row in load(workspace, repo).rows] == [Reason.SOURCE, Reason.DOC, Reason.DATA]


def test_extra_named_and_not_stored(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a"})
    survey(workspace, repo)
    checked = tag(
        workspace, repo, [Tag(entry="a.py", reason=Reason.SOURCE), Tag(entry="ghost.py", reason=Reason.SOURCE)]
    )
    assert checked == Checked(done=True, missing=[], extra=["ghost.py"], repeated=[])
    assert [row.entry for row in load(workspace, repo).rows] == ["a.py"]


def test_already_filled_row_is_extra(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a", "b.py": "b"})
    survey(workspace, repo)
    tag(workspace, repo, [Tag(entry="a.py", reason=Reason.SOURCE)])
    checked = tag(workspace, repo, [Tag(entry="a.py", reason=Reason.DOC), Tag(entry="b.py", reason=Reason.SOURCE)])
    assert checked == Checked(done=True, missing=[], extra=["a.py"], repeated=[])
    assert load(workspace, repo).rows[0].reason == Reason.SOURCE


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
    assert load(workspace, repo).rows[0].reason is None


def test_locations_sit_side_by_side(tmp_path: Path) -> None:
    workspace, first = located(tmp_path, {"a.py": "a"})
    second = tree(tmp_path / "other", {"b.md": "b"})
    survey(workspace, first)
    tag(workspace, first, [Tag(entry="a.py", reason=Reason.SOURCE)])
    survey(workspace, second)
    tag(workspace, second, [Tag(entry="b.md", reason=Reason.DOC)])
    assert load(workspace, first).rows == [Row(entry="a.py", reason=Reason.SOURCE)]
    assert load(workspace, second).rows == [Row(entry="b.md", reason=Reason.DOC)]


def test_resurvey_refused_and_keeps_tags(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "a"})
    survey(workspace, repo)
    tag(workspace, repo, [Tag(entry="a.py", reason=Reason.SOURCE)])
    tree(repo, {"b.py": "b"})
    with pytest.raises(FileExistsError):
        survey(workspace, repo / ".")
    assert load(workspace, repo).rows == [Row(entry="a.py", reason=Reason.SOURCE)]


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
    assert load(workspace, repo).rows == [Row(entry="a.py", reason=Reason.SOURCE)]
