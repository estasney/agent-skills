# agent-skills

One catalog of skills, built into a plugin for each harness.

- Edit `catalog/`. Never edit `plugins/`, `catalog/schemas/`, `.claude-plugin/marketplace.json` or `.github/plugin/marketplace.json` by hand: the build writes them.
- `catalog/skills/<name>/`: a `.j2` file is a Jinja template, every other file is copied as is.
- `catalog/harnesses/<harness>.yaml`: the skills, plugin directory, manifest path, marketplace path and template variables for one harness.
- `catalog/server/`: the shared MCP server, copied into every plugin. Features that a harness does not provide go here, not into per-harness code.
- The server follows the vexicon layout: `settings.py` (`ServerSettings` from `AGENT_SKILLS_*` variables, `get_server_settings`), `deps.py` (lifespan plus `Depends` providers), `tools/<area>.py` (async tool functions with `ctx: Context`, collected in `<AREA>_TOOLS` and `tools.TOOLS`), `text_tools.py` (`plain_tool`, `table_tool`, `record_tool`, `records_tool`, `lines_tool` render text, not JSON), `models/` (response models and Annotated parameter types). Tools catch expected failures and return `ToolResult(content=..., is_error=True)`.
- `catalog/mcp.yaml`: MCP servers for every harness. `{plugin_root}` becomes the harness's `plugin_root` variable.
- Cross-platform: every text read and write passes `encoding="utf-8"`, and writes also pass `newline="\n"`.
- `catalog/plugin.yaml`: name, version and author shared by every harness.
- `src/skillbuild/models.py`: pydantic models for those YAML files. The build writes their JSON schemas to `catalog/schemas/`. A new template variable goes into `Variables` first.
- `make build` after a change, `make check` before a commit, and commit the generated files. CI runs `make check`.
- `make check` fails when the committed output or a schema differs from a fresh build.
- After a change to `catalog/server/pyproject.toml`, run `uv lock` in `catalog/server/` and at the root.
