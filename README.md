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
| jb-db-parser | yes | yes |
| read-handoff | yes | yes |
| repo-tree | yes | yes |

Handoffs are stored by the plugin's MCP server in one directory that both harnesses share: `$AGENT_SKILLS_DATA_DIR/handoffs`, else the platform's user data directory.

## Build

```bash
uv run skillbuild          # render plugins/ and the marketplace files
uv run skillbuild --check  # fail if the committed output is out of date
uv run pytest
```
