---
name: atlas-lookup
description: Answer a question about data, or write a SQL query, from a data atlas - cited claims about systems, datasets, fields, processes, lineage, rules such as soft-delete filters, and the business meaning of fields. Use when asked where a column comes from, which process populates a table, which columns a service needs, which upstream systems are in use, which columns hold the same data, which filters a query must apply, or to write SQL against datasets that an atlas describes.
argument-hint: "[question]"
allowed-tools: mcp__plugin_data-atlas_agent-skills__atlas_locate, mcp__plugin_data-atlas_agent-skills__atlas_find, mcp__plugin_data-atlas_agent-skills__atlas_about, mcp__plugin_data-atlas_agent-skills__atlas_upstream, mcp__plugin_data-atlas_agent-skills__atlas_downstream, mcp__plugin_data-atlas_agent-skills__atlas_rules, mcp__plugin_data-atlas_agent-skills__atlas_query, mcp__plugin_data-atlas_agent-skills__atlas_schema
---

# Use a data atlas

An atlas holds claims about data. Each claim has a state and a citation. Answer from the claims, and show the user what each fact rests on.

<optional_user_argument>
`$ARGUMENTS`
</optional_user_argument>

First call `atlas_locate` with the absolute path of your working directory. Pass the directory that it returns as `atlas_dir` to every other atlas tool. If it says the atlas is new and empty, tell the user to build it with the atlas-build skill. The other tools only read.

## Claim states

1. upheld: a verifier reproduced or upheld it from the source. Prefer these.
2. unverified: no verifier judged it. The state names the producer of the claim.
   1. `unverified by script`: exact catalog metadata, although no model reviews it. Rely on it for datasets, fields, types, descriptions and foreign keys.
   2. `unverified by agent` and an agent name, such as `atlas-extractor` or `atlas-verifier`: an agent read it in the cited source. Use it, and say that it is unverified.
   3. A citation `reported by`: a person stated it. Use it, and name who reported it.
3. contested: verifiers disagree on the claim. Show the claim with its citation and say that it is contested.
4. stale: the cited text is gone from the source. A stale claim is history, not a fact. Do not use it in an answer or a query. You can say that the atlas once held it.
5. rejected: never use it. `atlas_about` leaves rejected claims out and gives their count.

A state that a person decided names the person. Name the person when you use the claim.

## Steps

1. Find the things. Call `atlas_find` with each name in the question. A space, `_` and `-` match each other. If a name matches several keys, choose by system and path, or ask the user.
2. Call `atlas_about` with each key. For a dataset it also lists the fields, with their types, that a query needs, and the relationships of its fields, which give the join paths.
3. Follow the lineage with `atlas_upstream` and `atlas_downstream`. A gap means the trace stops there.
4. For a query, call `atlas_rules` for each dataset it reads. Apply each `required` rule in the query, and name it.
5. For a question that these tools do not answer, call `atlas_schema` once, then `atlas_query`. Such questions include the same concept stored in several fields, and the processes of a codebase with the fields they read.
   1. `atlas_query` runs one select statement on the index tables and the view that `atlas_schema` lists. No other table is readable.
   2. A statement has a time limit. A statement that runs longer is stopped. Filter by key, and give a recursive common table expression a condition that ends it.
   3. Put each value, such as a key, a claim state or a name pattern, in `parameters`, and name it in the statement as `:name`, as in `select kind from thing where key = :key` with `parameters` `{"key": "system:shop"}`. The statement holds no quoted text: the tool refuses a single quote, and the index reads a double-quoted word only as a name.
6. Write the SQL in the dialect of the system that holds the datasets. Spell names as the atlas spells them.

## Answer

1. State the answer first.
2. For each fact you use, give its state and its citation.
3. Say what the atlas does not know: a thing it does not hold, a gap, a trace that stops, a field with no meaning. Do not fill it with a guess. If an answer needs the data itself, say so and ask the user before you read it.
