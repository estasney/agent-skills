# agent-skills

One catalog of skills, built into a plugin for each harness.

- Edit `catalog/`. Never edit `plugins/`, `catalog/schemas/`, `.claude-plugin/marketplace.json` or `.github/plugin/marketplace.json` by hand: the build writes them.
- `catalog/skills/<name>/`: a `.j2` file is a Jinja template, every other file is copied as is.
- `catalog/harnesses/<harness>.yaml`: the skills, plugin directory, manifest path, marketplace path and template variables for one harness.
- `catalog/server/`: the shared MCP server, copied into every plugin. Features that a harness does not provide go here, not into per-harness code.
- `catalog/vexicon/`: the locked environment of the vexicon knowledge store. The shared server mounts it through a proxy with the `vexicon_` tool prefix.
- `catalog/hooks/<harness>.json`: hooks in that harness's own format. The build writes it to `hooks/hooks.json` in that harness's plugin.
- `catalog/mcp.yaml`: MCP servers for every harness. `{plugin_root}` becomes the harness's `plugin_root` variable.
- `catalog/plugin.yaml`: name, version and author shared by every harness.
- `src/skillbuild/models.py`: pydantic models for those YAML files. The build writes their JSON schemas to `catalog/schemas/`. A new template variable goes into `Variables` first.
- After a change, run `uv run skillbuild`, then `uv run pytest`, and commit the generated files.
- CI fails when the committed output differs from a fresh build (`uv run skillbuild --check`).
- CI also validates the catalog YAML against `catalog/schemas/` with `check-jsonschema`. A new YAML file needs a line in `.github/workflows/build.yml`.
- After a change to `catalog/server/pyproject.toml`, run `uv lock` in `catalog/server/` and at the root.
