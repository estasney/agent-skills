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


@pytest.mark.parametrize("harness", ["claude-code", "copilot"])
def test_the_atlas_skill_waits_for_the_go_only_before_a_reset(built: Path, harness: str) -> None:
    """
    Arrange: a fresh build.
    Act: read the atlas SKILL.md and build.md of the harness.
    Assert: SKILL.md says to wait for the go once, in the row of atlas_reset, and build.md never says it.
    """
    skill = built / f"plugins/{harness}/data-atlas/skills/atlas"
    waits = re.compile("wait for the go", re.IGNORECASE)

    waiting_lines = [line for line in (skill / "SKILL.md").read_text().splitlines() if waits.search(line)]

    assert len(waits.findall("\n".join(waiting_lines))) == 1
    assert [line for line in waiting_lines if "`atlas_reset`" in line] == waiting_lines
    assert waits.search((skill / "build.md").read_text()) is None


@pytest.mark.parametrize("harness", ["claude-code", "copilot"])
def test_the_atlas_build_ends_on_a_report_of_eight_parts(built: Path, harness: str) -> None:
    """
    Arrange: a fresh build.
    Act: read the section Report of the atlas build.md of the harness.
    Assert: it holds the parts numbered 1 to 8.
    """
    text = (built / f"plugins/{harness}/data-atlas/skills/atlas/build.md").read_text()

    section = text.split("\n## Report\n", 1)[1].split("\n## ", 1)[0]

    assert re.findall(r"^(\d+)\. ", section, re.MULTILINE) == [str(number) for number in range(1, 9)]


def built_agent(repo_root: Path, built: Path, harness_name: str, agent: str) -> str:
    """The text of a data-atlas subagent file that a fresh build wrote for the harness."""
    harness = load_yaml(Harness, repo_root / f"catalog/harnesses/{harness_name}.yaml")
    directory = built / harness.plugins_dir / "data-atlas" / harness.agents.directory
    return (directory / f"{agent}{harness.agents.suffix}").read_text()


@pytest.mark.parametrize("harness", ["claude-code", "copilot"])
def test_the_built_matcher_answers_unclear_and_not_distinct_for_a_pair_that_is_not_clear(
    repo_root: Path, built: Path, harness: str
) -> None:
    """
    Arrange: a fresh build.
    Act: read the matcher file of the harness.
    Assert: it lists the answer unclear, says that a pair still not clear is not distinct, no longer tells the
    matcher to answer distinct for such a pair, and says that the server refuses a pair without a definition.
    """
    text = built_agent(repo_root, built, harness, "atlas-matcher")

    assert "   - unclear: the definitions do not show how the two relate. Nothing is recorded." in text
    assert "A pair that is still not clear is not distinct." in text
    assert "Still not clear: answer distinct" not in text
    assert "the server refuses a judgment of a pair where one concept has no definition" in text


@pytest.mark.parametrize("harness", ["claude-code", "copilot"])
def test_the_built_extractor_states_only_meanings_from_a_rendering(repo_root: Path, built: Path, harness: str) -> None:
    """
    Arrange: a fresh build.
    Act: read the extractor file of the harness.
    Assert: a section on the rendering of a dataset stands before the rules for each finding, says to state only
    meanings, and says that each field line needs an answer, which the server checks.
    """
    text = built_agent(repo_root, built, harness, "atlas-extractor")

    section = text.split("\n## A rendering of a dataset\n", 1)[1].split("\n## ", 1)
    assert section[1].startswith("Rules for each finding\n")
    assert "State only meanings from it." in section[0]
    assert (
        "Each field line needs an answer: a meaning of its field, or its line number in `lines_without_concept`."
        in section[0]
    )
    assert "The server refuses a submission that leaves a field line without an answer." in section[0]
    assert "Go through every field line." not in section[0]


@pytest.mark.parametrize("harness", ["claude-code", "copilot"])
def test_the_built_atlas_skill_leaves_the_form_of_scopes_to_the_tool_and_gives_the_product_row_and_report_lines(
    built: Path, harness: str
) -> None:
    """
    Arrange: a fresh build.
    Act: read the atlas SKILL.md and the section Report of build.md of the harness.
    Assert: SKILL.md leaves the form of scopes to the tool and has a routing row for the product of a source; part 3
    of the report names the terms without a dataset or field, and part 7 asks for the product of a tracked system.
    """
    skill = built / f"plugins/{harness}/data-atlas/skills/atlas"
    routing = (skill / "SKILL.md").read_text()
    report = (skill / "build.md").read_text().split("\n## Report\n", 1)[1].split("\n## ", 1)[0]
    parts = {match[0]: match[1] for match in re.findall(r"^(\d+)\. (.*)$", report, re.MULTILINE)}

    assert '[["sales"]]' not in routing
    assert (
        '| The kind or the product of a source ("the warehouse is PostgreSQL") | `atlas_declare` with one `system_kind`'
        in routing
    )
    assert "terms without a dataset or field" in parts["3"]
    assert "which database product it is" in parts["7"]


@pytest.mark.parametrize("harness", ["claude-code", "copilot"])
def test_the_built_atlas_report_part_of_conflicts_counts_the_wordings_without_listing_them(
    built: Path, harness: str
) -> None:
    """
    Arrange: a fresh build.
    Act: read part 4 of the section Report of the atlas build.md of the harness.
    Assert: after the first five questions, it gives the count of descriptions with more than one wording in one
    sentence, says that no decision is necessary, and says not to list them.
    """
    text = (built / f"plugins/{harness}/data-atlas/skills/atlas/build.md").read_text()
    report = text.split("\n## Report\n", 1)[1].split("\n## ", 1)[0]
    parts = {match[0]: match[1] for match in re.findall(r"^(\d+)\. (.*)$", report, re.MULTILINE)}

    assert parts["4"].index("the first five questions") < parts["4"].index(
        "Then, in one sentence, give the count of descriptions with more than one wording and say that no decision "
        "is necessary. Do not list them."
    )
