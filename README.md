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

CI bumps a plugin's version when a merged pull request changes its built files under `plugins/`. A server file below a folder named after a tool group counts only for the plugins that turn that group on. Label the pull request `major` or `minor`; without a label the bump is a patch. Never change a version by hand.

## Settings

In Claude Code, the lessons plugin declares these settings as plugin `userConfig`. Claude Code asks for them when the plugin is enabled, lists them in `/config`, and changes them with `/plugin configure lessons@estasney-skills`. It passes them to the MCP server, which then ignores `settings.yaml`.

Copilot has no plugin configuration. There the MCP server reads `settings.yaml` from the same data directory, and the lessons plugin's `update_settings` tool changes it. Every key is optional:

```yaml
lessons_space: lessons
embedding_repo_id: sentence-transformers/multi-qa-MiniLM-L6-cos-v1
device: auto  # auto, cpu or cuda
```

The lessons plugin's server mounts the [vexicon](https://pypi.org/project/vexicon/) knowledge store, with its databases in `vexicon/` in the same data directory, unless `vexicon: false`. The server starts the pinned vexicon release with `uvx`. The first start downloads it, and later starts use the uv cache. In each plugin with a server, a session-start hook installs the server environment with `uv sync`. In the data-atlas plugin it also installs the Data Atlas environment. When Data Atlas cannot start, its tools stay listed and each call says why.

The data-atlas plugin reads `settings.yaml` in both harnesses, and its own `update_settings` tool changes these keys. Every key is optional and takes effect on restart.

- `atlas_database` is the database file. A relative path is relative to the data directory.
- `atlas_range_max` is the most code points of file text in one range.
- `atlas_lease_seconds` is how long a range stays held after each successful call.
- `atlas_trigram_threshold` is the lowest similarity, above 0 and at most 1, for a similar name in search.

`get_settings` shows the values in use.

When `settings.yaml` holds a wrong value, an unknown key or invalid YAML, the server still starts and lists its tools. Each call that needs a setting names the wrong key or line, and `update_settings` repairs the file: pass a correct value, or name a key that is not a setting in `remove`. A server checks only the settings of the tool groups it serves.

The `get_settings` tool shows the values in use and, where the server reads it, the file's path.
