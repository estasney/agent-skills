---
name: data-atlas
description: Extract RDF data from documents into Data Atlas. Use when the user asks to ingest a folder or repository for Data Atlas or to find which things its files mention.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_ingest_location, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_list_pending_ranges, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_read_range, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_mark_range, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_list_unresolved_mentions, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_search_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_create_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_resolve_mentions, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_get_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_get_mentions, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_merge_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_edit_entity
---

## Ingest

Ingest the root folder with `atlas_ingest_location`. `new_ranges` 0 means that the files were already ingested.

## Workers

You may start `data-atlas:atlas-worker` subagents with the Agent tool. Each one marks and resolves the names in the ranges that you give it.

1. Call `atlas_list_pending_ranges` with the root folder. Tell the person how much work is left.
2. Ask the person how many workers run at one time, when the person has not said.
3. Give each worker its ranges as R ids in the message that starts it. You choose how many. Give each range to one worker only.
4. When a worker cannot start or ends with an error, tell the person in one line. Then continue.
5. After the workers end, call `atlas_list_pending_ranges` again. Tell the person how much work is left. Give the ranges that are left to a new worker.

## Mark and resolve names

Without workers, your ranges are the ones that `atlas_list_pending_ranges` lists.

Do these steps for each of your ranges. Then stop.

1. Read the range with `atlas_read_range`. Stage `resolve`: go to step 3. Stage `done`: take your next range.
2. Mark each name in the text with `atlas_mark_range`. A name is a word or phrase that names one thing, such as a table or a business term. Send all directives of the range in one call with `complete` true. Send null for `directives` when the range has no name. When the call fails, correct the directives that the error names and send all of them again.
3. List the unresolved mentions with `atlas_list_unresolved_mentions`. When the list is empty, take your next range.
4. Choose the entity that each mention means.
   - Take a candidate when it is the thing the text means. `atlas_get_entities` tells more about a candidate.
   - Search with `atlas_search_entities` when no candidate is that thing.
   - Create the entity with `atlas_create_entities` when Data Atlas does not have it. Write a description that tells it apart from others with the same name. When the call fails, use the entity that the error names and send the other new entities again.
   - Choose with the evidence you have and ask no one. A wrong resolution can be corrected later.
5. Resolve the mentions with `atlas_resolve_mentions`. When the reply lists unresolved mentions, go to step 4 for them.
6. Take your next range.

Correct what you find wrong.

- A mention has the wrong entity: call `atlas_resolve_mentions` again, also for a range that is done. `atlas_get_mentions` gives the M id.
- Entities are the same thing: call `atlas_merge_entities`.
- A label or a description is wrong, or an alias is missing: call `atlas_edit_entity`.
