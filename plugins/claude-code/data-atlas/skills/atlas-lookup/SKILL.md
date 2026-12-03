---
name: atlas-lookup
description: Answer a question about data, or write a SQL query, from a data atlas - cited claims about systems, datasets, fields, processes, lineage, rules such as soft-delete filters, and the business meaning of fields. Use when asked where a column comes from, which process populates a table, which columns a service needs, which upstream systems are in use, which columns hold the same data, which filters a query must apply, or to write SQL against datasets that an atlas describes.
argument-hint: "[question]"
allowed-tools: mcp__plugin_data-atlas_agent-skills__atlas_find, mcp__plugin_data-atlas_agent-skills__atlas_about, mcp__plugin_data-atlas_agent-skills__atlas_upstream, mcp__plugin_data-atlas_agent-skills__atlas_downstream, mcp__plugin_data-atlas_agent-skills__atlas_rules, mcp__plugin_data-atlas_agent-skills__atlas_query, mcp__plugin_data-atlas_agent-skills__atlas_schema
---

# Use a data atlas

An atlas holds claims about data. Each claim has a state and a citation. Answer from the claims, and show the user what each fact rests on.

<optional_user_argument>
`$ARGUMENTS`
</optional_user_argument>

Pass the atlas directory as `atlas_dir` to every atlas tool. If you do not know it, ask the user. An atlas directory holds `claims/`, `verdicts/` and `readings/`. All tools here only read.

## Claim states

1. upheld: a verifier reproduced it from the source. Prefer these.
2. unverified: an extractor or a script stated it.
   1. A claim that a script produced from a catalog import stays unverified, because no model reviews it. It is exact as catalog metadata. Use it as reliable for what the catalog reports: datasets, fields, types, descriptions and foreign keys.
   2. A claim that an extractor produced and no verifier reviewed: use it, and say that it is unverified.
3. contested: claims disagree. Show each side with its citation. Do not choose one without evidence.
4. stale: the source changed after the claim, or a newer catalog import replaced it. Say so.
5. rejected: never use it.

## Steps

1. Find the things. Call `atlas_find` with each name in the question. A name can match several keys. Choose by system and path, or ask the user.
2. Read what is known. Call `atlas_about` with each key: declarations, names, descriptions, meanings, accesses, gaps.
3. Follow the lineage. Call `atlas_upstream` for where data comes from. Call `atlas_downstream` for what is derived from it. A gap on a thing means the trace stops there.
4. For a query, get the rules. Call `atlas_rules` for each dataset the query reads. Apply each rule with status required in the query, and name it. A rule that holds needs no filter.
5. For a question that no tool above answers, call `atlas_schema`, then `atlas_query` with read-only SQL on the index. Some questions that need it: the same concept stored in several fields, the processes of one codebase and the fields they read, the systems that a set of datasets derive from.
6. Write the SQL in the dialect of the system that holds the datasets. Spell names as the atlas spells them.

## Answer

1. State the answer first.
2. For each fact you use, give its state and its citation: the document and lines, or who reported it.
3. Say what the atlas does not know: a thing it does not hold, a gap, a trace that stops, a field with no meaning. Do not fill the hole with a guess. If an answer needs the data itself, say so and ask the user before you read it.
