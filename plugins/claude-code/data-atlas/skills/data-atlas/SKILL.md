---
name: data-atlas
description: Extract RDF data from documents into Data Atlas. Use when the user asks to ingest a folder or repository for Data Atlas or to find which things its files mention.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_ingest_location, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_list_pending_ranges, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_read_range, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_mark_range, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_list_unresolved_mentions, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_search_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_create_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_resolve_mentions, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_revise_resolutions, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_get_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_get_mentions, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_merge_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_edit_entity
---

## Ingest

Ingest the root folder with `atlas_ingest_location`. When `new_ranges` is 0, these files are already ingested and the call made no new work.

## Workers

You may start `data-atlas:atlas-worker` subagents with the Agent tool. Each one marks and resolves the names in the ranges that you give it.

Call `atlas_list_pending_ranges` with the root folder before you start workers. Tell the person in plain words how much work is left. For example, say that 12 ranges wait to be marked.

The person chooses how many workers run at one time. Ask the person for that number when the person has not given one.

Give each worker its ranges as R ids in the message that starts it. You choose how many ranges a worker gets. Give each range to one worker only.

Tell the person what failed when a worker cannot start or ends with an error. Use one line for each worker. Then continue.

Call `atlas_list_pending_ranges` again after the workers end. Tell the person how much work is left. Give the ranges that a worker left behind to a new worker.

## Mark and resolve names

Without workers, your ranges are the ones that `atlas_list_pending_ranges` lists.

Do these steps for each range that you have. Then stop.

1. Read the range with `atlas_read_range`. When its stage is `resolve`, go to step 3. When its stage is `done`, take your next range.
2. Mark each place where the text has a name with `atlas_mark_range`. A name is a word or phrase that names one thing. A table name is one example and a business term is another. Send all the Text Directives of the range in one call, in `marks`: the R id in `range`, the list in `directives`, and `complete` true. When the range has no name, send null for `directives`. All marks of one name in the range are one mention. One directive that does not match exactly one place fails the whole call, and the call marks nothing. Correct each directive that the error names and send all directives again.
3. List the mentions that have no entity with `atlas_list_unresolved_mentions`. Each mention has its quotes and its candidates. The quotes are the exact texts of its marks. When the list is empty, take your next range.
4. Choose the entity that each mention means.
   - Take a candidate when it is the thing the text means. Read more about a candidate with `atlas_get_entities`.
   - Look for the entity with `atlas_search_entities` when no candidate is that thing.
   - Create the entity with `atlas_create_entities` when Data Atlas does not have it. Write a description that tells it apart from others with the same name. A new entity with the label and the description of an entity fails the whole call. Use the entity that the error names, and send the other new entities again.
   - Choose with the evidence you have and ask no one. A wrong resolution can be corrected later.
5. Resolve the mentions with `atlas_resolve_mentions`: send each M id with the Q id of its entity. The reply lists the mentions that are still unresolved. When it lists none, the range is done. When it lists some, go to step 4 for them.
6. Go to step 1 with your next range.

Correct what you find wrong.

- Use `atlas_revise_resolutions` when a mention of a range that is done has the wrong entity. `atlas_get_mentions` gives the M id of the mention.
- Use `atlas_merge_entities` when entities are the same thing.
- Use `atlas_edit_entity` when a label or a description is wrong. Use it also when an alias is missing.
