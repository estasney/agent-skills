# agent-skills

Skills for coding agents, written once and built for each harness.

## Install

The `estasney-skills` marketplace lists one plugin per feature. Add the marketplace once, then install the plugins you want.

Claude Code:

```bash
claude plugin marketplace add estasney/agent-skills
```

GitHub Copilot CLI:

```bash
copilot plugin marketplace add estasney/agent-skills
```

## Plugins

| Plugin | Skills | MCP server | Claude Code | Copilot CLI |
| --- | --- | --- | --- | --- |
| data-atlas | atlas | yes | yes | yes |
| handoff | handoff, read-handoff | yes | yes | yes |
| jb-db-parser | jb-db-parser | no | yes | yes |
| lessons | import, learn | yes, with vexicon | yes | yes |
| repo-tree | repo-tree | no | yes | yes |

A plugin with an MCP server bundles its own copy of the shared server, started with only that plugin's tool groups. Every copy reads the same data directory and settings file.

Handoffs are stored by the handoff plugin's MCP server in one directory that both harnesses share: `$AGENT_SKILLS_DATA_DIR/handoffs`, else the platform's user data directory.

## Build

```bash
make build  # render plugins/, the marketplace files and catalog/schemas/
make check  # what CI runs: stale output, schema validation and tests
```

## Versions

CI bumps a plugin's version when a merged pull request changes its built files under `plugins/`. A server file below a folder named after a tool group, such as `atlas/`, counts only for the plugins that turn that group on. Label the pull request `major` or `minor`; without a label the bump is a patch. Never change a version by hand.

## Settings

The MCP server reads `settings.yaml` from the same data directory. Every key is optional:

```yaml
lessons_space: lessons
embedding_repo_id: sentence-transformers/multi-qa-MiniLM-L6-cos-v1
device: auto  # auto, cpu or cuda
```

Both harnesses read the same file. The lessons plugin's server mounts the [vexicon](https://pypi.org/project/vexicon/) knowledge store, with its databases in `vexicon/` in the same data directory, unless `vexicon: false`. The server starts the pinned vexicon release with `uvx`. The first start downloads it, and later starts use the uv cache. In each plugin with a server, a session-start hook installs the server environment with `uv sync`.

Both harnesses read the same file. The `get_settings` tool shows its path and the values in use.
