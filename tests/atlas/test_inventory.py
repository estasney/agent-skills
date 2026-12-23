import asyncio
import json
import os
import shutil
import subprocess
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue, ValidationError
from sqlalchemy import Connection

from agent_skills_mcp.atlas import log, terms
from agent_skills_mcp.atlas.git import GitMissing, GitRefused, find_listing
from agent_skills_mcp.atlas.ids import list_entities
from agent_skills_mcp.atlas.inventory import Reason, Row
from agent_skills_mcp.atlas.listing import DatabaseLocation
from agent_skills_mcp.atlas.mcp import tag_inventory
from agent_skills_mcp.atlas.places import find_source
from agent_skills_mcp.atlas.records import Change, StringValue
from agent_skills_mcp.atlas.statements import list_statements
from agent_skills_mcp.atlas.tagging import Checked, Tag
from agent_skills_mcp.atlas.terms import read_label
from agent_skills_mcp.atlas.trimming import trim_value
from agent_skills_mcp.atlas.vocabulary import Start
from agent_skills_mcp.atlas.wording import describe_error
from agent_skills_mcp.models.base import UnknownHome

from .reads import read_inventory
from .tools import build_environment_server, call_store, open_store, run_tool, survey_location


def write_files(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def create_location(tmp_path: Path, files: dict[str, str]) -> tuple[Path, Path]:
    return tmp_path / "atlas.sqlite3", write_files(tmp_path / "repo", files)


def run_git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo), *args], check=True, capture_output=True
    )


def initialize_repository(repo: Path) -> Path:
    run_git(repo, "init", "-q")
    return repo


def track_files(repo: Path, add: list[str]) -> Path:
    initialize_repository(repo)
    run_git(repo, "add", "-f", *add)
    return repo


def get_git_directory() -> str:
    return ".git"


def mark_stale(folder: Path, marker: str | None) -> None:
    match marker:
        case None:
            (folder / get_git_directory()).mkdir()
        case text:
            (folder / get_git_directory()).write_text(text)


def read_git_error(folder: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(folder), "ls-files", "--others"],
        capture_output=True,
        check=False,
        text=True,
        env={**os.environ, "LC_ALL": "C"},
    ).stderr.strip()


def get_exclude_file() -> str:
    return f"{get_git_directory()}/info/exclude"


def commit_files(repo: Path) -> Path:
    run_git(repo, "commit", "-qm", repo.name)
    return repo


def stage_file(repo: Path, path: str) -> Path:
    run_git(repo, "add", path)
    return repo


def set_format_version(repo: Path, version: str) -> None:
    run_git(repo, "config", "core.repositoryformatversion", version)


def survey_entries(database: Path, location: Path) -> list[str]:
    return [row.entry for row in survey_location(database, str(location)).result]


def build_contents(names: Iterable[str]) -> dict[str, str]:
    return {name: name for name in names}


def build_tags(reasons: dict[str, Reason]) -> list[Tag]:
    return [Tag(entry=entry, reason=reason) for entry, reason in reasons.items()]


def build_rows(reasons: dict[str, Reason | None]) -> list[Row]:
    return [Row(entry=entry, reason=reason) for entry, reason in reasons.items()]


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        pytest.param({"b.py": "b", "a/z.md": "z", "a/c.csv": "c"}, ["a/c.csv", "a/z.md", "b.py"], id="nested"),
        pytest.param({"only.txt": "o"}, ["only.txt"], id="one-file"),
        pytest.param({"x/y/z/deep.md": "d", "top.md": "t"}, ["top.md", "x/y/z/deep.md"], id="deep"),
    ],
)
def test_lists_every_file_sorted(tmp_path: Path, files: dict[str, str], expected: list[str]) -> None:
    """
    Arrange: a directory with files at the top and in subdirectories, outside any git repository.
    Act: survey the directory.
    Assert: the listing has one row per file, as paths relative to the directory, in sorted order, each with no
    reason yet.
    """
    database, repo = create_location(tmp_path, files)
    assert survey_location(database, str(repo)).result == [Row(entry=entry) for entry in expected]


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        pytest.param(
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
            [".gitignore", "keep.py", "other/local.txt", "sub/.gitignore", "sub/run2.log"],
            id="levels-and-negation",
        ),
        pytest.param(
            {"sub/.gitignore": "/x.py\n", "sub/x.py": "x", "sub/deep/x.py": "x", "x.py": "x"},
            ["sub/.gitignore", "sub/deep/x.py", "x.py"],
            id="anchored-to-its-gitignore",
        ),
        pytest.param(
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
            },
            [".gitignore", "a/.gitignore", "a/b/.gitignore", "a/b/y.log", "a/z.log", "logs/keep/k.txt"],
            id="nested-negations",
        ),
    ],
)
def test_gitignore_outside_git_follows_git(tmp_path: Path, files: dict[str, str], expected: list[str]) -> None:
    """
    Arrange: a directory outside git with .gitignore files at several levels, anchored patterns, directory
    patterns and negations.
    Act: survey the directory.
    Assert: the listing is the files that git itself does not ignore.
    """
    database, repo = create_location(tmp_path, files)
    assert survey_entries(database, repo) == expected


@pytest.mark.parametrize(
    ("files", "tracked", "expected"),
    [
        pytest.param(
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
            [".gitignore", "kept.log"],
            [".gitignore", "kept.log", "new.py", "sub/.gitignore", "sub/deep/a.log", "sub/deep/x.py"],
            id="tracked-ignored-and-untracked",
        ),
        pytest.param(
            {".gitignore": "*\n", "a.py": "a", "b.py": "b"},
            ["a.py"],
            ["a.py"],
            id="ignore-everything-but-tracked",
        ),
    ],
)
def test_git_repository_lists_tracked_and_unignored_untracked(
    tmp_path: Path, files: dict[str, str], tracked: list[str], expected: list[str]
) -> None:
    """
    Arrange: a git repository with tracked files, some of which .gitignore matches, plus ignored and untracked
    files.
    Act: survey the repository.
    Assert: the listing is the tracked files plus the untracked files that git does not ignore.
    """
    database, repo = create_location(tmp_path, files)
    track_files(repo, tracked)
    assert survey_entries(database, repo) == expected


@pytest.mark.parametrize(
    ("files", "tracked", "inner", "expected"),
    [
        pytest.param(
            {".gitignore": "*.tmp\n", "sub/a.py": "a", "sub/b.tmp": "b", "top.py": "t"},
            [".gitignore"],
            "sub",
            ["a.py"],
            id="top-gitignore-applies",
        ),
        pytest.param(
            {"x/y/.gitignore": "*.md\n", "x/y/z/a.md": "a", "x/y/z/b.py": "b"},
            ["x/y/.gitignore"],
            "x/y/z",
            ["b.py"],
            id="ancestor-gitignore-applies",
        ),
    ],
)
def test_folder_inside_git_repository_lists_relative_to_it(
    tmp_path: Path, files: dict[str, str], tracked: list[str], inner: str, expected: list[str]
) -> None:
    """
    Arrange: a git repository with a .gitignore above a subdirectory.
    Act: survey only the subdirectory.
    Assert: the repository's .gitignore still applies, and the paths are relative to the subdirectory.
    """
    database, repo = create_location(tmp_path, files)
    track_files(repo, tracked)
    assert survey_entries(database, repo / inner) == expected


@pytest.mark.parametrize(
    ("files", "deleted", "expected"),
    [
        pytest.param({"gone.py": "g", "here.py": "h"}, ["gone.py"], ["here.py"], id="one-deleted"),
        pytest.param({"a/x.py": "x", "a/y.py": "y", "b.py": "b"}, ["a/x.py", "a/y.py"], ["b.py"], id="dir-emptied"),
    ],
)
def test_deleted_tracked_file_not_listed(
    tmp_path: Path, files: dict[str, str], deleted: list[str], expected: list[str]
) -> None:
    """
    Arrange: a git repository with tracked files, some of them deleted from disk.
    Act: survey the repository.
    Assert: only the files that are still on disk are listed.
    """
    database, repo = create_location(tmp_path, files)
    track_files(repo, list(files))
    for name in deleted:
        (repo / name).unlink()
    assert survey_entries(database, repo) == expected


@pytest.mark.parametrize(
    ("files", "nested", "submodule", "expected"),
    [
        pytest.param(
            {"a.py": "a", "nested/n.py": "n", "mod/m.py": "m"}, "nested", "mod", ["a.py"], id="nested-and-submodule"
        ),
        pytest.param(
            {"src/a.py": "a", "x/nested/n.py": "n", "lib/mod/m.py": "m", "lib/b.py": "b"},
            "x/nested",
            "lib/mod",
            ["lib/b.py", "src/a.py"],
            id="deeper",
        ),
    ],
)
def test_nested_repository_and_submodule_list_nothing_inside(
    tmp_path: Path, files: dict[str, str], nested: str, submodule: str, expected: list[str]
) -> None:
    """
    Arrange: a git repository that holds a nested repository and a submodule.
    Act: survey the outer repository.
    Assert: nothing inside the nested repository or the submodule is listed.
    """
    database, repo = create_location(tmp_path, files)
    inner = repo / submodule
    commit_files(track_files(inner, [path.name for path in inner.iterdir() if path.is_file()]))
    initialize_repository(repo / nested)
    stage_file(track_files(repo, expected), submodule)
    assert survey_entries(database, repo) == expected


@pytest.mark.parametrize(
    ("files", "link", "target", "expected"),
    [
        pytest.param({"real/f.py": "f"}, "link", "real", ["link", "real/f.py"], id="to-directory"),
        pytest.param({"real.py": "f"}, "alias.py", "real.py", ["alias.py", "real.py"], id="to-file"),
    ],
)
def test_symlink_listed_as_entry(
    tmp_path: Path, files: dict[str, str], link: str, target: str, expected: list[str]
) -> None:
    """
    Arrange: a git repository with a committed symlink.
    Act: survey the repository.
    Assert: the symlink is listed as one entry, and the files behind it are listed only at their real path.
    """
    database, repo = create_location(tmp_path, files)
    (repo / link).symlink_to(target)
    track_files(repo, [*files, link])
    assert survey_entries(database, repo) == expected


@pytest.mark.parametrize(
    ("files", "nested", "expected"),
    [
        pytest.param({"a.py": "a", "nested/n.py": "n"}, "nested", ["a.py"], id="top"),
        pytest.param(
            {"a/x.py": "x", "a/b/nested/n.py": "n", "a/b/c.md": "c"}, "a/b/nested", ["a/b/c.md", "a/x.py"], id="deep"
        ),
    ],
)
def test_nested_repository_outside_git_lists_nothing_inside(
    tmp_path: Path, files: dict[str, str], nested: str, expected: list[str]
) -> None:
    """
    Arrange: a directory outside git that holds a nested git repository.
    Act: survey the directory.
    Assert: nothing inside the nested repository is listed.
    """
    database, repo = create_location(tmp_path, files)
    initialize_repository(repo / nested)
    assert survey_entries(database, repo) == expected


@pytest.mark.parametrize("marker", [None, "gitdir: /missing\n", "junk\n", "gitdir: \n"])
@pytest.mark.parametrize(
    ("files", "expected"),
    [
        pytest.param({".gitignore": "*.log\n", "a.py": "a", "b.log": "b"}, [".gitignore", "a.py"], id="top-ignore"),
        pytest.param(
            {"d/.gitignore": "*.tmp\n", "d/x.tmp": "x", "d/y.md": "y"}, ["d/.gitignore", "d/y.md"], id="nested"
        ),
    ],
)
def test_stale_git_marker_listed_as_plain_folder(
    tmp_path: Path, marker: str | None, files: dict[str, str], expected: list[str]
) -> None:
    """
    Arrange: a directory with a .git entry that is not a valid repository. The entry is an empty directory or a broken
    gitdir file.
    Act: survey the directory.
    Assert: the directory is listed as a plain directory, with its .gitignore still applied.
    """
    database, repo = create_location(tmp_path, files)
    mark_stale(repo, marker)
    assert survey_entries(database, repo) == expected


@pytest.mark.parametrize("marker", [None, "gitdir: /missing\n", "junk\n", "gitdir: \n"])
@pytest.mark.parametrize(
    ("files", "inner", "expected"),
    [
        pytest.param({"sub/.gitignore": "*.log\n", "sub/a.py": "a", "sub/b.log": "b"}, "sub", [".gitignore", "a.py"]),
        pytest.param({"x/y/c.md": "c", "x/d.md": "d"}, "x/y", ["c.md"]),
    ],
    ids=["child", "grandchild"],
)
def test_folder_below_stale_git_marker_listed_as_plain_folder(
    tmp_path: Path, marker: str | None, files: dict[str, str], inner: str, expected: list[str]
) -> None:
    """
    Arrange: a directory outside git whose parent has an empty .git directory or a broken .git file.
    Act: survey the directory.
    Assert: the directory is listed as a plain directory, with its .gitignore applied.
    """
    database, repo = create_location(tmp_path, files)
    mark_stale(repo, marker)
    assert survey_entries(database, repo / inner) == expected


@pytest.mark.parametrize("marker", ["gitdir: /missing\n", "junk\n", "gitdir: \n"])
@pytest.mark.parametrize(
    ("files", "inner"),
    [
        pytest.param({"a.py": "a", "sub/b.py": "b"}, "sub", id="child"),
        pytest.param({"x/y/c.md": "c"}, "x/y", id="deep"),
    ],
)
def test_broken_git_file_inside_repository_refused(
    tmp_path: Path, marker: str, files: dict[str, str], inner: str
) -> None:
    """
    Arrange: a git repository with a subdirectory that holds a broken .git file.
    Act: survey the subdirectory.
    Assert: the survey raises GitRefused with git's own output, and nothing is recorded.
    """
    database, repo = create_location(tmp_path, files)
    track_files(repo, list(files))
    mark_stale(repo / inner, marker)
    with pytest.raises(GitRefused) as refused:
        survey_location(database, str(repo / inner))
    assert refused.value.output == read_git_error(repo / inner)
    assert len(call_store(open_store(database), log.list_changes)) == len(Start)


@pytest.mark.parametrize("name", ["bare.git", "store"])
@pytest.mark.parametrize("inner", [".", "refs", "objects/info"])
def test_bare_repository_refused(tmp_path: Path, name: str, inner: str) -> None:
    """
    Arrange: a bare git repository.
    Act: survey the repository or a directory inside it.
    Assert: the survey raises GitRefused with git's own output, and nothing is recorded.
    """
    database, _ = create_location(tmp_path, {})
    bare = tmp_path / name
    bare.mkdir()
    run_git(bare, "init", "-q", "--bare")
    with pytest.raises(GitRefused) as refused:
        survey_location(database, str(bare / inner))
    assert refused.value.output == read_git_error(bare / inner)
    assert len(call_store(open_store(database), log.list_changes)) == len(Start)


@pytest.mark.parametrize(
    ("files", "mount", "inner", "expected"),
    [
        pytest.param({".gitignore": "*.log\n", "v/a.py": "a", "v/b.log": "b"}, "v", "v", ["a.py", "b.log"], id="mount"),
        pytest.param({".gitignore": "*.log\n", "v/w/c.log": "c"}, "v", "v/w", ["c.log"], id="below-the-mount"),
    ],
)
def test_mount_inside_repository_listed_as_plain_folder(
    tmp_path: Path, files: dict[str, str], mount: str, inner: str, expected: list[str]
) -> None:
    """
    Arrange: a git repository whose .gitignore matches a file in a subdirectory, and a stat that reports
    another device for that subdirectory and all below it.
    Act: list the subdirectory or a directory below it.
    Assert: the repository's .gitignore does not apply, because the listing is that of a plain directory.
    """
    _, repo = create_location(tmp_path, files)
    track_files(repo, list(files))

    def report_mount(folder: Path) -> os.stat_result:
        mode, inode, device, *rest = folder.stat()
        return os.stat_result((mode, inode, device + folder.is_relative_to(repo / mount), *rest))

    assert find_listing(repo / inner, report_mount).files == set(expected)


@pytest.mark.parametrize(
    ("files", "ignored", "worktree", "expected"),
    [
        pytest.param({".gitignore": "*.log\n", "a.py": "a"}, {"b.log": "b"}, "linked", [".gitignore", "a.py", "b.log"]),
        pytest.param(
            {".gitignore": "out/\n", "s/c.md": "c"},
            {"out/d.o": "d"},
            "deep/linked",
            [".gitignore", "out/d.o", "s/c.md"],
        ),
    ],
    ids=["file-ignored", "folder-ignored"],
)
def test_linked_worktree_lists_as_repository(
    tmp_path: Path, files: dict[str, str], ignored: dict[str, str], worktree: str, expected: list[str]
) -> None:
    """
    Arrange: a linked worktree of a git repository, which has a .git file, with an ignored file that is tracked.
    Act: survey the worktree.
    Assert: the tracked files are listed, the ignored one included.
    """
    database, repo = create_location(tmp_path, files)
    commit_files(track_files(write_files(repo, ignored), [*files, *ignored]))
    run_git(repo, "worktree", "add", "-q", str(tmp_path / worktree))
    assert survey_entries(database, tmp_path / worktree) == expected


@pytest.mark.parametrize(
    ("files", "other_files", "expected"),
    [
        pytest.param({"a.py": "a"}, {"o.py": "o"}, ["a.py"], id="disjoint"),
        pytest.param({"a.py": "a", "b.md": "b"}, {"a.py": "o"}, ["a.py", "b.md"], id="shared-name"),
    ],
)
@pytest.mark.parametrize(
    "variables",
    [
        {"GIT_DIR": ".git", "GIT_WORK_TREE": ".", "GIT_INDEX_FILE": ".git/index"},
        {"GIT_DIR": ".git"},
        {"GIT_WORK_TREE": "."},
    ],
    ids=["all", "git-dir", "work-tree"],
)
def test_inherited_git_variables_ignored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    files: dict[str, str],
    other_files: dict[str, str],
    expected: list[str],
    variables: dict[str, str],
) -> None:
    """
    Arrange: some or all of GIT_DIR, GIT_WORK_TREE and GIT_INDEX_FILE in the environment, pointing at another
    repository.
    Act: survey a directory.
    Assert: the listing comes from the surveyed directory, not from the other repository.
    """
    database, repo = create_location(tmp_path, files)
    other = track_files(write_files(tmp_path / next(iter(other_files)), other_files), list(other_files))
    for variable, below in variables.items():
        monkeypatch.setenv(variable, str(other / below))
    assert survey_entries(database, repo) == expected


@pytest.mark.parametrize("prepare", [initialize_repository, Path], ids=["repository", "folder"])
@pytest.mark.parametrize(
    "machine",
    [
        {".gitconfig": "[core]\n\texcludesFile = ~/global-ignore\n", "global-ignore": "*.py\n"},
        {".config/git/ignore": "*.py\n"},
    ],
    ids=["core-excludesfile", "xdg-ignore"],
)
@pytest.mark.parametrize(
    ("files", "expected", "home_name", "environment"),
    [
        pytest.param({"a.py": "a", "b.md": "b"}, ["a.py", "b.md"], "home", {"HOME": "", "XDG_CONFIG_HOME": ".config"}),
        pytest.param({"src/m.py": "m"}, ["src/m.py"], "user", {"HOME": "", "XDG_CONFIG_HOME": ".config"}),
    ],
)
def test_machine_git_config_ignored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    prepare: Callable[[Path], Path],
    machine: dict[str, str],
    files: dict[str, str],
    expected: list[str],
    home_name: str,
    environment: dict[str, str],
) -> None:
    """
    Arrange: a global git excludes file in the user's home or XDG config that ignores Python files, for a repository
    and for a plain directory.
    Act: survey the location.
    Assert: the global excludes do not apply, and the Python files are listed.
    """
    database, repo = create_location(tmp_path, files)
    prepare(repo)
    home = write_files(tmp_path / home_name, machine)
    for variable, below in environment.items():
        monkeypatch.setenv(variable, str(home / below))
    assert survey_entries(database, repo) == expected


@pytest.mark.parametrize(
    ("files", "excluded", "expected"),
    [
        pytest.param({".gitignore": "*.tmp\n", "a.py": "a", "b.tmp": "b"}, "a.py\n", [".gitignore", "a.py"], id="name"),
        pytest.param({"docs/x.md": "x", "y.md": "y"}, "*.md\n", ["docs/x.md", "y.md"], id="pattern"),
    ],
)
def test_clone_private_exclude_ignored(
    tmp_path: Path, files: dict[str, str], excluded: str, expected: list[str]
) -> None:
    """
    Arrange: a git repository whose .git/info/exclude ignores files by name or by pattern.
    Act: survey the repository.
    Assert: the file is listed, because only .gitignore files in the source decide ignores.
    """
    database, repo = create_location(tmp_path, files)
    initialize_repository(repo)
    (repo / get_exclude_file()).write_text(excluded)
    assert survey_entries(database, repo) == expected


@pytest.mark.skipif(os.geteuid() != 0, reason="changing a folder's owner needs root")
@pytest.mark.parametrize(
    ("files", "tracked", "owner", "inner", "expected", "expected_inner"),
    [
        pytest.param(
            {".gitignore": "*.log\n", "kept.log": "k", "run.log": "r", "sub/a.py": "a"},
            [".gitignore", "kept.log"],
            "nobody",
            "sub",
            [".gitignore", "kept.log", "sub/a.py"],
            ["a.py"],
            id="tracked-ignored",
        ),
        pytest.param(
            {"lib/x.py": "x", "lib/y.md": "y"},
            ["lib/x.py"],
            "nobody",
            "lib",
            ["lib/x.py", "lib/y.md"],
            ["x.py", "y.md"],
            id="untracked",
        ),
    ],
)
def test_location_owned_by_another_user_is_trusted(
    tmp_path: Path,
    files: dict[str, str],
    tracked: list[str],
    owner: str,
    inner: str,
    expected: list[str],
    expected_inner: list[str],
) -> None:
    """
    Arrange: a git repository owned by another user.
    Act: survey the repository and one of its subdirectories.
    Assert: git lists both without refusing the ownership, with the repository's ignores applied.
    """
    database, repo = create_location(tmp_path, files)
    track_files(repo, tracked)
    for path in [repo, *repo.rglob("*")]:
        shutil.chown(path, owner)
    assert survey_entries(database, repo) == expected
    assert survey_entries(tmp_path / inner, repo / inner) == expected_inner


@pytest.mark.parametrize(
    ("files", "version", "message"),
    [
        pytest.param({"a.py": "a"}, "99", "git ended with exit code 128", id="far-future"),
        pytest.param({"a.py": "a", "b/c.md": "c"}, "2", "git ended with exit code 128", id="next"),
    ],
)
def test_refused_repository_fails_without_fallback(
    tmp_path: Path, files: dict[str, str], version: str, message: str
) -> None:
    """
    Arrange: a git repository with a repository format version that git refuses.
    Act: survey the repository.
    Assert: the survey raises GitRefused, and nothing is recorded.
    """
    database, repo = create_location(tmp_path, files)
    track_files(repo, list(files))
    set_format_version(repo, version)
    with pytest.raises(GitRefused) as refused:
        survey_location(database, str(repo))
    assert message in describe_error(refused.value)
    assert len(call_store(open_store(database), log.list_changes)) == len(Start)


@pytest.mark.parametrize(
    ("files", "message", "variable", "value"),
    [
        pytest.param({"a.py": "a"}, "not installed", "PATH", "", id="empty-path"),
        pytest.param({"a.py": "a"}, "not installed", "PATH", "/nonexistent", id="no-git-on-path"),
    ],
)
def test_missing_git_fails_in_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], message: str, variable: str, value: str
) -> None:
    """
    Arrange: a git repository and a PATH where git cannot be found.
    Act: survey the repository.
    Assert: the survey raises GitMissing, and its text says git is not installed.
    """
    database, repo = create_location(tmp_path, files)
    track_files(repo, list(files))
    monkeypatch.setenv(variable, value)
    with pytest.raises(GitMissing) as refused:
        survey_location(database, str(repo))
    assert message in describe_error(refused.value)


@pytest.mark.parametrize(
    ("files", "location"),
    [
        pytest.param({".gitignore": "a.py\n", "a.py": "a"}, "a.py", id="ignored-file"),
        pytest.param({"d/notes.md": "n"}, "d/notes.md", id="nested-file"),
    ],
)
def test_location_may_be_a_file(tmp_path: Path, files: dict[str, str], location: str) -> None:
    """
    Arrange: a location that is a regular file, in some cases one that a .gitignore next to it would exclude.
    Act: survey the file.
    Assert: the listing is the file itself as entry ".", it has no reason yet, and no ignore rule applies.
    """
    database, repo = create_location(tmp_path, files)

    [row] = survey_location(database, str(repo / location)).result

    assert row == Row(entry=Path(location).relative_to(location).as_posix())


@pytest.mark.parametrize(
    ("files", "location", "reason"),
    [
        pytest.param({".gitignore": "a.py\n", "a.py": "a"}, "a.py", Reason.SOURCE, id="ignored-file"),
        pytest.param({"d/notes.md": "n"}, "d/notes.md", Reason.DOC, id="nested-file"),
    ],
)
def test_a_file_as_the_location_can_be_tagged(
    tmp_path: Path, files: dict[str, str], location: str, reason: Reason
) -> None:
    """
    Arrange: a surveyed location that is a regular file.
    Act: tag the entry of the survey.
    Assert: the call reports done, and the file has its reason.
    """
    database, repo = create_location(tmp_path, files)
    [row] = survey_location(database, str(repo / location)).result

    checked = run_tool(database, tag_inventory, str(repo / location), [Tag(entry=row.entry, reason=reason)])

    assert checked.done
    assert read_inventory(database, repo / location) == [Row(entry=row.entry, reason=reason)]


@pytest.mark.parametrize(("files", "missing"), [pytest.param({"a.py": "a"}, "gone"), pytest.param({}, "a/b")])
def test_missing_location_refused(tmp_path: Path, files: dict[str, str], missing: str) -> None:
    """
    Arrange: a location that does not exist.
    Act: survey it.
    Assert: the survey raises FileNotFoundError, and nothing is recorded.
    """
    database, repo = create_location(tmp_path, files)
    with pytest.raises(FileNotFoundError):
        survey_location(database, str(repo / missing))
    assert len(call_store(open_store(database), log.list_changes)) == len(Start)


@pytest.mark.parametrize(
    "reasons",
    [
        pytest.param({"a.py": Reason.SOURCE, "b.md": Reason.DOC}, id="two"),
        pytest.param({reason.value: reason for reason in Reason}, id="every-reason"),
    ],
)
def test_whole_reply_stores_every_reason(tmp_path: Path, reasons: dict[str, Reason]) -> None:
    """
    Arrange: a surveyed directory.
    Act: tag every file in one call.
    Assert: the call reports done, the source records its location, and each file has its reason.
    """
    database, repo = create_location(tmp_path, build_contents(reasons))
    survey_location(database, str(repo))

    checked = run_tool(database, tag_inventory, str(repo), build_tags(reasons))

    assert checked == Checked(done=True, missing=[], extra=[], repeated=[], unopened=[])
    store = open_store(database)
    source = call_store(store, find_source, repo.resolve())
    assert source is not None
    assert StringValue(value=repo.resolve().as_uri()) in [
        each.value for each in call_store(store, list_statements, source) if each.property == Start.LOCATION
    ]
    assert read_inventory(database, repo) == sorted(build_rows(dict(reasons)), key=lambda row: row.entry)


def parametrize_two_replies() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("first", "rest"),
        [
            pytest.param({"a.py": Reason.SOURCE}, {"b.md": Reason.DOC, "c.csv": Reason.DATA}, id="one-then-two"),
            pytest.param({"a.py": Reason.SOURCE, "b.md": Reason.DOC}, {"c.csv": Reason.DATA}, id="two-then-one"),
        ],
    )


@parametrize_two_replies()
def test_a_partial_reply_names_the_missing_files(
    tmp_path: Path, first: dict[str, Reason], rest: dict[str, Reason]
) -> None:
    """
    Arrange: a surveyed directory.
    Act: tag some files.
    Assert: the call names the untagged files as missing.
    """
    database, repo = create_location(tmp_path, build_contents([*first, *rest]))
    survey_location(database, str(repo))

    checked = run_tool(database, tag_inventory, str(repo), build_tags(first))

    assert checked == Checked(done=False, missing=sorted(rest), extra=[], repeated=[], unopened=[])


@parametrize_two_replies()
def test_a_second_reply_with_the_missing_files_completes_the_inventory(
    tmp_path: Path, first: dict[str, Reason], rest: dict[str, Reason]
) -> None:
    """
    Arrange: a surveyed directory with some files tagged.
    Act: tag the rest.
    Assert: the call reports done, and every file has its reason.
    """
    database, repo = create_location(tmp_path, build_contents([*first, *rest]))
    survey_location(database, str(repo))
    run_tool(database, tag_inventory, str(repo), build_tags(first))

    checked = run_tool(database, tag_inventory, str(repo), build_tags(rest))

    assert checked == Checked(done=True, missing=[], extra=[], repeated=[], unopened=[])
    assert read_inventory(database, repo) == sorted(build_rows({**first, **rest}), key=lambda row: row.entry)


@pytest.mark.parametrize(
    ("listed", "ghosts"),
    [
        pytest.param({"a.py": Reason.SOURCE}, {"ghost.py": Reason.SOURCE}, id="unknown-file"),
        pytest.param({"a/b.py": Reason.SOURCE}, {"a": Reason.SOURCE}, id="directory"),
    ],
)
def test_extra_named_and_not_stored(tmp_path: Path, listed: dict[str, Reason], ghosts: dict[str, Reason]) -> None:
    """
    Arrange: a surveyed directory.
    Act: tag every listed file and an entry that is not a listed file.
    Assert: the unknown entry is named as extra and is not stored.
    """
    database, repo = create_location(tmp_path, build_contents(listed))
    survey_location(database, str(repo))
    checked = run_tool(database, tag_inventory, str(repo), build_tags({**listed, **ghosts}))
    assert checked == Checked(done=True, missing=[], extra=sorted(ghosts), repeated=[], unopened=[])
    assert read_inventory(database, repo) == build_rows(dict(listed))


@pytest.mark.parametrize(
    ("earlier", "again", "rest"),
    [
        pytest.param({"a.py": Reason.SOURCE}, {"a.py": Reason.DOC}, {"b.py": Reason.SOURCE}, id="one"),
        pytest.param(
            {"a.py": Reason.SOURCE, "c.md": Reason.DOC},
            {"a.py": Reason.SOURCE, "c.md": Reason.DATA},
            {"b.py": Reason.SOURCE},
            id="two-same-and-different-reason",
        ),
    ],
)
def test_already_filled_row_is_extra(
    tmp_path: Path, earlier: dict[str, Reason], again: dict[str, Reason], rest: dict[str, Reason]
) -> None:
    """
    Arrange: a surveyed directory where some files are already tagged.
    Act: tag those files again with a different reason, together with the untagged files.
    Assert: the tagged files are named as extra and keep their first reason.
    """
    database, repo = create_location(tmp_path, build_contents([*earlier, *rest]))
    survey_location(database, str(repo))
    run_tool(database, tag_inventory, str(repo), build_tags(earlier))
    checked = run_tool(database, tag_inventory, str(repo), [*build_tags(again), *build_tags(rest)])
    assert checked == Checked(done=True, missing=[], extra=sorted(again), repeated=[], unopened=[])
    assert read_inventory(database, repo) == sorted(build_rows({**earlier, **rest}), key=lambda row: row.entry)


@pytest.mark.parametrize(
    ("repeated", "rest"),
    [
        pytest.param(
            [Tag(entry="a.py", reason=Reason.SOURCE), Tag(entry="a.py", reason=Reason.TEST_DATA)],
            {"b.py": Reason.SOURCE},
            id="different-reasons",
        ),
        pytest.param(
            [Tag(entry="a.py", reason=Reason.SOURCE), Tag(entry="a.py", reason=Reason.SOURCE)],
            {"b.py": Reason.SOURCE},
            id="same-reason",
        ),
    ],
)
def test_repeated_entry_not_stored_and_asked_again(
    tmp_path: Path, repeated: list[Tag], rest: dict[str, Reason]
) -> None:
    """
    Arrange: a surveyed directory.
    Act: tag one file twice in the same call, together with the other files.
    Assert: the repeated file is named as repeated and as missing, and no reason is stored for it.
    """
    entry = repeated[0].entry
    database, repo = create_location(tmp_path, build_contents([entry, *rest]))
    survey_location(database, str(repo))
    checked = run_tool(database, tag_inventory, str(repo), [*repeated, *build_tags(rest)])
    assert checked == Checked(done=False, missing=[entry], extra=[], repeated=[entry], unopened=[])
    assert read_inventory(database, repo) == sorted(build_rows({entry: None, **rest}), key=lambda row: row.entry)


@pytest.mark.parametrize(
    ("first", "second", "other"),
    [
        pytest.param({"a.py": Reason.SOURCE}, {"b.md": Reason.DOC}, "other", id="different-files"),
        pytest.param({"same.py": Reason.SOURCE}, {"same.py": Reason.TEST_DATA}, "repo2", id="same-path"),
    ],
)
def test_locations_sit_side_by_side(
    tmp_path: Path, first: dict[str, Reason], second: dict[str, Reason], other: str
) -> None:
    """
    Arrange: one database and two directories.
    Act: survey and tag each directory.
    Assert: each inventory holds only its own files and reasons.
    """
    database, one = create_location(tmp_path, build_contents(first))
    two = write_files(tmp_path / other, build_contents(second))
    for location, reasons in ((one, first), (two, second)):
        survey_location(database, str(location))
        run_tool(database, tag_inventory, str(location), build_tags(reasons))
    assert read_inventory(database, one) == build_rows(dict(first))
    assert read_inventory(database, two) == build_rows(dict(second))


def read_labels(database: Path) -> dict[str, str]:
    store = open_store(database)
    return {
        entity: label
        for entity in call_store(store, list_entities)
        if (label := call_store(store, read_label, entity)) is not None
    }


def parametrize_second_surveys() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("reasons", "added", "spelling"),
        [
            pytest.param({"a.py": Reason.SOURCE}, {"b.py": Reason.DOC}, ".", id="dot"),
            pytest.param({"a.py": Reason.SOURCE}, {"c/d.py": Reason.DATA}, "c/..", id="new-folder"),
            pytest.param({"c/a.py": Reason.SOURCE}, {"c/d/e.py": Reason.DATA}, "c/..", id="new-folder-in-old-folder"),
            pytest.param({"a.py": Reason.SOURCE, "b.py": Reason.DOC}, {}, ".", id="nothing-new"),
        ],
    )


def create_grown_location(folder: Path, reasons: dict[str, Reason], added: dict[str, Reason]) -> tuple[Path, Path]:
    database, repo = create_location(folder, build_contents(reasons))
    survey_location(database, str(repo))
    run_tool(database, tag_inventory, str(repo), build_tags(reasons))
    write_files(repo, build_contents(added))
    return database, repo


@parametrize_second_surveys()
def test_second_survey_lists_new_files_and_keeps_tags(
    tmp_path: Path, reasons: dict[str, Reason], added: dict[str, Reason], spelling: str
) -> None:
    """
    Arrange: a surveyed and tagged directory that then gets new files.
    Act: survey the same location again under a different spelling of its path.
    Assert: the listing is the new files. The earlier files keep their reasons.
    """
    database, repo = create_grown_location(tmp_path, reasons, added)

    listed = survey_location(database, str(repo / spelling)).result

    assert listed == build_rows(dict.fromkeys(added))
    assert read_inventory(database, repo) == sorted(
        build_rows({**reasons, **dict.fromkeys(added)}), key=lambda row: row.entry
    )


@parametrize_second_surveys()
def test_tags_for_the_new_files_of_a_second_survey_complete_the_inventory(
    tmp_path: Path, reasons: dict[str, Reason], added: dict[str, Reason], spelling: str
) -> None:
    """
    Arrange: a tagged directory that got new files and was surveyed again under a different spelling of its path.
    Act: tag the new files.
    Assert: the call reports done.
    """
    database, repo = create_grown_location(tmp_path, reasons, added)
    survey_location(database, str(repo / spelling))

    checked = run_tool(database, tag_inventory, str(repo), build_tags(added))

    assert checked == Checked(done=True, missing=[], extra=[], repeated=[], unopened=[])


@pytest.mark.parametrize(
    ("files", "tagged"),
    [pytest.param({"a.py": "a", "b/c.md": "c", "d.csv": "d"}, {"b/c.md": Reason.DOC}, id="one-of-three")],
)
def test_second_survey_lists_files_still_without_a_reason(
    tmp_path: Path, files: dict[str, str], tagged: dict[str, Reason]
) -> None:
    """
    Arrange: a surveyed directory where some files have a reason.
    Act: survey it again.
    Assert: the listing is the files that inventory_tag still asks for.
    """
    database, repo = create_location(tmp_path, files)
    survey_location(database, str(repo))
    checked = run_tool(database, tag_inventory, str(repo), build_tags(tagged))

    listed = survey_entries(database, repo)

    assert listed == checked.missing


@pytest.mark.parametrize(
    ("files", "added", "paths"),
    [
        pytest.param({"a.py": "a"}, {}, [], id="nothing-new"),
        pytest.param({"a.py": "a", "b/c.md": "c"}, {"b/d.md": "d"}, ["b/d.md"], id="file-in-old-folder"),
        pytest.param({"a.py": "a"}, {"e/f/g.md": "g"}, ["e", "e/f", "e/f/g.md"], id="new-folders"),
    ],
)
def test_second_survey_keeps_ids_and_adds_one_entity_per_new_path(
    tmp_path: Path, files: dict[str, str], added: dict[str, str], paths: list[str]
) -> None:
    """
    Arrange: a surveyed directory that then gets new files.
    Act: survey it again.
    Assert: every earlier entity keeps its id and path, and each new file and folder has one new entity.
    """
    database, repo = create_location(tmp_path, files)
    survey_location(database, str(repo))
    before = read_labels(database)
    write_files(repo, added)

    survey_location(database, str(repo))

    after = read_labels(database)
    assert {entity: after.get(entity) for entity in before} == before
    assert sorted(label for entity, label in after.items() if entity not in before) == [
        str(repo.resolve() / path) for path in paths
    ]


@pytest.mark.parametrize(
    "raw",
    [
        {"entry": "a.py", "reason": "maybe"},
        {"entry": "a.py"},
        {"entry": "a.py", "reason": "source", "keep": False},
        {"reason": "source"},
    ],
    ids=["off-enum", "no-reason", "extra-field", "no-entry"],
)
def test_tag_shape_is_closed(raw: dict[str, JsonValue]) -> None:
    """
    Arrange: a tag with an unknown reason, a missing field or an extra field.
    Act: validate it as a Tag.
    Assert: the validation fails.
    """
    with pytest.raises(ValidationError):
        Tag.model_validate(raw)


@pytest.mark.parametrize(
    "expected", [["source", "doc", "config", "data", "generated", "vendored", "test-data", "unknown"]]
)
def test_reason_enum(expected: list[str]) -> None:
    """
    Arrange: the Reason enum.
    Act: read its values.
    Assert: they are the reason list of the inventory contract, in its order.
    """
    assert [reason.value for reason in Reason] == expected


async def read_tool_schemas() -> dict[str, dict[str, JsonValue]]:
    async with Client(build_environment_server()) as client:
        return {tool.name: tool.input_schema for tool in await client.list_tools()}


@pytest.mark.parametrize(
    ("tools", "tag_tool", "closed", "enum"),
    [
        pytest.param(
            {
                "inventory_list",
                "inventory_tag",
                "lease_range",
                "mark",
                "resolve",
                "commit",
                "revise",
                "status",
                "get_entities",
                "search_entities",
                "get_mentions",
                "merge_entities",
                "edit_entity",
            },
            "inventory_tag",
            '"additionalProperties": false',
            '"enum": ',
        )
    ],
)
def test_tool_schema_static_and_closed(tools: set[str], tag_tool: str, closed: str, enum: str) -> None:
    """
    Arrange: the data-atlas MCP server.
    Act: list its tool schemas.
    Assert: the server serves only the inventory, range and entity tools, and the tag schema has the fixed reason list
    and refuses extra fields.
    """
    schemas = asyncio.run(read_tool_schemas())
    tagged = json.dumps(schemas[tag_tool])
    assert f"{enum}{json.dumps([reason.value for reason in Reason])}" in tagged
    assert closed in tagged
    assert set(schemas) == tools


async def run_round_trip(
    repo: Path, bad: list[dict[str, str]], good: list[dict[str, str]]
) -> tuple[JsonValue, bool, JsonValue]:
    async with Client(build_environment_server()) as client:
        form = await client.call_tool("inventory_list", {"location": str(repo)})
        refused = await client.call_tool("inventory_tag", {"location": str(repo), "tags": bad}, raise_on_error=False)
        checked = await client.call_tool("inventory_tag", {"location": str(repo), "tags": good})
        return form.structured_content, refused.is_error, checked.structured_content


@pytest.mark.parametrize(
    ("entry", "bad_reason", "reason", "form_key"),
    [pytest.param("a.py", "maybe", Reason.SOURCE, "result"), pytest.param("docs/b.md", "SOURCE", Reason.DOC, "result")],
)
def test_tools_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str, bad_reason: str, reason: Reason, form_key: str
) -> None:
    """
    Arrange: a directory with one file, the database setting and the MCP server.
    Act: list it, send a tag with an unknown reason, then send a valid tag, through an MCP client.
    Assert: the list returns the file, the unknown reason is an error, the valid tag returns done, and the reason is
    stored.
    """
    database, repo = create_location(tmp_path, build_contents([entry]))
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    good = Tag(entry=entry, reason=reason).model_dump(mode="json")
    form, refused, checked = asyncio.run(run_round_trip(repo, [dict(good, reason=bad_reason)], [good]))
    assert form == {form_key: [trim_value(Row(entry=entry).model_dump(mode="json"))]}
    assert refused
    assert checked == trim_value(Checked(done=True, missing=[], extra=[], repeated=[], unopened=[]).model_dump())
    assert read_inventory(database, repo) == [Row(entry=entry, reason=reason)]


def tag_one(database: Path, repo: Path, entry: str, reason: Reason) -> Checked:
    return run_tool(database, tag_inventory, str(repo), [Tag(entry=entry, reason=reason)])


@pytest.mark.parametrize("pool", [ThreadPoolExecutor, ProcessPoolExecutor])
@pytest.mark.parametrize(
    ("count", "workers", "reason", "pattern"),
    [
        pytest.param(24, 8, Reason.SOURCE, "f{:04}.py", id="flat"),
        pytest.param(40, 4, Reason.DOC, "d{:03}/notes.md", id="one-file-per-directory"),
    ],
)
def test_parallel_tags_all_land(
    tmp_path: Path,
    pool: type[ThreadPoolExecutor | ProcessPoolExecutor],
    count: int,
    workers: int,
    reason: Reason,
    pattern: str,
) -> None:
    """
    Arrange: a surveyed directory with many files.
    Act: tag each file in its own call, from parallel threads or processes.
    Assert: every file has its reason, so no write was lost.
    """
    names = [pattern.format(number) for number in range(count)]
    database, repo = create_location(tmp_path, build_contents(names))
    survey_location(database, str(repo))
    with pool(max_workers=workers) as running:
        list(running.map(tag_one, [database] * count, [repo] * count, names, [reason] * count))
    assert [row.reason for row in read_inventory(database, repo)] == [reason] * count


@pytest.mark.parametrize(
    ("earlier", "later", "failing_call"),
    [
        pytest.param({"a.py": Reason.SOURCE}, {"b.py": Reason.SOURCE, "c.py": Reason.DOC}, 2, id="second-of-two"),
        pytest.param({"a.py": Reason.SOURCE}, {"b.py": Reason.SOURCE}, 1, id="first-of-one"),
    ],
)
def test_interrupted_write_keeps_previous_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    earlier: dict[str, Reason],
    later: dict[str, Reason],
    failing_call: int,
) -> None:
    """
    Arrange: a surveyed directory with some files tagged, and labels that fail to be written after the statements of the
    same change.
    Act: tag the other files in one call.
    Assert: the call raises, and the inventory is the same as before the call.
    """
    database, repo = create_location(tmp_path, build_contents([*earlier, *later]))
    survey_location(database, str(repo))
    run_tool(database, tag_inventory, str(repo), build_tags(earlier))
    before = read_inventory(database, repo)
    calls: list[Change] = []
    original = terms.apply_term_change

    def fail_on_call(connection: Connection, change: Change) -> None:
        calls.append(change)
        if len(calls) == failing_call:
            raise OSError
        original(connection, change)

    monkeypatch.setattr(log, original.__name__, fail_on_call)
    with pytest.raises(OSError):
        run_tool(database, tag_inventory, str(repo), build_tags(later))
    monkeypatch.undo()
    assert read_inventory(database, repo) == before


@pytest.mark.parametrize(
    ("files", "database", "first", "expected"),
    [
        pytest.param({"a.py": "a", "b/c.md": "c"}, "atlas.sqlite3", "b", ["a.py", "b/c.md"], id="top"),
        pytest.param({"a.py": "a", "x/y/notes.md": "n"}, "x/y/data.db", "x", ["a.py", "x/y/notes.md"], id="nested"),
    ],
)
def test_database_inside_location_not_listed(
    tmp_path: Path, files: dict[str, str], database: str, first: str, expected: list[str]
) -> None:
    """
    Arrange: a directory that holds the database, written by a survey of one of its subdirectories.
    Act: survey the directory.
    Assert: the database and its SQLite side files are not listed. Every other file is.
    """
    _, repo = create_location(tmp_path, files)
    survey_entries(repo / database, repo / first)
    assert survey_entries(repo / database, repo) == expected


@pytest.mark.parametrize(
    ("files", "database", "suffix", "message"),
    [
        pytest.param({"a.py": "a"}, "atlas.sqlite3", "", "database", id="database"),
        pytest.param({"a.py": "a"}, "d/atlas.sqlite3", "-wal", "database", id="write-ahead-log"),
    ],
)
def test_location_that_is_the_database_refused(
    tmp_path: Path, files: dict[str, str], database: str, suffix: str, message: str
) -> None:
    """
    Arrange: a database that holds a survey, and a location that is the database file or one of its SQLite side files.
    Act: survey that location.
    Assert: the survey raises DatabaseLocation, and its text names the database.
    """
    _, repo = create_location(tmp_path, files)
    survey_entries(repo / database, repo)
    side = repo / f"{database}{suffix}"
    side.touch()
    with pytest.raises(DatabaseLocation) as refused:
        survey_location(repo / database, str(side))
    assert message in describe_error(refused.value)


@pytest.mark.parametrize(("name", "location"), [("atlas.sqlite3", "~no-such-user/repo")])
def test_a_tag_for_an_unknown_home_records_nothing(tmp_path: Path, name: str, location: str) -> None:
    """
    Arrange: a new database, and a location in the home of a user that does not exist.
    Act: tag the location.
    Assert: the call is refused, and nothing is recorded.
    """
    database = tmp_path / name
    open_store(database)

    with pytest.raises(UnknownHome):
        run_tool(database, tag_inventory, str(Path(location)), [])

    assert len(call_store(open_store(database), log.list_changes)) == len(Start)
