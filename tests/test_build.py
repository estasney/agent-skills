import json
import re
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from skillbuild.build import build, check
from skillbuild.models import Harness, load_yaml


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
    text = (built / "plugins/claude-code/repo-tree/skills/repo-tree/SKILL.md").read_text()

    assert '"${CLAUDE_SKILL_DIR}/scripts/parse_repo.py"' in text


@pytest.mark.parametrize(
    ("marketplace", "manifest"),
    [
        (".claude-plugin/marketplace.json", ".claude-plugin/plugin.json"),
        (".github/plugin/marketplace.json", ".github/plugin/plugin.json"),
    ],
)
def test_marketplace_points_at_built_plugins(built: Path, marketplace: str, manifest: str) -> None:
    """
    Arrange: a fresh build.
    Act: follow each marketplace entry's source.
    Assert: every source directory holds that harness's manifest with a matching name and version.
    """
    entries = json.loads((built / marketplace).read_text())["plugins"]

    plugins = [json.loads((built / entry["source"] / manifest).read_text()) for entry in entries]

    assert len(entries) > 1
    assert [(plugin["name"], plugin["version"]) for plugin in plugins] == [
        (entry["name"], entry["version"]) for entry in entries
    ]


def test_unknown_skill_fails_the_build(repo_root: Path, tmp_path: Path) -> None:
    """
    Arrange: a copy of the catalog whose repo-tree plugin names a skill that does not exist.
    Act: build it.
    Assert: the build raises FileNotFoundError.
    """
    shutil.copytree(repo_root / "catalog", tmp_path / "catalog")
    plugin = tmp_path / "catalog/plugins/repo-tree.yaml"
    plugin.write_text(plugin.read_text().replace("skills:\n", "skills:\n  - no-such-skill\n"))

    with pytest.raises(FileNotFoundError, match="no-such-skill"):
        build(tmp_path, tmp_path)


@pytest.fixture
def catalog_with_agent(repo_root: Path, tmp_path: Path) -> Path:
    """A copy of the repository catalog whose repo-tree plugin ships one subagent that runs on the top tier."""
    shutil.copytree(repo_root / "catalog", tmp_path / "catalog")
    (tmp_path / "catalog/agents").mkdir(exist_ok=True)
    (tmp_path / "catalog/agents/probe.md.j2").write_text(
        "---\nname: probe\ndescription: Probe subagent.\nmodel: {{ models.top }}\n---\nRuns in {{ harness }}.\n"
    )
    plugin = tmp_path / "catalog/plugins/repo-tree.yaml"
    plugin.write_text(plugin.read_text() + "agents:\n  - probe\n")
    return tmp_path


@pytest.mark.parametrize("harness_name", ["claude-code", "copilot"])
def test_subagent_renders_with_harness_suffix_and_tier_model(catalog_with_agent: Path, harness_name: str) -> None:
    """
    Arrange: a catalog whose repo-tree plugin ships a subagent on the top tier.
    Act: build it and read the subagent file at the harness's directory and suffix.
    Assert: the file names the harness's top-tier model and the harness.
    """
    harness = load_yaml(Harness, catalog_with_agent / f"catalog/harnesses/{harness_name}.yaml")
    build(catalog_with_agent, catalog_with_agent)

    text = (
        catalog_with_agent
        / harness.plugins_dir
        / "repo-tree"
        / harness.agents.directory
        / f"probe{harness.agents.suffix}"
    ).read_text()

    assert f"model: {harness.agents.models.top}\n" in text
    assert f"Runs in {harness_name}." in text


def test_unknown_subagent_fails_the_build(catalog_with_agent: Path) -> None:
    """
    Arrange: a catalog whose repo-tree plugin names a subagent with no template.
    Act: build it.
    Assert: the build raises FileNotFoundError.
    """
    plugin = catalog_with_agent / "catalog/plugins/repo-tree.yaml"
    plugin.write_text(plugin.read_text().replace("  - probe\n", "  - no-such-agent\n"))

    with pytest.raises(FileNotFoundError, match="no-such-agent"):
        build(catalog_with_agent, catalog_with_agent)


@pytest.mark.parametrize(
    ("harness_name", "plugin", "agent", "tool"),
    [
        (
            "claude-code",
            "data-atlas",
            "atlas-worker",
            "mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_lease_range",
        ),
        ("copilot", "data-atlas", "atlas-worker", "agent-skills-data-atlas/atlas_lease_range"),
    ],
)
def test_plugin_subagent_is_written_with_suffix_mid_model_and_tools(
    repo_root: Path, built: Path, harness_name: str, plugin: str, agent: str, tool: str
) -> None:
    """
    Arrange: a fresh build of the repository catalog.
    Act: read the plugin's subagent file at the harness's directory and suffix.
    Assert: the file names the harness's mid-tier model and the harness's name for an atlas tool.
    """
    harness = load_yaml(Harness, repo_root / f"catalog/harnesses/{harness_name}.yaml")

    text = (
        built / harness.plugins_dir / plugin / harness.agents.directory / f"{agent}{harness.agents.suffix}"
    ).read_text()

    assert f"model: {harness.agents.models.mid}\n" in text
    assert tool in text


def test_unknown_plugin_fails_the_build(repo_root: Path, tmp_path: Path) -> None:
    """
    Arrange: a copy of the catalog whose Copilot harness names a plugin that does not exist.
    Act: build it.
    Assert: the build raises FileNotFoundError.
    """
    shutil.copytree(repo_root / "catalog", tmp_path / "catalog")
    harness = tmp_path / "catalog/harnesses/copilot.yaml"
    harness.write_text(harness.read_text().replace("plugins:\n", "plugins:\n  - no-such-plugin\n"))

    with pytest.raises(FileNotFoundError, match="no-such-plugin"):
        build(tmp_path, tmp_path)


def test_unknown_tool_group_fails_the_build(repo_root: Path, tmp_path: Path) -> None:
    """
    Arrange: a copy of the catalog whose handoff plugin names a tool group the server does not have.
    Act: build it.
    Assert: validation fails and names the field.
    """
    shutil.copytree(repo_root / "catalog", tmp_path / "catalog")
    plugin = tmp_path / "catalog/plugins/handoff.yaml"
    plugin.write_text(plugin.read_text().replace("- handoffs", "- no-such-group"))

    with pytest.raises(ValidationError, match="tool_groups"):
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
    ("plugin_dir", "manifest", "hooks_key", "tool_groups"),
    [
        ("plugins/claude-code/handoff", ".claude-plugin/plugin.json", "SessionStart", "handoffs"),
        ("plugins/copilot/lessons", ".github/plugin/plugin.json", "sessionStart", "vexicon"),
    ],
)
def test_server_plugin_bundles_server_hooks_and_its_tool_groups(
    built: Path, plugin_dir: str, manifest: str, hooks_key: str, tool_groups: str
) -> None:
    """
    Arrange: a fresh build.
    Act: read a server plugin's hooks file and manifest.
    Assert: the hooks use that harness's event name, the server is named after the plugin, and it starts with the
        plugin's tool groups.
    """
    hooks = json.loads((built / plugin_dir / "hooks/hooks.json").read_text())["hooks"]
    servers = json.loads((built / plugin_dir / manifest).read_text())["mcpServers"]

    assert list(hooks) == [hooks_key]
    assert (built / plugin_dir / "server" / "uv.lock").is_file()
    name = f"agent-skills-{plugin_dir.rsplit('/', maxsplit=1)[-1]}"
    assert list(servers) == [name]
    assert servers[name]["args"][-1] == f"--tool-groups={tool_groups}"


@pytest.mark.parametrize(
    ("plugin_dir", "manifest"),
    [
        ("plugins/claude-code/repo-tree", ".claude-plugin/plugin.json"),
        ("plugins/copilot/jb-db-parser", ".github/plugin/plugin.json"),
    ],
)
def test_plugin_without_server_has_no_server(built: Path, plugin_dir: str, manifest: str) -> None:
    """
    Arrange: a fresh build.
    Act: list a script-only plugin's top-level entries and read its manifest.
    Assert: it holds skills and a manifest only, with no MCP servers or hooks.
    """
    entries = sorted(path.name for path in (built / plugin_dir).iterdir())
    fields = json.loads((built / plugin_dir / manifest).read_text())

    assert entries == sorted(["skills", manifest.split("/", maxsplit=1)[0]])
    assert not {"mcpServers", "hooks"} & fields.keys()


def test_claude_code_tool_permissions_name_their_plugin(built: Path) -> None:
    """
    Arrange: a fresh build.
    Act: read the Claude Code handoff SKILL.md.
    Assert: its tool permission uses the handoff plugin's MCP tool prefix.
    """
    text = (built / "plugins/claude-code/handoff/skills/handoff/SKILL.md").read_text()

    assert "allowed-tools: mcp__plugin_handoff_agent-skills-handoff__save_handoff" in text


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


def test_claude_code_lessons_asks_for_settings_and_passes_them_to_the_server(built: Path) -> None:
    """
    Arrange: a fresh build.
    Act: read the Claude Code lessons manifest.
    Assert: userConfig holds each setting with the server's default, and the server env refers to each value.
    """
    manifest = json.loads((built / "plugins/claude-code/lessons/.claude-plugin/plugin.json").read_text())
    env = manifest["mcpServers"]["agent-skills-lessons"]["env"]

    assert {key: option["default"] for key, option in manifest["userConfig"].items()} == {
        "lessons_space": "lessons",
        "embedding_repo_id": "sentence-transformers/multi-qa-MiniLM-L6-cos-v1",
        "device": "auto",
        "vexicon": True,
    }
    assert manifest["userConfig"]["device"]["options"] == ["auto", "cpu", "cuda"]
    assert env["AGENT_SKILLS_USER_SETTINGS__LESSONS_SPACE"] == "${user_config.lessons_space}"


def test_copilot_lessons_has_no_user_config(built: Path) -> None:
    """
    Arrange: a fresh build.
    Act: read the Copilot lessons manifest.
    Assert: it declares no userConfig, and the server gets no user settings from the environment.
    """
    manifest = json.loads((built / "plugins/copilot/lessons/.github/plugin/plugin.json").read_text())
    env = manifest["mcpServers"]["agent-skills-lessons"]["env"]

    assert "userConfig" not in manifest
    assert not any(key.startswith("AGENT_SKILLS_USER_SETTINGS__") for key in env)


@pytest.mark.parametrize(
    ("addition", "message"),
    [
        ("user_settings:\n  - no_such_key\n", "unknown user settings: no_such_key"),
        ("user_settings:\n  - device\n", "user_settings needs server"),
    ],
)
def test_plugin_user_settings_must_be_server_settings(
    repo_root: Path, tmp_path: Path, addition: str, message: str
) -> None:
    """
    Arrange: a copy of the catalog whose repo-tree plugin, which has no server, names a user setting.
    Act: build it.
    Assert: the build fails and names the problem.
    """
    shutil.copytree(repo_root / "catalog", tmp_path / "catalog")
    plugin = tmp_path / "catalog/plugins/repo-tree.yaml"
    plugin.write_text(plugin.read_text() + addition)

    with pytest.raises(ValidationError, match=message):
        build(tmp_path, tmp_path / "out")


@pytest.mark.parametrize(("copy", "addition"), [("data-atlas/src/data_atlas/problems.py", "# edited by hand\n")])
def test_check_names_an_edited_copy_of_a_shared_file(repo_root: Path, tmp_path: Path, copy: str, addition: str) -> None:
    """
    Arrange: a built repository, and an edit to the build's copy of a file that two servers share.
    Act: check it.
    Assert: the copy is listed as out of date.
    """
    ignored = shutil.ignore_patterns(".venv", "__pycache__")
    for folder in ("catalog", "data-atlas"):
        shutil.copytree(repo_root / folder, tmp_path / folder, ignore=ignored)
    build(tmp_path, tmp_path)
    (tmp_path / copy).write_text((tmp_path / copy).read_text() + addition)

    stale = check(tmp_path)

    assert copy in stale
