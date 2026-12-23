---
name: data-atlas-ask
description: Answer what a name means or where it is used, from what Data Atlas has recorded. Use when the person asks what a name, term, table, column, file or system means, what it is, or where it is used or mentioned.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_search_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_get_mentions
---

Answer from what Data Atlas has recorded. Do not survey, mark or resolve, and do not start workers.

1. Search for the name the person asked about with `atlas_search_entities`.
2. When there is one result and its `match` is that name, answer with its description. Then call `atlas_get_mentions` for it and cite each mention as `file:line` with its quote.
3. When there is more than one result, or the only result has another name, say what is recorded and ask "Did you mean one of these?". List each result with its label and its description. When the person picks one, answer as in step 2.
4. When there is no result, say that Data Atlas has recorded nothing with that name.
