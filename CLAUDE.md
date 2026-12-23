# agent-skills

One catalog of skills, built into one marketplace per harness that lists several plugins.

- Edit `catalog/`. Never edit `plugins/`, `catalog/schemas/`, `.claude-plugin/marketplace.json` or `.github/plugin/marketplace.json` by hand: the build writes them.
- `catalog/skills/<name>/`: a `.j2` file is a Jinja template, every other file is copied as is.
- `catalog/agents/<name>.md.j2`: a subagent template. The build writes it to each harness's agents directory with that harness's suffix. `models.small`, `models.mid` and `models.top` become the harness's model for each tier.
- `catalog/partials/`: Jinja text that a skill and a subagent template both include, such as a loop they share. The build writes no file for it.
- `catalog/plugins/<plugin>.yaml`: one plugin's name, version, description, skills, subagents and the server tool groups it turns on. A plugin without `server` gets no MCP server and no hooks.
- `catalog/harnesses/<harness>.yaml`: the plugins, plugins directory, manifest path, marketplace path, server hooks and template variables for one harness.
- Where Claude Code supports a feature, use the Claude Code way, even when Copilot then needs a second implementation. Example: plugin `user_settings` become Claude Code `userConfig` (the harness's `user_config`), passed to the server as `AGENT_SKILLS_USER_SETTINGS__<KEY>`. Copilot has no `user_config`, so its server reads `settings.yaml` and serves `update_settings`. The build writes each plugin to `<plugins_dir>/<plugin>/`.
- `catalog/server/`: the shared MCP server, copied into every plugin that has `server`. `--tool-groups` selects which tools it serves. Features that a harness does not provide go here, not into per-harness code.
- `catalog/server/src/agent_skills_mcp/problems.py`: the one helper that turns a validation error into plain lines, for every tool. The build copies it to `data-atlas/src/data_atlas/problems.py`, as `shared` in `catalog/server/pyproject.toml` says. Never edit the copy.
- vexicon: the shared server starts the vexicon release pinned in `[tool.agent-skills-mcp]` of `catalog/server/pyproject.toml` with `uvx` and mounts it through a FastMCP proxy with the `vexicon_` tool prefix.
- `catalog/hooks/<harness>.json.j2`: a template of the server hooks in that harness's own format. The build writes it to `hooks/hooks.json` in each plugin that has `server`. `projects` holds `server` and the folder of each bundled tool group. The uv arguments come from `catalog/partials/uv-sync.j2`, and a test compares them with the server's `uv_commands.py`.
- `catalog/mcp.yaml`: MCP servers for every plugin that has `server`. `{plugin}` in a server name becomes the plugin name, `{plugin_root}` becomes the harness's `plugin_root` variable, and `{tool_groups}` becomes the plugin's tool groups. `group_args` holds arguments for one tool group, in which `{bundle}` becomes the folder of the group's bundled project.
- `data-atlas/src/data_atlas/tools.toml`: the text of each Data Atlas tool and of each of its parameters. Write a tool's description only there, one sentence per line. `[parameters]` holds the texts that tools share, and a tool's own `parameters` win. A refusal takes what is accepted from the first line of the parameter's text. A skill or a subagent keeps the order of work. The build writes the tool names to `catalog/server/src/agent_skills_mcp/atlas/tool_names.json`, as `tools` in `catalog/server/pyproject.toml` says. Never edit that file. The build fails when a skill or a subagent names a Data Atlas tool that the file does not have.
- Settings: a default lives only in a settings class. The user's defaults are in `catalog/server/src/agent_skills_mcp/models/settings.py`, in the class of their tool group. The server's own are in `ServerSettings`. Those of `data-atlas` that no user sets are in `data-atlas/src/data_atlas/settings.py`.
- `catalog/marketplace.yaml`: marketplace name, homepage and author shared by every plugin.
- `src/skillbuild/models.py`: pydantic models for those YAML files. The build writes their JSON schemas to `catalog/schemas/`. A new template variable goes into `Variables` first.
- Versions: CI bumps each plugin whose built files a merged pull request changed, by the `major` or `minor` label, else patch. A server file below a folder named after a tool group counts only for the plugins that turn that group on. Never edit `version` in `catalog/plugins/*.yaml` by hand.
- `make build` after a change, `make check` before a commit, and commit the generated files. CI runs `make check`.
- `make check` fails when the committed output or a schema differs from a fresh build.
- `make validate` checks the catalog YAML against `catalog/schemas/`. A new YAML file needs a line in the `validate` target.
- After a change to `catalog/server/pyproject.toml`, run `uv lock` in `catalog/server/` and at the root.
