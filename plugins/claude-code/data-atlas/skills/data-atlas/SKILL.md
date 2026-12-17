---
name: data-atlas
description: List the files at a location and tag each one in a Data Atlas workspace. Use when the user asks to survey a folder or repository for Data Atlas.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_inventory_list, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_inventory_tag, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_annotate_files, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_annotate_read, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_annotate_mark
---

Every tool takes `workspace`, a folder. Use the folder the user names. Else use `.atlas` in the project root.

1. `atlas_inventory_list` (workspace, location) lists the files at the location.
2. `atlas_inventory_tag` (workspace, location, tags) gives each listed entry its reason. Repeat until it returns `done`.
3. `atlas_annotate_files` (workspace, location) returns the path of each text file in the listing.
4. `atlas_annotate_read` (workspace, location, path) returns a text file's text and version.
5. `atlas_annotate_mark` (workspace, location, path, version, fragments) marks text fragments in that version.
