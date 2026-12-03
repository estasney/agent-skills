import subprocess
from pathlib import Path

from agent_skills_mcp.atlas.projects import atlas_dir_of
from tests.conftest import ToolCaller


def git(directory: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(directory), *arguments], check=True, capture_output=True)


def repository(path: Path, origin: str | None = None) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "--quiet")
    if origin:
        git(path, "remote", "add", "origin", origin)
    return path


def test_locate_creates_the_atlas_of_the_project_once(call_tool: ToolCaller, data_dir: Path, tmp_path: Path) -> None:
    """
    Arrange: a project repository with a nested working directory.
    Act: locate the atlas from the nested directory twice.
    Assert: the first call creates a git repository under the data directory, named by the project, and the
    second call returns the same directory without the note that it is new.
    """
    project = repository(tmp_path / "work" / "shop")
    nested = project / "src" / "jobs"
    nested.mkdir(parents=True)

    first = call_tool("atlas_locate", {"working_dir": str(nested)})
    second = call_tool("atlas_locate", {"working_dir": str(project)})

    atlas = Path(first.removesuffix(" (new and empty)"))
    assert first.endswith(" (new and empty)")
    assert second == str(atlas)
    assert atlas.parent == data_dir / "atlases"
    assert atlas.name.startswith("shop-")
    assert (atlas / ".git").is_dir()


def test_clones_of_one_repository_share_an_atlas(tmp_path: Path) -> None:
    """
    Arrange: two clones of one remote in different folders, and a third repository with another remote.
    Act: pick the atlas directory of each.
    Assert: the clones share one directory, and the other repository gets its own.
    """
    first = repository(tmp_path / "a" / "shop", "https://example.com/acme/shop.git")
    second = repository(tmp_path / "b" / "shop", "https://example.com/acme/shop.git")
    other = repository(tmp_path / "c" / "shop", "https://example.com/other/shop.git")

    atlases = tmp_path / "atlases"

    assert atlas_dir_of(atlases, first) == atlas_dir_of(atlases, second)
    assert atlas_dir_of(atlases, first) != atlas_dir_of(atlases, other)


def test_a_folder_outside_git_is_its_own_project(tmp_path: Path) -> None:
    """
    Arrange: two folders of one name outside any git repository.
    Act: pick the atlas directory of each.
    Assert: each folder gets its own directory, named by the folder.
    """
    first = tmp_path / "a" / "notes"
    second = tmp_path / "b" / "notes"
    first.mkdir(parents=True)
    second.mkdir(parents=True)

    atlases = tmp_path / "atlases"

    assert atlas_dir_of(atlases, first).name.startswith("notes-")
    assert atlas_dir_of(atlases, first) != atlas_dir_of(atlases, second)
