---
name: data-atlas
description: Extract RDF data from documents into Data Atlas. Use when the user asks to survey a folder or repository for Data Atlas or to find which things its files mention.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_list_inventory, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_list_ranges, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_read_range, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_mark, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_resolve, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_commit, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_revise, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_get_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_merge_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_edit_entity
---

## Survey

1. Survey the location with `atlas_list_inventory`.
2. Name each path in `unopened` to the person. Data Atlas has nothing new from these paths until the person opens them and you survey the location again.

## Workers

You may start `data-atlas:atlas-worker` subagents with the Agent tool. Each one marks and resolves the names in the ranges that you give it.

Call `atlas_list_ranges` before you start workers. Tell the person in plain words how much work is left. For example, say that 12 ranges wait to be marked.

The person chooses how many workers run at one time. Ask the person for that number when the person has not given one.

Give each worker its ranges as R ids in the message that starts it. You choose how many ranges a worker gets. Give each range to one worker only.

Tell the person what failed when a worker cannot start or ends with an error. Use one line for each worker. Then continue.

Call `atlas_list_ranges` again after the workers end. Tell the person how much work is left. Give the ranges that a worker left behind to a new worker.

## Mark and resolve names

Without workers, your ranges are the ones that `atlas_list_ranges` lists.

Do these steps for each range that you have. Then stop.

1. Read the range with `atlas_read_range`. When its stage is `resolve`, go to step 4. When its stage is `done`, take your next range.
2. Mark each place where the text has a name with `atlas_mark`. Send all the Text Directives of the range in one call. A name is a word or phrase that names one thing. A table name is one example and a business term is another. All marks of one name in the range are one mention. The quotes of a mention are the exact texts of its marks, as a set. One directive that does not match exactly one place fails the whole call, and the call marks nothing. Correct each directive that the error names and send all directives again.
3. Close the mark stage with `atlas_commit`.
4. Resolve each mention with `atlas_resolve`: say which entity it means. One resolution covers the mention. Each resolution has a `kind`.
   - Send kind `match` when a candidate is the thing the text means. Read more about a candidate with `atlas_get_entities`.
   - Send kind `create` when no candidate is that thing. Write a description that tells it apart from others with the same name. A create with the label and the description of an entity fails the whole call. Match the mention to the entity that the error names and send all resolutions again.
   - Resolve each mention with the evidence you have and ask no one. A wrong match can be corrected later.
5. Close the resolve stage with `atlas_commit`. The commit fails when a mention has no resolution. Then go to step 4 for the mentions that the error names.
6. Go to step 1 with your next range.

Correct what you find wrong.

- Use `atlas_revise` when a mention of a finished range has the wrong match.
- Use `atlas_merge_entities` when entities are the same thing.
- Use `atlas_edit_entity` when a label or a description is wrong. Use it also when an alias is missing.
