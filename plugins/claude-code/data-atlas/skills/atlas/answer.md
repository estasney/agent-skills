# Answer from the atlas

An atlas holds claims about data. Each claim has a state and a support: the sources that state it and the verdicts on it. Answer from the claims, and show the user what each fact rests on.

Lookup tools read the whole atlas: they take `project` and do not need it, but refuse an id that the atlas does not know. No claims: tell the user that nothing is built yet, and that they can add a repo or a source and ask for a build.

## Claim states

1. upheld: a verifier reproduced or upheld it from the source. Prefer these.
2. unverified: no verifier judged it. The state names the producer of the claim.
   1. `unverified by script`: exact catalog metadata, although no model reviews it. Rely on it for datasets, fields, types, descriptions and foreign keys.
   2. `unverified by agent` and an agent name, such as `atlas-extractor` or `atlas-verifier`: an agent read it in the cited source. Use it, and say that it is unverified.
   3. A citation `reported by`: a person stated it. Use it, and name who reported it.
   4. A citation `inferred by` and a method: the atlas inferred it from other claims, without a source that states it. The script `infer` infers joins from field names and primary keys; the agent `atlas-reasoner` infers from the claims about a dataset. Use it, say that it is inferred, and give what it rests on: the claims after `resting on`, each with its state and citation.
3. contested: verifiers disagree on the claim. Show the claim with its citation and say that it is contested.
4. stale: the cited text is gone from the source. A stale claim is history, not a fact. Do not use it in an answer or a query. You can say that the atlas once held it.
5. rejected: never use it. `atlas_about` leaves rejected claims out and gives their count.

A state that a person decided names the person. Name the person when you use the claim.

## Steps

1. Find the things. Call `atlas_find` with the words of the question, not only its names. Names and descriptions that hold the text come first, then matches by meaning. If a concept is in the result, call `atlas_concept` on it before `atlas_about`. If a name matches several keys, choose by system and path, or ask the user. When the question names a source, pass its key as `within`: a system includes the systems that are part of it, and a namespace the datasets below it.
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
3. A field with one value, such as a description or a data type, can show several values. The first is the selected one: give it as the answer, then name the others with their sources. Do not ask the user to choose. A written value comes before an inferred one, unless a person upheld the inferred one.
4. Name each inferred fact as inferred, with its method and the claims it rests on. An inferred fact is never a source.
5. The user asks why the atlas says something: answer with its support, as the lookup shows it. Name each source with its kind, its lines and its quote, or who reported it and their words; the speakers of a transcript with their role and authority; each verdict with who gave it and how; and the state. The atlas has no score for a claim: never give one.
6. A meaning match is a candidate. Answer only from claims.
7. Say what the atlas does not know: a thing it does not hold, a gap, a trace that stops, a field with no meaning. Do not fill it with a guess. If an answer needs the data itself, say so and ask the user before you read it.
8. The atlas holds nothing about a thing the user asks about: say where you looked, then offer to look again in the files ("Missed" in `SKILL.md`) and ask where it lives. The user says the atlas missed it: follow Missed.
