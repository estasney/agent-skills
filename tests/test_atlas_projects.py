import subprocess
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.projects import normalize_origin, project_of
from tests.conftest import ToolCaller


def git(directory: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(directory), *arguments], check=True, capture_output=True)


def repository(path: Path, origin: str | None = None) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "--quiet")
    if origin:
        git(path, "remote", "add", "origin", origin)
    return path


def test_locate_adds_the_project_once(call_tool: ToolCaller, data_dir: Path, tmp_path: Path) -> None:
    """
    Arrange: a project repository with a nested working directory.
    Act: locate from the nested directory, then from the top.
    Assert: both calls return one id, named by the project, and the database is in the data directory.
    """
    project = repository(tmp_path / "work" / "shop")
    nested = project / "src" / "jobs"
    nested.mkdir(parents=True)

    first = call_tool("atlas_locate", {"working_dir": str(nested)})
    second = call_tool("atlas_locate", {"working_dir": str(project)})

    assert first == second
    assert first.startswith("shop-")
    assert (data_dir / "atlas.sqlite").is_file()


@pytest.mark.parametrize(
    "origin",
    [
        "https://example.com/acme/shop.git",
        "https://user@Example.com:443/acme/shop/",
        "git@example.com:acme/shop.git",
        "ssh://git@example.com/acme/shop",
    ],
)
def test_origin_forms_normalize_to_host_and_path(origin: str) -> None:
    """
    Arrange: one remote written in several forms.
    Act: normalize it.
    Assert: each form gives host and path.
    """
    assert normalize_origin(origin) == "example.com/acme/shop"


def test_clones_of_one_repository_are_one_project(tmp_path: Path) -> None:
    """
    Arrange: two clones of one remote in different folders and forms, and a third repository with another remote.
    Act: find the project of each.
    Assert: the clones share one project, and the other repository gets its own.
    """
    first = repository(tmp_path / "a" / "shop", "https://example.com/acme/shop.git")
    second = repository(tmp_path / "b" / "shop", "git@example.com:acme/shop.git")
    other = repository(tmp_path / "c" / "shop", "https://example.com/other/shop.git")

    assert project_of(first) == project_of(second)
    assert project_of(first) != project_of(other)


def test_a_folder_outside_git_is_its_own_project(tmp_path: Path) -> None:
    """
    Arrange: two folders of one name outside any git repository.
    Act: find the project of each.
    Assert: each folder is its own project, named by the folder.
    """
    first = tmp_path / "a" / "notes"
    second = tmp_path / "b" / "notes"
    first.mkdir(parents=True)
    second.mkdir(parents=True)

    assert project_of(first).id.startswith("notes-")
    assert project_of(first) != project_of(second)


def test_a_folder_outside_git_is_one_project_each_time(tmp_path: Path) -> None:
    """
    Arrange: a folder outside any git repository, such as a home directory.
    Act: find its project twice.
    Assert: both give the same id.
    """
    home = tmp_path / "home" / "jane"
    home.mkdir(parents=True)

    assert project_of(home).id == project_of(home).id
