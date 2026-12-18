---
name: data-atlas
description: List the files at a location and tag each one in the Data Atlas database. Use when the user asks to survey a folder or repository for Data Atlas.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_inventory_list, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_inventory_tag, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_annotate_files, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_annotate_read, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_annotate_mark, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_get_entities
---

1. `atlas_inventory_list` (location) lists the files at the location.
2. `atlas_inventory_tag` (location, tags) gives each listed entry its reason. Repeat until it returns `done`.
3. `atlas_annotate_files` (location) returns each text file not done, with its size and status.
4. `atlas_annotate_read` (location, path) returns the next range of a text file: version, start, end and text.
5. `atlas_annotate_mark` (location, path, version, start, end, fragments) marks text fragments in that range.
6. `atlas_get_entities` (entities) returns the label, description and aliases of each entity id. A merged id returns the entity it was merged into, with `redirected_from`.

Follow each `atlas_annotate_read` with one `atlas_annotate_mark` for that range, with an empty list if it holds no mention.
