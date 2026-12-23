import json
import re
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from skillbuild.build import build_catalog
from skillbuild.check import list_stale_files
from skillbuild.models import Harness, load_yaml


@pytest.fixture(name="repo_root")
def find_repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture(name="built")
def build_plugins(repo_root: Path, tmp_path: Path) -> Path:
    build_catalog(repo_root, tmp_path)
    return tmp_path


def test_committed_output_is_current(repo_root: Path) -> None:
    """
    Arrange: the repository as committed.
    Act: rebuild into a temporary directory and compare.
    Assert: no generated file differs from the committed one.
    """
    stale = list_stale_files(repo_root)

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
        build_catalog(tmp_path, tmp_path)


@pytest.fixture(name="catalog_with_agent")
def create_catalog_with_agent(repo_root: Path, tmp_path: Path) -> Path:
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
    build_catalog(catalog_with_agent, catalog_with_agent)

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
        build_catalog(catalog_with_agent, catalog_with_agent)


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
        build_catalog(tmp_path, tmp_path)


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
        build_catalog(tmp_path, tmp_path)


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
        build_catalog(tmp_path, tmp_path)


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
        ("user_settings:\n  - no_such_key\n", "No user setting is named no_such_key"),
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
        build_catalog(tmp_path, tmp_path / "out")


@pytest.fixture(name="copied_repo")
def copy_repo(repo_root: Path, tmp_path: Path) -> Path:
    for folder in ("catalog", "data-atlas"):
        shutil.copytree(repo_root / folder, tmp_path / folder, ignore=shutil.ignore_patterns(".venv", "__pycache__"))
    return tmp_path


@pytest.mark.parametrize(
    ("copy", "addition"),
    [
        pytest.param("data-atlas/src/data_atlas/problems.py", "# edited by hand\n", id="shared-file"),
        pytest.param("catalog/server/src/agent_skills_mcp/atlas/tool_names.json", "\n", id="tool-names"),
    ],
)
def test_check_names_an_edited_generated_source(copied_repo: Path, copy: str, addition: str) -> None:
    """
    Arrange: a built repository, and an edit to a file that the build writes next to the sources.
    Act: check it.
    Assert: the file is listed as out of date.
    """
    build_catalog(copied_repo, copied_repo)
    (copied_repo / copy).write_text((copied_repo / copy).read_text() + addition)

    stale = list_stale_files(copied_repo)

    assert copy in stale


@pytest.mark.parametrize("registry", ["data-atlas/src/data_atlas/tools.toml"])
@pytest.mark.parametrize("names", ["catalog/server/src/agent_skills_mcp/atlas/tool_names.json"])
@pytest.mark.parametrize(("addition", "added"), [('\n[tools.probe]\ndescription = "Probe."\n', "probe")])
def test_a_tool_added_to_the_registry_reaches_the_server(
    copied_repo: Path, registry: str, names: str, addition: str, added: str
) -> None:
    """
    Arrange: a repository whose tool registry has one more tool.
    Act: check it, then build it.
    Assert: the check lists the file of tool names, and the build adds the tool to it.
    """
    (copied_repo / registry).write_text((copied_repo / registry).read_text() + addition)

    stale = list_stale_files(copied_repo)
    build_catalog(copied_repo, copied_repo)

    assert names in stale
    assert added in json.loads((copied_repo / names).read_text())


@pytest.mark.parametrize("registry", ["data-atlas/src/data_atlas/tools.toml"])
@pytest.mark.parametrize(
    "addition",
    [
        pytest.param("\n[tools.probe]\n", id="no-description"),
        pytest.param('\n[tools.probe]\ndescription = ""\n', id="empty-description"),
        pytest.param('\n[tools.probe]\ndescription = "Probe."\nparameters.name = ""\n', id="empty-parameter"),
    ],
)
def test_a_tool_without_text_fails_the_build(copied_repo: Path, registry: str, addition: str) -> None:
    """
    Arrange: a tool registry with a tool or a parameter that has no text.
    Act: build it.
    Assert: validation fails and names the tool.
    """
    (copied_repo / registry).write_text((copied_repo / registry).read_text() + addition)

    with pytest.raises(ValidationError, match="probe"):
        build_catalog(copied_repo, copied_repo)


@pytest.mark.parametrize(
    ("template", "old", "new", "wrong"),
    [
        pytest.param(
            "agents/atlas-worker.md.j2", "}}atlas_mark\n", "}}atlas_marks\n", "names atlas_marks", id="subagent-header"
        ),
        pytest.param(
            "skills/data-atlas/SKILL.md.j2", "}}atlas_mark,", "}}atlas_marks,", "names atlas_marks", id="skill-header"
        ),
        pytest.param(
            "partials/atlas-loop.md.j2", "`atlas_mark`", "`atlas_marks`", "names atlas_marks", id="shared-text"
        ),
    ],
)
def test_a_tool_that_the_registry_does_not_have_fails_the_build(
    copied_repo: Path, template: str, old: str, new: str, wrong: str
) -> None:
    """
    Arrange: a skill or a subagent that names a tool which is not in the registry, in its header or in its text.
    Act: build it.
    Assert: the build fails and gives the name.
    """
    path = copied_repo / "catalog" / template
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))

    with pytest.raises(ValueError, match=wrong):
        build_catalog(copied_repo, copied_repo)


@pytest.mark.parametrize("harness", ["claude-code", "copilot"])
@pytest.mark.parametrize(("template", "text"), [("skills/data-atlas/SKILL.md.j2", "`atlas_marks`")])
def test_each_harness_refuses_an_unknown_tool_in_the_text(
    copied_repo: Path, harness: str, template: str, text: str
) -> None:
    """
    Arrange: a skill that names an unknown tool in its text on one harness only.
    Act: build it.
    Assert: the build fails and gives the file of that harness.
    """
    path = copied_repo / "catalog" / template
    path.write_text(path.read_text() + f'{{% if harness == "{harness}" %}}{text}{{% endif %}}\n')

    with pytest.raises(ValueError, match=rf"plugins/{harness}/.*SKILL\.md"):
        build_catalog(copied_repo, copied_repo)


@pytest.mark.parametrize(("template", "text"), [("skills/data-atlas/SKILL.md.j2", "`atlas_range_max`\n")])
def test_a_skill_may_name_a_setting(copied_repo: Path, template: str, text: str) -> None:
    """
    Arrange: a skill whose text names a user setting that starts with the name of the tool group.
    Act: build it.
    Assert: the build writes the text.
    """
    path = copied_repo / "catalog" / template
    path.write_text(path.read_text() + text)

    harnesses = build_catalog(copied_repo, copied_repo)

    assert all(
        text in (copied_repo / each.plugins_dir / "data-atlas/skills/data-atlas/SKILL.md").read_text()
        for each in harnesses
    )


@pytest.mark.parametrize(
    ("tool", "header", "group"), [("list_handoffs", "agents/atlas-worker.md.j2", "  tool_groups:\n    - atlas\n")]
)
def test_a_header_may_list_a_tool_of_another_group(copied_repo: Path, tool: str, header: str, group: str) -> None:
    """
    Arrange: a data-atlas plugin that also turns on the handoffs group, and a subagent header with a tool of it.
    Act: build it.
    Assert: the build writes the subagent with that tool.
    """
    plugin = copied_repo / "catalog/plugins/data-atlas.yaml"
    assert group in plugin.read_text()
    plugin.write_text(plugin.read_text().replace(group, f"{group}    - handoffs\n"))
    path = copied_repo / "catalog" / header
    path.write_text(path.read_text().replace("tools:\n", f"tools:\n  - {{{{ tool_prefix }}}}{tool}\n"))

    harnesses = build_catalog(copied_repo, copied_repo)

    written = [
        (copied_repo / each.plugins_dir / "data-atlas" / each.agents.directory / f"atlas-worker{each.agents.suffix}")
        for each in harnesses
    ]
    assert all(tool in each.read_text() for each in written)
