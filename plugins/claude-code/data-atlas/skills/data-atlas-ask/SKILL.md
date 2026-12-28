---
name: data-atlas-ask
description: Answer from Data Atlas what a name means and where it is used. Use when the person asks what a name or a term means. The name can belong to a table, a column, a file or a system. Use it also when they ask where a name is mentioned.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_search_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_get_mentions
---

Answer from what Data Atlas has recorded. Do not survey. Do not mark or resolve names. Do not start workers.

1. Search for the name the person asked about with `atlas_search_entities`.
2. When the only result has that name as its `name`, answer with its description. Then call `atlas_get_mentions` for it. Cite each place where it is mentioned as `file:line` with its quote.
3. When there is more than one result, ask "Did you mean one of these?". Ask it too when the only result has another name. List each result with its label and its description. When the person picks one, answer as in step 2.
4. When there is no result, say that Data Atlas has recorded nothing with that name.
