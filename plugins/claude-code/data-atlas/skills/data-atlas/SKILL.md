---
name: data-atlas
description: Record what sources and people say about data (meanings, codes, locations, links, derivations, rules) in a Data Atlas workspace, with a quote for each fact, and answer questions from it. Use when the user asks to read data documentation, catalogs, code or chats into the atlas, to record or change what a person says, or to ask what something means, where it is, how it is made, what it affects, or what is missing.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_read_source, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_read_words, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_write_graphs, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_ask, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_report, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_questions, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_settings, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_export
---

The atlas keeps facts. Each fact has evidence: a quote from a source. Sources and people are equal. The tools do the bookkeeping. Your job is to take text and put it into the schema.

Every tool takes `workspace`, a folder. Use the folder the user names. Else use `.atlas` in the project root.

## Read

Read only the sources the person supplies. Do not record table rows or cell values. Record what the data is, not the data.

1. Read each file with `atlas_read_source` (path, kind). Kind is an open list: catalog, code, document, transcript, or a new word. The result gives `source` (the version id) and `text`.
2. When a person tells you something, record their words with `atlas_read_words` (words, who, when). Their words are then a source like a file.
3. Write what the text says with `atlas_write_graphs`. Send a JSON-LD document with `"@context"` and `"@graph"`. Each entry of `@graph` is one statement: a named graph.
   - Its `prov:wasDerivedFrom` is an `oa:SpecificResource` with `oa:hasSource` set to the `source` id and an `oa:TextQuoteSelector` whose `oa:exact` is a quote copied from the text.
   - Its inner `@graph` holds what the quote says, with the vocabularies PROV-O, DCAT 3, SKOS, Web Annotation, Croissant and Dublin Core. Examples: a name is `rdfs:label`, a meaning is `skos:definition` or `skos:note`, a code is `skos:notation` in a `skos:inScheme`, a table is a `cr:recordSet` with `cr:field`, a derivation is `prov:wasDerivedFrom` with `prov:qualifiedDerivation`, a rule is `dct:conformsTo`.
   - Use one blank node label for one thing in all graphs of a call. Send back the `labels` from earlier results to refer to things again.
   - Put a person in as `{"@type": "prov:Person", "rdfs:label": name}` and use `prov:wasAttributedTo` on the statement.
   - A fact you made from other facts has no quote. Attribute it to `{"@type": "prov:SoftwareAgent"}` and list the input statements in `prov:wasDerivedFrom`.
   - If you cannot type something or cannot name it, keep it. Set `adms:status` to the unresolved statement state, atlas:statement-state/unresolved.
   - One quote, one statement. Do not join values. Do not pick a winner between sources.
4. Look at each graph's `outcome`. A refused graph gives `causes`. Fix it and write again, or tell the user. Show the user the `text` of each change and each new question.

## Change

People change facts with `atlas_write_graphs` too. Every change needs who, when and why, from the person's words.

- Revise: a new statement with `prov:wasRevisionOf` the old statement id and `prov:generatedAtTime`.
- Withdraw a statement or a source: `prov:wasInvalidatedBy` an activity with `prov:wasAssociatedWith`, `prov:endedAtTime` and `dct:description`.
- Dispute: an `oa:Annotation` with `oa:motivatedBy` `oa:assessing`, `oa:hasTarget`, `dct:creator`, `dct:created` and `oa:bodyValue`.
- Undo a withdrawal: an activity that `prov:used` the withdrawal activity.
- Answer a question: an annotation with `oa:motivatedBy` `oa:replying` that targets it.

If you are not sure which change the person meant, use `dry_run` and read the change `text` back to them.

## Ask

- `atlas_ask` (subject, view): views are meaning, code, location, links, derivation, impact, rules, history, disputes. `as_of` gives the answer at a past time. `policy` orders the values for this call only.
- Show every value with its sources. Values marked `unsettled` are not decided. Say so and show the question. Never drop a value.
- `atlas_report` (view): missing, failures, unread, untyped, questions, source-kinds, withdrawn.
- `atlas_questions` lists open questions. `atlas_settings` reads or changes a setting. `atlas_export` gives the whole atlas as JSON-LD.

Any text below names the sources or the question.

---
`$ARGUMENTS`
---
