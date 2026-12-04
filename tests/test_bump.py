import io
import shutil
import sys
from pathlib import Path

import pytest

from skillbuild.bump import Part, bump_plugin_file, bump_version, list_changed_plugins, main


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture
def plugins_dirs() -> list[Path]:
    return [Path("plugins/claude-code"), Path("plugins/copilot")]


def test_changed_paths_name_plugins_across_harnesses(plugins_dirs: list[Path]) -> None:
    """
    Arrange: changed paths in both harnesses' plugin folders.
    Act: list the changed plugins.
    Assert: each plugin is named once, in order.
    """
    paths = [
        "plugins/copilot/repo-tree/skills/repo-tree/SKILL.md",
        "plugins/claude-code/handoff/.claude-plugin/plugin.json",
        "plugins/claude-code/repo-tree/skills/repo-tree/SKILL.md",
    ]

    changed = list_changed_plugins(paths, plugins_dirs)

    assert changed == ["handoff", "repo-tree"]


def test_paths_outside_plugin_folders_are_ignored(plugins_dirs: list[Path]) -> None:
    """
    Arrange: changed paths in the catalog, the marketplace files, the workflows and directly in a plugins directory.
    Act: list the changed plugins.
    Assert: none is named.
    """
    paths = [
        "catalog/skills/repo-tree/SKILL.md.j2",
        "catalog/plugins/handoff.yaml",
        ".claude-plugin/marketplace.json",
        ".github/plugin/marketplace.json",
        ".github/workflows/build.yml",
        "plugins/claude-code/README.md",
    ]

    changed = list_changed_plugins(paths, plugins_dirs)

    assert changed == []


def test_shared_file_names_only_plugins_whose_built_copy_changed(plugins_dirs: list[Path]) -> None:
    """
    Arrange: a change to the shared server source and the server copies it changed in two of the plugins that bundle it.
    Act: list the changed plugins.
    Assert: only those two plugins are named.
    """
    paths = [
        "catalog/server/src/agent_skills_mcp/handoffs.py",
        "plugins/claude-code/handoff/server/src/agent_skills_mcp/handoffs.py",
        "plugins/copilot/lessons/server/src/agent_skills_mcp/handoffs.py",
    ]

    changed = list_changed_plugins(paths, plugins_dirs)

    assert changed == ["handoff", "lessons"]


def test_tool_group_folder_names_only_plugins_with_that_group(plugins_dirs: list[Path]) -> None:
    """
    Arrange: the atlas server folder and the atlas tools folder changed in three plugins, a shared server file changed in one, and one plugin
        turns the atlas group on.
    Act: list the changed plugins with each plugin's tool groups.
    Assert: the atlas plugin and the plugin with the shared file are named.
    """
    paths = [
        "plugins/claude-code/data-atlas/server/src/agent_skills_mcp/atlas/service.py",
        "plugins/claude-code/handoff/server/src/agent_skills_mcp/atlas/service.py",
        "plugins/copilot/lessons/server/src/agent_skills_mcp/atlas/migrations/versions/0001.py",
        "plugins/copilot/handoff/server/src/agent_skills_mcp/tools/atlas/track.py",
        "plugins/copilot/lessons/server/src/agent_skills_mcp/settings.py",
        "plugins/copilot/handoff/skills/atlas/SKILL.md",
    ]
    tool_groups = {
        "data-atlas": frozenset({"atlas"}),
        "handoff": frozenset({"handoffs"}),
        "lessons": frozenset({"vexicon"}),
    }

    changed = list_changed_plugins(paths, plugins_dirs, tool_groups)

    assert changed == ["data-atlas", "handoff", "lessons"]
    assert list_changed_plugins(paths[:4], plugins_dirs, tool_groups) == ["data-atlas"]


@pytest.mark.parametrize(
    ("part", "expected"),
    [("patch", "1.4.8"), ("minor", "1.5.0"), ("major", "2.0.0")],
)
def test_bump_raises_one_part_and_resets_the_rest(part: Part, expected: str) -> None:
    """
    Arrange: version 1.4.7.
    Act: bump one part.
    Assert: that part rises by one and the parts after it become zero.
    """
    bumped = bump_version("1.4.7", part)

    assert bumped == expected


def test_plugin_file_rewrite_keeps_every_other_line(repo_root: Path, tmp_path: Path) -> None:
    """
    Arrange: a copy of a plugin file with its schema comment.
    Act: bump its minor version.
    Assert: only the version line changed, and the old and new versions are returned.
    """
    path = tmp_path / "handoff.yaml"
    shutil.copy(repo_root / "catalog/plugins/handoff.yaml", path)
    before = path.read_text().splitlines()
    old = next(line for line in before if line.startswith("version: ")).removeprefix("version: ")

    versions = bump_plugin_file(path, "minor")

    after = path.read_text().splitlines()
    new = bump_version(old, "minor")
    assert versions == (old, new)
    assert after[0] == "# yaml-language-server: $schema=../schemas/plugin.schema.json"
    assert after == [f"version: {new}" if line == f"version: {old}" else line for line in before]


def test_command_prints_nothing_when_no_plugin_changed(
    repo_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    Arrange: changed paths outside every plugin folder on stdin.
    Act: run the command.
    Assert: it prints nothing and leaves the plugin files alone.
    """
    before = {path: path.read_text() for path in (repo_root / "catalog/plugins").glob("*.yaml")}
    monkeypatch.setattr(sys, "argv", ["skillbump", "patch", "--root", str(repo_root)])
    monkeypatch.setattr(sys, "stdin", io.StringIO("README.md\ncatalog/skills/repo-tree/SKILL.md.j2\n"))

    main()

    assert capsys.readouterr().out == ""
    assert {path: path.read_text() for path in before} == before


def test_command_bumps_changed_plugins(
    repo_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    Arrange: a copy of the catalog and changed paths in two plugin folders on stdin.
    Act: run the command with part minor.
    Assert: it prints one line per plugin with its old and new version.
    """
    shutil.copytree(repo_root / "catalog/plugins", tmp_path / "catalog/plugins")
    shutil.copytree(repo_root / "catalog/harnesses", tmp_path / "catalog/harnesses")
    versions = {
        name: next(
            line.removeprefix("version: ")
            for line in (tmp_path / f"catalog/plugins/{name}.yaml").read_text().splitlines()
            if line.startswith("version: ")
        )
        for name in ("handoff", "repo-tree")
    }
    monkeypatch.setattr(sys, "argv", ["skillbump", "minor", "--root", str(tmp_path)])
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            "plugins/copilot/repo-tree/skills/repo-tree/SKILL.md\nplugins/claude-code/handoff/hooks/hooks.json\n"
        ),
    )

    main()

    assert capsys.readouterr().out.splitlines() == [
        f"{name} {old} {bump_version(old, 'minor')}" for name, old in versions.items()
    ]
