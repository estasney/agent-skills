---
name: data-atlas
description: Record what sources and people say about data (meanings, codes, locations, links, derivations, rules) in a Data Atlas workspace, with a quote for each fact, and answer questions from it. Use when the user asks to read data documentation, catalogs, code or chats into the atlas, to record or change what a person says, or to ask what something means, where it is, how it is made, what it affects, or what is missing.
---

The atlas keeps facts. Each fact has evidence: a quote from a source. Sources and people are equal. The tools do the bookkeeping. Your job is to fill in forms from the text. Each write tool takes a list of forms. A form takes only its own fields: a field that is not on the form, or a value it does not allow, is refused before anything is written.

Every tool takes `workspace`, a folder. Use the folder the user names. Else use `.atlas` in the project root.

## Read

Read only the sources the person supplies. Do not record table rows or cell values. Record what the data is, not the data.

In a workspace that already holds facts, run `atlas_report` with view `links` first. For each link marked "no quote" or "quote does not name", find the piece that states it and write the link again with that piece. If no line states it, withdraw the link.

1. Read each file with `atlas_read_source` (path, kind, identifier). A relative path is read from the folder that holds the workspace. Kind is an open list: catalog, code, document, transcript, or a new word. Set `identifier` to the path as the person names it, relative to the project. Use the same identifier when you read the file again. The result gives `source` (the version id) and `pieces`: the source cut into numbered pieces (a turn in a transcript, a paragraph in a document, a line of code). Name a piece as identifier#number, such as metrics-review.md#14.
   Register every source the owner offers or lists that you do not read now with `atlas_offer_sources` (identifiers, reason). The read report then lists it as skipped. Read each file by its own path: a pattern such as docs/*.md is refused.
2. When a person tells you something, record their words with `atlas_read_words` (words, who, when). Their words are then a source like a file.
3. Fill one form per piece. You only pick: every value must point at something that exists, else nothing in the call is written. A value is a piece id, words in that piece, a stored thing (by name or id), or a value from the form's fixed list. The atlas takes the quote, the speaker, the time and the date from the piece. Every form has `piece`. Add `cites` for sources the piece cites, and `primary` for the first source it names: a read source or words in the piece. Set `unsure` when you cannot type or name something. A thing, link or comment you made from other facts has `based_on` (statement ids) in place of `piece`.
   - `atlas_record_meaning`: what the piece says about a `term`; the piece is stored as that text, and for every other known term it names. `aliases` for other names. Or a `code` in a `code_list`. Each must be words in the piece.
   - `atlas_record_thing`: a catalog, dataset, service, table or field the piece shows. `name`, `identifier`, `owner` and `rules` are words in the piece. `part_of` is what holds it: a stored thing, one made in the same call, or words in the piece. A field needs its table.
   - `atlas_record_link`: how things connect. `derived`: `to` comes from `sources`, with optional `step`, and `code` when the piece is the step's code. `read_by`: a `step` reads `sources`. `made_by`: a `step` makes `to`. `same`, `close`: `to` is the same as, or close to, `sources`. `about`: `to` is about the topic in `sources`. Each name is a stored thing, one made in the same call, or words in the piece. Name a field as table.field. No piece, no link: a false link is worse than a gap. Never guess an input; raise a question instead. Where a meaning is held is a `derived` link from the meaning to the table or field.
   - `atlas_comment`: `question` (target, about, ask_kind; the atlas words the question), `dispute` (the piece where a person disagrees; with no date the atlas keeps it and asks when), `reply` (the piece where a person answers; target is the question, and `settles` resolved or rejected), `withdraw` (the piece where a person withdraws a statement; target is its id; the piece needs a speaker and a date).
   - Refer to a thing by its name, or by its id from `atlas_find`. The same name is the same thing in every call. To revise a statement, give `revises` with its statement id.
   - One piece, one form per term it is about. Do not join values. Do not pick a winner between sources. Do not record table rows or cell values.
   - Fill a form for every claim, from every person: a claim another person corrects, a claim the speaker is unsure of, and the correction. When a person says a claim is wrong, also add a `dispute` on it. To leave a claim out is to pick a winner.
   - When you have filled the forms for a source, run `atlas_report` with view `unquoted`. It lists each piece of a read source that no form uses, by piece id. Fill a form for each claim it lists.
4. Look at each result's `outcome`. A refused one gives `causes` and `reasons`. Fix it and write again, or tell the user. A call with a value that points at nothing is refused whole, with each value named. The same form sent twice is stored once (`unchanged`). Show the user the `text` of each change and each new question.

Raise a question when the text names a thing and does not say what it is, when a cited source was not read, or when you cannot tell which thing a name means. Do not guess. When another source shows the same doubt, raise it from that source too, with the same `about`. When a person answers, record their words with `atlas_read_words`, fill the form for the fact from their words, and add a `reply` that settles the question.

When a person changes a fact, read [change.md](change.md) first.

## Ask

- `atlas_ask` (subject, view): views are profile, meaning, code, location, links, derivation, impact, rules, history, disputes. Use `profile` when the user asks about a thing in general. Its rows each have a `part`: meaning, system, tables, owner, access, origin, rules. `missing` names the parts that no source gives. The atlas raises a question for them. `derivation` follows each chain at any depth, through a table's fields, to the code and its inputs; a meaning row's `lineage` lists the same chain. `missing` names each step that no source read, and the atlas raises one question for it. Each step names its thing and inputs as table.field, `via` the activity, its `description` and `logic`. Show the chain step by step and say where it stops. Fields of the same name in other tables are not links: the gap lists them with their own chains. Only a source or the owner's words can link one. When a chain stops, search every offered source, read or not, for the stopped name before you say it stops. Read each source where it turns up, then ask again. If no source names it, say where and why it stops, and register what could fill the gap with `atlas_offer_sources`. `as_of` gives the answer at a past time. `policy` orders the values for this call only.
- Show every value with its sources. `unsettled` means an open question touches this value: the sources disagree and no one has decided, a time is missing, or another open question. Every value in one conflict carries it, whatever the source. Say so and show the question. Never drop a value. Show each meaning's `notes`, and the answer's `notes`, as context with their sources.
- `atlas_report` (view): read, missing, failures, unread, untyped, questions, source-kinds, withdrawn, links, unquoted. `read` lists the sources the atlas read. `links` lists every link with its quote, links with no quote first, and marks a quote that does not name its input.
- `atlas_questions` lists open questions, each with its kind and ask. `atlas_settings` reads or changes a setting. When the owner says to trust some people first on a topic, or the owner or a source puts terms under a topic, read [topics.md](topics.md) first.
- When a person or source says where a meaning is held or read from, fill a `derived` link from the meaning to each table or field they name. A table is enough when they name no column. When no one says it but the evidence points to a field, propose the link (see Proposals). The atlas asks the owner one question for all proposed links. An `about` link is for topics only, never for where a meaning is held.
- `atlas_export` gives the whole atlas. It is large: use `atlas_find` to look up one thing.
- Proposals: fill each proposed link with `based_on` the evidence statement ids and `unsure` set. Do not ask about each one. `atlas_questions` lists each with its evidence. The owner confirms all with a reply that settles resolved, rejects all with rejected, or rejects one by withdrawing that statement. A rejected or withdrawn one is never counted again, so do not propose it again.

Any text below names the sources or the question.

---
The text the user wrote with the request, if any.
---
