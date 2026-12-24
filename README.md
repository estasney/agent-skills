# agent-skills

Skills for coding agents, written once and built for each harness.

## Install

The `estasney-skills` marketplace lists one plugin per feature. Add the marketplace once. Then install the plugins you want.

In Claude Code, run this command.

```bash
claude plugin marketplace add estasney/agent-skills
```

In GitHub Copilot CLI, run this command.

```bash
copilot plugin marketplace add estasney/agent-skills
```

## Plugins

| Plugin | Skills | MCP server | Claude Code | Copilot CLI |
| --- | --- | --- | --- | --- |
| data-atlas | data-atlas, data-atlas-ask | yes | yes | yes |
| handoff | handoff, read-handoff | yes | yes | yes |
| jb-db-parser | jb-db-parser | no | yes | yes |
| lessons | import, learn | yes, with vexicon | yes | yes |
| repo-tree | repo-tree | no | yes | yes |

A plugin with an MCP server has its own copy of the shared server. The copy serves only that plugin's tools. Every copy reads the same data directory and settings file.

The data-atlas plugin extracts RDF data from your documents. Its [README](catalog/server/src/agent_skills_mcp/atlas/README.md) says how it works.

The handoff plugin stores handoffs in one directory that both harnesses share. The directory is `$AGENT_SKILLS_DATA_DIR/handoffs`. Without that variable it is in the platform's user data directory.

The lessons plugin mounts the [vexicon](https://pypi.org/project/vexicon/) knowledge store. Set `vexicon: false` to turn it off. Its databases are in `vexicon/` in the data directory.

## First start

A plugin with an MCP server installs what it needs when a session starts. The first start downloads the packages. Later starts use the uv cache.

## Settings

Every setting is optional.

In Claude Code, the lessons plugin asks for its settings when you enable it. Change them later with `/plugin configure lessons@estasney-skills`. The server then ignores `settings.yaml` for that plugin.

Copilot has no plugin settings. There the lessons plugin reads `settings.yaml` in the data directory. Its `update_settings` tool changes the file.

```yaml
lessons_space: lessons
embedding_repo_id: sentence-transformers/multi-qa-MiniLM-L6-cos-v1
device: auto  # auto, cpu or cuda
```

The data-atlas plugin reads `settings.yaml` in both harnesses. Its own `update_settings` tool changes these keys. A change counts after the server starts again.

- `atlas_database` is the database file. A relative path starts at the data directory.
- `atlas_range_max` is the most code points of file text in one range.
- `atlas_lease_seconds` is how long a range stays held after each successful call.
- `atlas_trigram_threshold` is the lowest similarity for a similar name in search. It is above 0 and at most 1.

A server with Data Atlas does not start when `settings.yaml` is wrong. The error of the start names the wrong key or line. Correct the file and start the server again.

A server without Data Atlas still starts. A call that needs a setting names the wrong key or line. `update_settings` repairs the file. Pass a correct value or name an unknown key in `remove`.

A server checks only the settings of the tools it serves.

The `get_settings` tool shows the values in use. It also shows the path of the settings file when the server reads one.

## Build

```bash
make build  # render plugins/, the marketplace files and catalog/schemas/
make check  # what CI runs
```

## Versions

CI raises a plugin's version when a merged pull request changes its built files under `plugins/`. A change to the server files of one tool group counts only for the plugins that use that group.

The raise is a patch. Label the pull request `major` or `minor` for a larger one. Never change a version by hand.
