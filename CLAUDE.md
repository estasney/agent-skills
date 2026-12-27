# agent-skills

One catalog of skills, built into one marketplace per harness that lists several plugins.

- Edit `catalog/`. Never edit `plugins/`, `catalog/schemas/`, `.claude-plugin/marketplace.json` or `.github/plugin/marketplace.json` by hand: the build writes them.
- `catalog/skills/<name>/`: a `.j2` file is a Jinja template, every other file is copied as is.
- `catalog/agents/<name>.md.j2`: a subagent template. The build writes it to each harness's agents directory with that harness's suffix. `models.small`, `models.mid` and `models.top` become the harness's model for each tier.
- `catalog/partials/`: Jinja text that a skill and a subagent template share. The build writes no file for it.
- `catalog/plugins/<plugin>.yaml`: one plugin's name, version, description, skills, subagents and the server tool groups it turns on. A plugin without `server` gets no MCP server and no hooks.
- `catalog/harnesses/<harness>.yaml`: the plugins, plugins directory, manifest path, marketplace path, server hooks and template variables for one harness.
- Where Claude Code supports a feature, use the Claude Code way, even when Copilot then needs a second implementation. Example: plugin `user_settings` become Claude Code `userConfig` (the harness's `user_config`), passed to the server as `AGENT_SKILLS_USER_SETTINGS__<KEY>`. Copilot has no `user_config`, so its server reads `settings.yaml` and serves `update_settings`. The build writes each plugin to `<plugins_dir>/<plugin>/`.
- `catalog/server/`: the shared MCP server, copied into every plugin that has `server`. `--tool-groups` selects which tools it serves. Features that a harness does not provide go here, not into per-harness code.
- vexicon: the shared server starts the vexicon release pinned in `[tool.agent-skills-mcp]` of `catalog/server/pyproject.toml` with `uvx` and mounts it through a FastMCP proxy with the `vexicon_` tool prefix.
- `catalog/server/src/agent_skills_mcp/atlas/`: Data Atlas, the `atlas` tool group. Its `README.md` says how it works and where each part is. The build copies a folder named after a tool group only into a plugin that turns that group on. Code outside the folder imports it only in the `atlas` case of `server.py`.
- A Data Atlas tool is one function in `atlas/tools.py` with the name of the tool. Its docstring and its `Field` descriptions are the text that an agent reads. Write that text only there. A skill or a subagent has only the order of work.
- Data Atlas settings and sessions belong to the process, not to a server: `get_settings` in `atlas/settings.py` and `get_sessionmaker` in `atlas/sessions.py`. No code reads them from the lifespan of the MCP server.
- A Data Atlas tool takes its session from `SessionDep` in `atlas/deps.py`. The session closes without a commit, so a tool that writes calls `session.commit()`. A tool parses the ids that it takes at the boundary, through a dependency in `atlas/deps.py`: `KnownEntitiesDep` for `entities`, `KnownEntityDep` for `entity`, `KnownRangeDep` for `range`, and `RangeDecisionsDep` or `DoneItemDecisionsDep` for `decisions`. The dependency reads the rows in one statement and stops the call for an unknown id, so the function that the tool calls takes rows, not ids. A read is one statement for all the rows, never one statement for each row. A command takes `SessionDep` too and runs through `run_command`.
- `Settings.get_engine()` in `atlas/settings.py` makes the engine, and no other code makes one. A change to a stored table needs a change in `atlas/tables.py` and a revision in `atlas/migrations/versions/`. Alembic writes the revision: `catalog/server/alembic.ini` has the two commands. Never write a revision by hand.
- `catalog/hooks/<harness>.json`: server hooks in that harness's own format. The build writes it to `hooks/hooks.json` in each plugin that has `server`.
- `catalog/mcp.yaml`: MCP servers for every plugin that has `server`. `{plugin}` in a server name becomes the plugin name, `{plugin_root}` becomes the harness's `plugin_root` variable, and `{tool_groups}` becomes the plugin's tool groups.
- `catalog/marketplace.yaml`: marketplace name, homepage and author shared by every plugin.
- `src/skillbuild/models.py`: pydantic models for those YAML files. The build writes their JSON schemas to `catalog/schemas/`. A new template variable goes into `Variables` first.
- Versions: CI bumps each plugin whose built files a merged pull request changed, by the `major` or `minor` label, else patch. A server file below a folder named after a tool group counts only for the plugins that turn that group on. Never edit `version` in `catalog/plugins/*.yaml` by hand.
- `make build` after a change, `make check` before a commit, and commit the generated files. CI runs `make check`.
- `make check` fails when the committed output or a schema differs from a fresh build.
- `make validate` checks the catalog YAML against `catalog/schemas/`. A new YAML file needs a line in the `validate` target.
- After a change to `catalog/server/pyproject.toml`, run `uv lock` in `catalog/server/` and at the root.
