---
name: data-atlas
description: Survey a folder or repository for Data Atlas, mark the names in its text files, and resolve each name to the thing it means. Use when the user asks to survey a location for Data Atlas, or to find which things its files mention.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_inventory_list, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_inventory_tag, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_lease_range, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_mark, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_resolve, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_commit, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_revise, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_status, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_get_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_merge_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_edit_entity
---

## Survey

1. `atlas_inventory_list` (location) adds the files at the location to the inventory and lists the ones that have no reason yet. Call it again to pick up new and changed files; the earlier files keep their reasons, and a changed file gets new ranges to mark while its old mentions stay. A file that is gone or ignored keeps its records and is no longer asked for.
2. `atlas_inventory_tag` (location, tags) gives each listed entry its reason. Repeat until it returns `done`.

## Workers

You may start `data-atlas:atlas-worker` subagents with the Agent tool. Each one runs the steps of Mark and resolve names until no range is left to lease, and its final line gives counts of what it did.

Before you start workers, call `atlas_status` and tell the person the work left in plain words, for example: 12 ranges to mark, 3 waiting for resolve, 1 file changed.

When a worker cannot start, ends with an error, or ends without its counts line, tell the person what failed, in one line for each worker. Then continue.

After the workers end, call `atlas_status` and show the person the work left. Work a worker leaves behind is picked up by a later run.

## Mark and resolve names

`atlas_status` () returns counts of work: ranges not leased, held, waiting for resolve and done, and files changed or missing since the survey. A count is a number; it does not list the work.

Repeat these steps until `atlas_lease_range` refuses because no range is left to lease. Then stop.

1. `atlas_lease_range` () returns a range: its R id, its stage, the absolute path of its file and its text. At stage `resolve` it also gives the range's items; go to step 4. The lease is the permission to write to that range. Each successful call on the range renews it.
2. `atlas_mark` (range, directives) marks each occurrence of a name in the range's text. A name is a word or phrase that names one thing, such as a table, a column, a file, a system or a business term. A directive is a Text Directive, `text=[prefix-,]start[,end][,-suffix]`, each term percent-encoded (encode white space, `%`, `-`, `,`, `&`, `"`, `<`, `>` and `` ` ``; a letter such as ã may stay as it is). It must match exactly one place in the range: add a prefix or a suffix to tell occurrences apart. The marked text must not begin or end with white space; put spaces in the prefix or suffix. Mark each occurrence. The reply has one M item per name, with its quotes and the candidate entities found for it. Call it again for more names; an empty list marks nothing.
3. `atlas_commit` (range) closes the mark stage. Only the marks of a committed range count. If the lease ends first, the range goes back to the queue and is marked again from the start.
4. `atlas_resolve` (range, decisions) says which thing each item is. Each decision is one of:
   ```json
   {"match":{"item":"M41","entity":"Q7"}}
   ```
   ```json
   {"create":{"item":"M42","label":"ledger","description":"database table of postings"}}
   ```
   Match when a candidate is the thing the text means; read more about a candidate with `atlas_get_entities`. Create when none is: give a label and a description that tells the thing apart from others with the same name. A create with the label and description of an existing entity is refused, and the error gives that entity's id: match it instead. Decide with the evidence you have and ask no one; a wrong match is fixed later. Call it again to decide more items, or to change a decision. The reply lists the items still undecided.
5. `atlas_commit` (range) closes the resolve stage. It is refused while an item has no decision from this lease. If the lease ends first, the entities and mentions stay, and the next worker decides every item of the range again.
6. Go to step 1.

When a call on a range is refused because the lease ended or the file changed or is gone, go to step 1: `atlas_lease_range` gives another range.

When a finished item's match is wrong, correct it with `atlas_revise` (decisions), such as `{"decisions":[{"match":{"item":"M41","entity":"Q9"}}]}`.

`atlas_get_entities` (entities) returns the label, description and aliases of each entity id, such as a candidate. A merged id returns the entity it was merged into, with `redirected_from`.

When two entities are the same thing, merge them: `atlas_merge_entities` (entities) takes the two ids, such as `{"entities":["Q7","Q9"]}`. The lower id is kept, and the other id leads to it.

When a label or a description is wrong, or an alias is missing, edit the entity: `atlas_edit_entity` (entity, label, description, aliases) changes only the fields you send, such as `{"entity":"Q7","description":"table of customer accounts in billing"}`. The aliases you send are added to the ones it has, and a replaced label becomes an alias.
