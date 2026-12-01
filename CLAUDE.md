# agent-skills

One catalog of skills, built into a plugin for each harness.

- Edit `catalog/`. Never edit `plugins/`, `catalog/schemas/`, `.claude-plugin/marketplace.json` or `.github/plugin/marketplace.json` by hand: the build writes them.
- `catalog/skills/<name>/`: a `.j2` file is a Jinja template, every other file is copied as is.
- `catalog/harnesses/<harness>.yaml`: the skills, plugin directory, manifest path, marketplace path and template variables for one harness.
- `catalog/plugin.yaml`: name, version and author shared by every harness.
- `src/skillbuild/models.py`: pydantic models for those YAML files. The build writes their JSON schemas to `catalog/schemas/`. A new template variable goes into `Variables` first.
- After a change, run `uv run skillbuild`, then `uv run pytest`, and commit the generated files.
- CI fails when the committed output differs from a fresh build (`uv run skillbuild --check`).
