---
name: data-atlas
description: Survey a folder or repository into the user's Data Atlas database, then mark, link and classify what its texts name. Use when the user asks to survey a folder or repository for Data Atlas, or when started to do the mark, link or classify step.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_inventory_list, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_inventory_tag, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_remaining, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_lease_range, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_mark_range, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_lease_names, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_link, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_ask_user, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_list_classes, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_lease_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_classify, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_propose_class, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_list_questions, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_answer
---

The server keeps one database for the user. No tool takes its path.

## Survey

1. `atlas_inventory_list` (location) lists the files at the location and returns the source's entity id. Survey a location again to record files that changed.
2. `atlas_inventory_tag` (location, tags) gives each listed entry its reason. Repeat until it returns `done`.

## Steps

`atlas_remaining` (scope) returns the open, leased and failed work of each step. A scope is an entity id, such as a source id. Without a scope, the server picks one.
Do the step you were given. Repeat it until its lease tool says that nothing is open.
Each lease tool returns a lease `id` and its `items`. Send that id with the work on those items. A lease ends after a time; the server then refuses its id.

Mark:
1. `atlas_lease_range` (scope) returns a lease of a range of a text.
2. `atlas_mark_range` (lease, fragments) records one text fragment (`text=...`, percent-encoded) for each span of the range that names one thing. Send an empty list when the range names nothing. Call it once for each range you lease.

Link:
1. `atlas_lease_names` (scope) returns a lease of name items: the quotes of one name, their contexts and candidate entities.
2. `atlas_link` (lease, decisions) takes, for each name item of the lease, one of:
   - `link`: the candidate entity that is the same thing.
   - `create`: a new entity, with the thing's common name as label. A refusal gives the entity that has that name. Link to it if it is the same thing.
3. `atlas_ask_user` (name_item) puts a name item to the user when its contexts do not decide it.

Classify:
1. `atlas_list_classes` (cursor) once at the start. Pass `nextCursor` back until it is absent.
2. `atlas_lease_entities` (scope) returns a lease of entities that have no class, with their contexts.
3. `atlas_classify` (lease, decisions) gives each entity one class. When no class fits, `atlas_propose_class` (label) returns a new class id to use.

## Questions

`atlas_list_questions` (cursor) returns the user's open questions and their options. Show a question to the user. Then send the option they chose to `atlas_answer` (question, option).
