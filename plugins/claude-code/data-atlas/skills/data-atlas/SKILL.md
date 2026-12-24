---
name: data-atlas
description: Extract RDF data from documents into Data Atlas. Use when the user asks to survey a folder or repository for Data Atlas or to find which things its files mention.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_list_inventory, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_tag_inventory, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_lease_range, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_mark, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_resolve, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_commit, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_revise, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_count_ranges, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_get_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_merge_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_edit_entity
---

## Survey

1. Survey the location with `atlas_list_inventory`.
2. Give each listed entry its reason with `atlas_tag_inventory`. Repeat until `done` is true.
3. Name each path in `unopened` to the person. Data Atlas has nothing new from these paths until the person opens them and you survey the location again.

When a tool says that there is no database, show the person the path. They correct `atlas_database` or restart the server to make a new database there.

## Workers

You may start `data-atlas:atlas-worker` subagents with the Agent tool. Each one marks and resolves names until no range is left. Its final line counts what it did.

Call `atlas_count_ranges` before you start workers. Tell the person in plain words how much work is left. For example, say that 12 ranges wait to be marked.

Tell the person what failed when a worker cannot start or ends with an error. Do the same when it ends without its line of counts. Use one line for each worker. Then continue.

Call `atlas_count_ranges` again after the workers end. Tell the person how much work is left. A later run picks up the work that a worker leaves behind.

## Mark and resolve names

Repeat these steps until the reply of `atlas_lease_range` says `nothing_left`. Then stop.

1. Lease a range with `atlas_lease_range`. When its stage is `resolve`, go to step 4.
2. Mark each occurrence of each name in the text with `atlas_mark`. A name is a word or phrase that names one thing. A table name is one example and a business term is another.
3. Close the mark stage with `atlas_commit`.
4. Decide each item with `atlas_resolve`.
   - Match when a candidate is the thing the text means. Read more about a candidate with `atlas_get_entities`.
   - Create when no candidate is that thing. Write a description that tells it apart from others with the same name.
   - Match the existing entity when a create is refused because the entity exists.
   - Decide with the evidence you have and ask no one. A wrong match can be corrected later.
5. Close the resolve stage with `atlas_commit`.
6. Go to step 1.

Go to step 1 when a call is refused because the lease ended. Do the same when the file changed, is gone or cannot be read.

Correct what you find wrong.

- Use `atlas_revise` when a finished item has the wrong match.
- Use `atlas_merge_entities` when entities are the same thing.
- Use `atlas_edit_entity` when a label or a description is wrong. Use it also when an alias is missing.
