# agent-skills

Skills for coding agents, written once and built for each harness.

## Install

Claude Code:

```text
/plugin marketplace add estasney/agent-skills
/plugin install agent-skills@agent-skills
```

GitHub Copilot CLI:

```bash
copilot plugin marketplace add estasney/agent-skills
copilot plugin install agent-skills@agent-skills
```

## Skills

| Skill | Claude Code | Copilot CLI |
| --- | --- | --- |
| handoff | yes | yes |
| import | yes | yes |
| jb-db-parser | yes | yes |
| learn | yes | yes |
| read-handoff | yes | yes |
| repo-tree | yes | yes |

Handoffs are stored by the plugin's MCP server in one directory that both harnesses share: `$AGENT_SKILLS_DATA_DIR/handoffs`, else the platform's user data directory.

## Build

```bash
uv run skillbuild          # render plugins/ and the marketplace files
uv run skillbuild --check  # fail if the committed output is out of date
uv run pytest
```

## Settings

The MCP server reads `settings.yaml` from the same data directory. Every key is optional:

```yaml
lessons_space: lessons
embedding_repo_id: sentence-transformers/multi-qa-MiniLM-L6-cos-v1
device: auto  # auto, cpu or cuda
```

Both harnesses read the same file. The server mounts the [vexicon](https://pypi.org/project/vexicon/) knowledge store, with its databases in `vexicon/` in the same data directory, unless `vexicon: false`. A session-start hook in each harness installs the server and vexicon environments with `uv sync`.

Both harnesses read the same file. The `get_settings` tool shows its path and the values in use.
