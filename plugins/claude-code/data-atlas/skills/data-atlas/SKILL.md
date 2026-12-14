---
name: data-atlas
description: Record what sources and people say about data (meanings, codes, locations, links, derivations, rules) in a Data Atlas workspace, with a quote for each fact, and answer questions from it. Use when the user asks to read data documentation, catalogs, code or chats into the atlas, to record or change what a person says, or to ask what something means, where it is, how it is made, what it affects, or what is missing.
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_read_source, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_read_words, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_write_graphs, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_ask, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_report, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_questions, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_settings, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_export
---

The atlas keeps facts. Each fact has evidence: a quote from a source. Sources and people are equal. The tools do the bookkeeping. Your job is to take text and put it into the schema.

Every tool takes `workspace`, a folder. Use the folder the user names. Else use `.atlas` in the project root.

## Read

Read only the sources the person supplies. Do not record table rows or cell values. Record what the data is, not the data.

In a workspace that already holds facts, run `atlas_report` with view `links` first. For each link marked "no quote" or "quote does not name", find the line that states it and write the link again with that quote. If no line states it, withdraw the link.

1. Read each file with `atlas_read_source` (path, kind, identifier). Kind is an open list: catalog, code, document, transcript, or a new word. Set `identifier` to the path as the person names it, relative to the project. Use the same identifier when you read the file again. The result gives `source` (the version id) and `text`.
   Register every source the owner offers or lists that you do not read now with `atlas_offer_sources` (identifiers, reason). The read report then lists it as skipped. Read each file by its own path: a pattern such as docs/*.md is refused.
2. When a person tells you something, record their words with `atlas_read_words` (words, who, when). Their words are then a source like a file.
3. Write what the text says with `atlas_write_graphs`. Send a JSON-LD document with `"@context"` and `"@graph"`. The atlas uses its own context, so `"@context"` can be any value. Use these prefixes: prov, dcat, skos, oa, adms, dct, schema, cr, owl, rdf, rdfs, xsd, atlas. Each entry of `@graph` is one statement: a named graph.
   - Its `prov:wasDerivedFrom` is an `oa:SpecificResource` with `oa:hasSource` set to the `source` id and an `oa:TextQuoteSelector` whose `oa:exact` is a quote copied from the text.
   - A time offset in a transcript, such as 00:12:05, is a place in the source, not a date. Add a second selector next to the quote: an `oa:FragmentSelector` with `rdf:value` "t=00:12:05" and `dct:conformsTo` http://www.w3.org/TR/media-frags/ as a plain string. Evidence rows show it as `at`.
   - Its inner `@graph` holds what the quote says, with the vocabularies PROV-O, DCAT 3, SKOS, Web Annotation, Croissant and Dublin Core. Examples: a name is `rdfs:label`, a meaning is `skos:definition`, a remark around a meaning is `skos:note` or `skos:scopeNote`, a code is `skos:notation` in a `skos:inScheme`, a table is a `cr:recordSet` with `cr:field`, a derivation is `prov:wasDerivedFrom` with `prov:qualifiedDerivation`, where a meaning is held is `prov:wasDerivedFrom` from the meaning to the table or field, a rule is `dct:conformsTo`.
   - Use one blank node label for one thing in all graphs of a call. Send back the `labels` from earlier results to refer to things again. When you read a source again, send the same graphs with the same labels. Graphs that did not change come back `unchanged` and add nothing.
   - An owner is `prov:wasAttributedTo` on the thing, inside the inner `@graph`. Put the owner in as a `prov:Organization` or `prov:Person` with `rdfs:label`.
   - A dataset needs both types: `"@type": ["dcat:Dataset", "schema:Dataset"]`. The tool refuses a `dcat:Dataset` without `schema:Dataset`.
   - Write times as plain strings, such as `"2026-12-04T08:00:00Z"`. When a source gives the date a fact was said or written, such as a meeting date or a document date, put it on the statement as `prov:generatedAtTime`, not only in the value text. When a whole file has one date, also pass it as `when` to `atlas_read_source`. Never invent a date. Write terms such as `"oa:questioning"` as plain strings.
   - Put a person in as `{"@type": "prov:Person", "rdfs:label": name}` and use `prov:wasAttributedTo` on the statement.
   - A fact you made from other facts has no quote. Attribute it to `{"@type": "prov:SoftwareAgent"}` and list the input statements in `prov:wasDerivedFrom`. A link is the exception: see the next point.
   - No line, no link. A link is a derivation, a step's input (`prov:used`), a step's output (`prov:wasGeneratedBy`) or where a meaning is held. Every link carries the quoted line, from the file or the person, that states it, also a link you propose: put the quote next to the input statements in `prov:wasDerivedFrom`. The atlas refuses a link without a quote or with a quote that is not in the source. A false link is worse than a gap: leave the gap and the atlas asks. Quote the line that names the input. When the target and the input are on different lines, give one `oa:SpecificResource` per line in `prov:wasDerivedFrom`. Answers mark a link whose quotes do not name its input.
   - Record a step's inputs and outputs only from lines that state them, every table it reads, joins included. A step that inserts into a table from that same table is a step on that table: input and output are the same table, never a load from elsewhere. If unsure, record what the lines state and raise a question. Never guess an input.
   - If you cannot type something or cannot name it, keep it. Set `adms:status` to the unresolved statement state, atlas:statement-state/unresolved.
   - One quote, one statement. Do not join values. Do not pick a winner between sources.
4. Cite and question as the next two sections say.
5. Look at each graph's `outcome`. A refused graph gives `causes` and `reasons`. Fix it and write again, or tell the user. Show the user the `text` of each change and each new question.

## Cite

When the text says where a fact came from, record it on the statement, next to `prov:wasDerivedFrom`.

- `prov:wasQuotedFrom`: the source that the text cites for this fact.
- `prov:hadPrimarySource`: the first source of the fact, when the text names it.
- If you read the cited source, use its `source` id.
- If you did not read it, name it as a thing in the inner `@graph`: `{"@id": "_:cited", "rdfs:label": "audit_log.csv", "dct:identifier": "audit_log.csv"}`. Point `prov:wasQuotedFrom` at `_:cited`. The `unread` report then lists it.

```json
{
  "@id": "_:s1",
  "prov:wasDerivedFrom": {"@type": "oa:SpecificResource", "oa:hasSource": "<source id>",
    "oa:hasSelector": {"@type": "oa:TextQuoteSelector", "oa:exact": "Row counts are in audit_log.csv"}},
  "prov:wasQuotedFrom": "_:cited",
  "@graph": [
    {"@id": "_:counts", "rdfs:label": "Row counts"},
    {"@id": "_:cited", "rdfs:label": "audit_log.csv", "dct:identifier": "audit_log.csv"}
  ]
}
```

## Raise a question

Raise a question when the text names a thing and does not say what it is, when a cited source was not read, or when you cannot tell which thing a name means. Do not guess.

A question is a statement of its own. It has no quote. Attribute it to `{"@type": "prov:SoftwareAgent"}`. Its `prov:wasDerivedFrom` is the statement that shows the doubt. Its `adms:status` is atlas:statement-state/unresolved. Its inner `@graph` holds an `oa:Annotation` with `oa:motivatedBy` `"oa:questioning"`, `dct:subject` the unknown thing, `oa:hasTarget` the quote that shows it, `oa:bodyValue` the ask in plain words, and `dct:type` the kind of ask: a node with a `skos:notation` such as access, origin or any other word that fits.

```json
{
  "@id": "_:q1",
  "prov:wasAttributedTo": {"@type": "prov:SoftwareAgent"},
  "prov:wasDerivedFrom": "_:s1",
  "adms:status": "atlas:statement-state/unresolved",
  "@graph": [
    {"@id": "_:q1-ask", "@type": "oa:Annotation", "oa:motivatedBy": "oa:questioning",
     "dct:subject": "_:zqx", "oa:hasTarget": "_:q1-at",
     "oa:bodyValue": "What is ZQX?", "dct:type": {"skos:notation": "meaning"}},
    {"@id": "_:q1-at", "oa:hasSource": "<source id>",
     "oa:hasSelector": {"@type": "oa:TextQuoteSelector", "oa:exact": "ZQX"}}
  ]
}
```

When another source shows the same doubt, raise it from that source too, with the same `dct:subject`. The atlas keeps one open question per thing. Show the user each new question.

When a person answers, record their words with `atlas_read_words`. Write the fact with a quote from their words. In the same graph, add a reply: an `oa:Annotation` with `oa:motivatedBy` `"oa:replying"`, `oa:hasTarget` the question annotation (`_:q1-ask`, from `labels`), `dct:creator` the person, `dct:created` and `adms:status` atlas:statement-state/resolved.

## Change

People change facts with `atlas_write_graphs` too. Every change needs who, when and why, from the person's words.

- Revise: a new statement with `prov:wasRevisionOf` the old statement id and `prov:generatedAtTime`.
- Withdraw a statement or a source: `prov:wasInvalidatedBy` an activity with `prov:wasAssociatedWith`, `prov:endedAtTime` and `dct:description`.
- Dispute: an `oa:Annotation` with `oa:motivatedBy` `oa:assessing`, `oa:hasTarget`, `dct:creator`, `dct:created` and `oa:bodyValue`.
- Undo a withdrawal: an activity that `prov:used` the withdrawal activity.
- Replace your own statement: when a statement you wrote yourself (attributed to `{"@type": "prov:SoftwareAgent"}`) was wrong and you write a better one, withdraw the old one in the same call. Use its statement id from `labels`. The withdrawal is its own statement attributed to `{"@type": "prov:SoftwareAgent"}`, with the new statement in its `prov:wasDerivedFrom`, and `dct:description` says what replaced it. A question about only withdrawn statements closes. Never withdraw what a person or a source said: raise a question instead.

If you are not sure which change the person meant, use `dry_run` and read the change `text` back to them.

## Ask

- `atlas_ask` (subject, view): views are profile, meaning, code, location, links, derivation, impact, rules, history, disputes. Use `profile` when the user asks about a thing in general. Its rows each have a `part`: meaning, system, tables, owner, access, origin, rules. `missing` names the parts that no source gives. The atlas raises a question for them. `derivation` follows each chain at any depth, through a table's fields, to the code and its inputs; a meaning row's `lineage` lists the same chain. `missing` names each step that no source read, and the atlas raises one question for it. Each step names its thing and inputs as table.field, `via` the activity, its `description` and `logic`. Show the chain step by step and say where it stops. Fields of the same name in other tables are not links: the gap lists them with their own chains. Only a source or the owner's words can link one. When a table's chain stops, look in the offered sources for the code that writes it and read it. If it is not offered, register it with `atlas_offer_sources`. `as_of` gives the answer at a past time. `policy` orders the values for this call only.
- Show every value with its sources. `unsettled` means an open question touches this value: the sources disagree and no one has decided, a time is missing, or another open question. Every value in one conflict carries it, whatever the source. Say so and show the question. Never drop a value. Show each meaning's `notes`, and the answer's `notes`, as context with their sources.
- `atlas_report` (view): read, missing, failures, unread, untyped, questions, source-kinds, withdrawn, links. `read` lists the sources the atlas read. `links` lists every link with its quote, links with no quote first, and marks a quote that does not name its input.
- `atlas_questions` lists open questions, each with its kind and ask. `atlas_settings` reads or changes a setting. When the owner says to trust some people first on a topic, set `authority`: a list of `{"topic": ..., "people": [...]}`. Before you set it, look up each person as the atlas holds them and use that label or identifier. If several fit, ask the owner which one. The answer lists `unmatched_people` and `unmatched_topics`: tell the owner about each. A rule covers a thing whose `dct:subject` is a `skos:Concept` with that `skos:prefLabel` or identifier, or a concept under it by `skos:broader`. Remove a rule to restore the default order.
- When a person or source says where a meaning is held or read from, write `prov:wasDerivedFrom` from the meaning's `skos:Concept` to each table or field they name, with the quote and the speaker. A table is enough when they name no column. When no one says it but the evidence points to a field, write the same link as its own statement attributed to `{"@type": "prov:SoftwareAgent"}`, with the evidence statements and the quoted line that points to the field in its `prov:wasDerivedFrom`. Do not ask about each one: the atlas asks the owner one question for all proposed links, and `atlas_questions` lists each with its evidence. The owner confirms all with a reply whose `adms:status` is atlas:statement-state/resolved, rejects all with atlas:statement-state/rejected, or rejects one by withdrawing that statement. A rejected or withdrawn link is never counted again, so do not propose it again. `dct:subject` is for topics only, never for where a meaning is held.
- When the owner or a source puts a term under a topic, write `dct:subject` from the term to a `skos:Concept` with that `skos:prefLabel`, with a quote. When a topic sits under another, write `skos:broader`. When the owner sets an authority topic, tag the terms they name and the terms sources place in it. Then propose tags yourself: for each authority topic, find terms whose evidence points to it, such as a term defined in a document or schema of that topic, or used by people of that topic. Write each tag as its own statement attributed to `{"@type": "prov:SoftwareAgent"}`, with the evidence quote. Do not ask about each term: the atlas asks the owner one question per topic, and `atlas_questions` lists the terms with their evidence. The owner confirms all with a reply whose `adms:status` is atlas:statement-state/resolved, rejects all with atlas:statement-state/rejected, or rejects one term by withdrawing that tag statement. A rejected or withdrawn tag is never counted again, so do not propose it again. Setting `proposed_topics`: count (default) lets proposed tags rank before the owner confirms; ignore does not. `atlas_export` gives the whole atlas as JSON-LD.

Any text below names the sources or the question.

---
`$ARGUMENTS`
---
