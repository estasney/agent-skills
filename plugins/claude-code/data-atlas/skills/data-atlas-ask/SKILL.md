---
name: data-atlas-ask
description: Answer what a name means or where it is used, from what Data Atlas has recorded. Use when the person asks what a name, term, table, column, file or system means, what it is, or where it is used or mentioned.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_search_entities, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_get_mentions
---

Answer from what Data Atlas has recorded. Do not survey, mark or resolve, and do not start workers.

1. `atlas_search_entities` (search) with the name the person asked about, such as `{"search":"account"}`. Each result has an id, a label, a description and `match`, the label or alias that was found. A result is an exact match when its `match` is the name you searched for, apart from case and white space. When the first result is an exact match, every result is one.
2. When there is exactly one result and it is an exact match, answer with its description. Then call `atlas_get_mentions` (entities) with its id, such as `{"entities":["Q7"]}`, and cite each mention as `file:line` with its quote.
3. When there is more than one result, or no result is an exact match, say what is recorded and ask "Did you mean one of these?". List each result with its label and its description. When the person picks one, answer as in step 2.
4. When there is no result, say that Data Atlas has recorded nothing with that name.
