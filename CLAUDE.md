# agent-skills

One catalog of skills, built into one marketplace per harness that lists several plugins.

- Edit `catalog/`. Never edit `plugins/`, `catalog/schemas/`, `.claude-plugin/marketplace.json` or `.github/plugin/marketplace.json` by hand: the build writes them.
- `catalog/skills/<name>/`: a `.j2` file is a Jinja template, every other file is copied as is.
- `catalog/agents/<name>.md.j2`: a subagent template. The build writes it to each harness's agents directory with that harness's suffix. `models.small`, `models.mid` and `models.top` become the harness's model for each tier.
- `catalog/partials/` has Jinja text that a skill and a subagent template share. The build writes no file for it.
- `catalog/plugins/<plugin>.yaml`: one plugin's name, version, description, skills, subagents and the server tool groups it turns on. A plugin without `server` gets no MCP server and no hooks.
- `catalog/harnesses/<harness>.yaml`: the plugins, plugins directory, manifest path, marketplace path, server hooks and template variables for one harness.
- Where Claude Code supports a feature, use the Claude Code way, even when Copilot then needs a second implementation. Example: plugin `user_settings` become Claude Code `userConfig` (the harness's `user_config`), passed to the server as `AGENT_SKILLS_USER_SETTINGS__<KEY>`. Copilot has no `user_config`, so its server reads `settings.yaml` and serves `update_settings`. The build writes each plugin to `<plugins_dir>/<plugin>/`.
- `catalog/server/`: the shared MCP server, copied into every plugin that has `server`. `--tool-groups` selects which tools it serves. Features that a harness does not provide go here, not into per-harness code.
- `problems.py`, `schema.py`, `accepted.py` and `validation.py` in `catalog/server/src/agent_skills_mcp/` turn a validation error into plain lines for every tool.
- vexicon: the shared server starts the vexicon release pinned in `[tool.agent-skills-mcp]` of `catalog/server/pyproject.toml` with `uvx` and mounts it through a FastMCP proxy with the `vexicon_` tool prefix.
- `catalog/hooks/<harness>.json.j2` is the template of the server hooks in that harness's own format. The build writes it to `hooks/hooks.json` in each plugin that has `server`. `sync_command` has the words of the uv command from the server's `uv_commands.py`. The template adds the server folder. `sync_seconds` is the hook's time limit.
- `catalog/mcp.yaml` has the MCP servers for every plugin that has `server`. In a server name `{plugin}` becomes the plugin name. `{plugin_root}` becomes the harness's `plugin_root` variable. `{tool_groups}` becomes the plugin's tool groups.
- `catalog/server/src/agent_skills_mcp/atlas/` is Data Atlas. `group_files` in `catalog/server/pyproject.toml` names the folder. The build leaves the folder out of a plugin that does not turn on the `atlas` group. Code outside the folder imports it only in the `atlas` case of `server.py`.
- Each Data Atlas module has one concern. `mount.py` reads the user's settings on every call. `AtlasTools` in `mcp.py` has one method for each tool. `opening.py` opens the database and begins and ends the transaction of a call. The time of a call is read once inside its transaction and passed down as `now`. `atlas.py` builds the repositories on one connection. Only a repository writes its own tables. `log.py` gives each change to the projections. An exception has ids and values. `wording.py` turns it into text.
- `tools.toml` in the Data Atlas folder has the text of each Data Atlas tool and of its parameters. Write a tool's description only there. Put one sentence on each line. `[parameters]` has the texts that tools share. A tool's own `parameters` win. A refusal puts the first line of a parameter's text after the word "Use". A skill or a subagent has only the order of work. The build fails when a skill or a subagent names a Data Atlas tool that is not in `tools.toml`.
- A default of a setting lives only in a settings class. The user's defaults are in `catalog/server/src/agent_skills_mcp/models/settings.py`, in the class of their tool group. The server's own defaults are in `ServerSettings`. The Data Atlas defaults that no user sets are in `settings.py` in its folder.
- `catalog/marketplace.yaml`: marketplace name, homepage and author shared by every plugin.
- `src/skillbuild/models.py`: pydantic models for those YAML files. The build writes their JSON schemas to `catalog/schemas/`. A new template variable goes into `Variables` first.
- Versions: CI bumps each plugin whose built files a merged pull request changed, by the `major` or `minor` label, else patch. A server file below a folder named after a tool group counts only for the plugins that turn that group on. Never edit `version` in `catalog/plugins/*.yaml` by hand.
- `make build` after a change, `make check` before a commit, and commit the generated files. CI runs `make check`.
- `make check` fails when the committed output or a schema differs from a fresh build.
- `rules/` holds the ast-grep rules that `make lint` runs on the code. `rule-tests/` holds the code that each rule accepts and refuses. A new rule needs both files.
- `make validate` checks the catalog YAML against `catalog/schemas/`. A new YAML file needs a line in the `validate` target.
- After a change to `catalog/server/pyproject.toml`, run `uv lock` in `catalog/server/` and at the root.
