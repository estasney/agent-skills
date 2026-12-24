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
- `catalog/server/src/agent_skills_mcp/atlas/`: Data Atlas, the `atlas` tool group. The build copies a folder named after a tool group only into a plugin that turns that group on. Code outside the folder imports it only in the `atlas` case of `server.py`.
- Data Atlas keeps plain tables and writes RDF only in `export/`. `Settings.get_engine()` in `atlas/settings.py` makes the engine, and no other code makes one. It sets the pragmas and migrates the database once. A new database comes from `Base.metadata.create_all`, an older one from Alembic. A change to a stored table needs a class in `orm/` and a revision in `database/migrations/versions/`.
- A Data Atlas tool is one function in `atlas/tools/` with the name of the tool. Its docstring and its `Field` descriptions are the text that an agent reads. Write that text only there. A skill or a subagent has only the order of work.
- A Data Atlas tool that writes takes its engine from `GetWriteEngineDep` in `atlas/deps.py`. That dependency holds the server's write lock for the call, so the tools that write run one after the other. A tool that only reads takes `GetEngineDep` and does not wait.
- `catalog/hooks/<harness>.json`: server hooks in that harness's own format. The build writes it to `hooks/hooks.json` in each plugin that has `server`.
- `catalog/mcp.yaml`: MCP servers for every plugin that has `server`. `{plugin}` in a server name becomes the plugin name, `{plugin_root}` becomes the harness's `plugin_root` variable, and `{tool_groups}` becomes the plugin's tool groups.
- `catalog/marketplace.yaml`: marketplace name, homepage and author shared by every plugin.
- `src/skillbuild/models.py`: pydantic models for those YAML files. The build writes their JSON schemas to `catalog/schemas/`. A new template variable goes into `Variables` first.
- Versions: CI bumps each plugin whose built files a merged pull request changed, by the `major` or `minor` label, else patch. A server file below a folder named after a tool group counts only for the plugins that turn that group on. Never edit `version` in `catalog/plugins/*.yaml` by hand.
- `make build` after a change, `make check` before a commit, and commit the generated files. CI runs `make check`.
- `make check` fails when the committed output or a schema differs from a fresh build.
- `rules/` holds the ast-grep rules that `make lint` runs. `rule-tests/` holds the code that each rule accepts and refuses. A new rule needs both files.
- `make validate` checks the catalog YAML against `catalog/schemas/`. A new YAML file needs a line in the `validate` target.
- After a change to `catalog/server/pyproject.toml`, run `uv lock` in `catalog/server/` and at the root.
