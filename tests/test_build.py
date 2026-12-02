import json
import re
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from skillbuild.build import build, check


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture
def built(repo_root: Path, tmp_path: Path) -> Path:
    build(repo_root, tmp_path)
    return tmp_path


def test_committed_output_is_current(repo_root: Path) -> None:
    """
    Arrange: the repository as committed.
    Act: rebuild into a temporary directory and compare.
    Assert: no generated file differs from the committed one.
    """
    stale = check(repo_root)

    assert stale == []


def test_copilot_skills_have_no_claude_variables(built: Path) -> None:
    """
    Arrange: a fresh build.
    Act: read every Copilot SKILL.md.
    Assert: none holds Claude Code variables, tool permissions, injected commands or argument placeholders.
    """
    skill_texts = [path.read_text() for path in (built / "plugins/copilot").rglob("SKILL.md")]

    assert skill_texts
    assert all(
        "${CLAUDE" not in text and "allowed-tools:" not in text and "!`" not in text and "$ARGUMENTS" not in text
        for text in skill_texts
    )


def test_claude_code_skills_keep_skill_dir_variable(built: Path) -> None:
    """
    Arrange: a fresh build.
    Act: read the Claude Code repo-tree SKILL.md.
    Assert: it calls its script through ${CLAUDE_SKILL_DIR}.
    """
    text = (built / "plugins/claude-code/agent-skills/skills/repo-tree/SKILL.md").read_text()

    assert '"${CLAUDE_SKILL_DIR}/scripts/parse_repo.py"' in text


@pytest.mark.parametrize(
    ("marketplace", "manifest"),
    [
        (".claude-plugin/marketplace.json", ".claude-plugin/plugin.json"),
        (".github/plugin/marketplace.json", ".github/plugin/plugin.json"),
    ],
)
def test_marketplace_points_at_built_plugin(built: Path, marketplace: str, manifest: str) -> None:
    """
    Arrange: a fresh build.
    Act: follow each marketplace entry's source.
    Assert: the source directory holds that harness's manifest with a matching name and version.
    """
    entry = json.loads((built / marketplace).read_text())["plugins"][0]

    plugin = json.loads((built / entry["source"] / manifest).read_text())

    assert (plugin["name"], plugin["version"]) == (entry["name"], entry["version"])


def test_unknown_skill_fails_the_build(repo_root: Path, tmp_path: Path) -> None:
    """
    Arrange: a copy of the catalog whose Copilot harness names a skill that does not exist.
    Act: build it.
    Assert: the build raises FileNotFoundError.
    """
    shutil.copytree(repo_root / "catalog", tmp_path / "catalog")
    harness = tmp_path / "catalog/harnesses/copilot.yaml"
    harness.write_text(harness.read_text().replace("skills:\n", "skills:\n  - no-such-skill\n"))

    with pytest.raises(FileNotFoundError, match="no-such-skill"):
        build(tmp_path, tmp_path)


@pytest.mark.parametrize(
    ("old", "new", "field"),
    [
        ("  skill_dir_note: ''\n", "", "skill_dir_note"),
        ("variables:\n", "variabels:\n", "variabels"),
    ],
)
def test_harness_file_must_match_schema(repo_root: Path, tmp_path: Path, old: str, new: str, field: str) -> None:
    """
    Arrange: a copy of the catalog whose Claude Code harness file drops a variable or misspells a key.
    Act: build it.
    Assert: validation fails and names the field.
    """
    shutil.copytree(repo_root / "catalog", tmp_path / "catalog")
    harness = tmp_path / "catalog/harnesses/claude-code.yaml"
    harness.write_text(harness.read_text().replace(old, new))

    with pytest.raises(ValidationError, match=field):
        build(tmp_path, tmp_path)


@pytest.mark.parametrize(
    ("plugin_dir", "hooks_key"),
    [("plugins/claude-code/agent-skills", "SessionStart"), ("plugins/copilot/agent-skills", "sessionStart")],
)
def test_each_plugin_gets_its_own_hooks_and_bundles(built: Path, plugin_dir: str, hooks_key: str) -> None:
    """
    Arrange: a fresh build.
    Act: read each plugin's hooks file and list its bundles.
    Assert: the hooks use that harness's event name, and the server environment is present.
    """
    hooks = json.loads((built / plugin_dir / "hooks/hooks.json").read_text())["hooks"]

    bundles = [(built / plugin_dir / "server" / "uv.lock").is_file()]

    assert list(hooks) == [hooks_key]
    assert all(bundles)


def test_copilot_skills_use_powershell(built: Path) -> None:
    """
    Arrange: a fresh build. Copilot runs on Windows with PowerShell.
    Act: read every Copilot SKILL.md.
    Assert: none holds a bash code fence, a heredoc, a `find` command, a mention of the Bash tool or a forward-slash path.
    """
    skill_texts = [path.read_text() for path in (built / "plugins/copilot").rglob("SKILL.md")]

    assert all(
        not any(marker in text for marker in ("```bash", "```sh\n", "<<'EOF'", "\nfind ", "Bash tool"))
        for text in skill_texts
    )


def test_copilot_skills_write_no_paths(built: Path) -> None:
    """
    Arrange: a fresh build. Code resolves paths for the platform, so skills must not spell them.
    Act: collect the PowerShell blocks and the inline code of every Copilot SKILL.md.
    Assert: none holds a home directory, an environment variable, a drive letter or a path separator.
    """
    code = [
        snippet
        for path in (built / "plugins/copilot").rglob("SKILL.md")
        for snippet in re.findall(r"```powershell\n(.*?)```|`([^`\n]+)`", path.read_text(), re.DOTALL)
    ]
    path_pattern = re.compile(r"~|\$HOME|\$env:|%\w+%|\b[A-Za-z]:\\|[\w.>}]/[\w.<]|[\w.>}]\\[\w.<]")

    assert code
    assert [snippet for snippet in code if path_pattern.search("".join(snippet))] == []
