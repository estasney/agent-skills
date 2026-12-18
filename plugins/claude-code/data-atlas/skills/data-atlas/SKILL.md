---
name: data-atlas
description: Survey a folder or repository for Data Atlas, then mark the names in its text files. Use when the user asks to survey a location for Data Atlas or to find the names its files mention.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_inventory_list, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_inventory_tag, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_lease_range, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_mark, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_commit, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_status, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_get_entities
---

## Survey

1. `atlas_inventory_list` (location) lists the files at the location.
2. `atlas_inventory_tag` (location, tags) gives each listed entry its reason. Repeat until it returns `done`.

## Mark names

`atlas_status` () returns counts of work: ranges not leased, held, waiting for resolve and done, and files changed or missing since the survey. A count is a number; it does not list the work.

Each worker repeats these steps until `atlas_lease_range` refuses because no range is left:

1. `atlas_lease_range` () returns a range: its R id, its stage (`mark`), the absolute path of its file and its text. The lease is the permission to write to that range. Each successful call on the range renews it; a call after the lease ended is refused.
2. `atlas_mark` (range, directives) marks each occurrence of a name in the range's text. A directive is a Text Directive, `text=[prefix-,]start[,end][,-suffix]`, each term percent-encoded (encode `-`, `,` and `&` too). It must match exactly one place in the range: add a prefix or a suffix to tell occurrences apart. The marked text must not begin or end with white space; put spaces in the prefix or suffix. Mark each occurrence. The reply has one M item per name, with its quotes and the candidate entities found for it. Call it again for more names; an empty list marks nothing.
3. `atlas_commit` (range) closes the mark stage. Only the marks of a committed range count. If the lease ends first, the range goes back to the queue and is marked again from the start.

`atlas_get_entities` (entities) returns the label, description and aliases of each entity id, such as a candidate. A merged id returns the entity it was merged into, with `redirected_from`.

## Workers

To mark in parallel, start several workers as subagents of this session. Give each one these steps and the tool names. Before and after, call `atlas_status` to see the work left; stop when no range is left to lease and none is held.
