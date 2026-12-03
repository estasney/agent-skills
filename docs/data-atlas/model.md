# data-atlas: model

The atlas collects knowledge about data from catalogs, code, notes and people. The kinds of knowledge are not known in advance. The model is therefore general: the code stores, cites, verifies and traverses facts, and a vocabulary that is data gives the facts their meaning.

## 1. Principle
1. A new kind of knowledge needs a new vocabulary term. It needs no change to the code.
2. A fixed list exists in the code only where the code branches on the value.
3. The use cases are tests of the model. Each one must be answerable with the seed vocabulary and the general queries.

## 2. Things
1. A thing is anything a fact can mention: a system, a table, a column, a job, a source file, a business concept, a rule, a team.
2. The key of a thing is the names that lead to it, joined by `/`, from its outermost container to the thing itself. The key of a column therefore shows its table, its schema and its system.
3. A `/` inside a name is written `%2F`, and a `%` is written `%25`.
4. A thing has no fields of its own. Its kind, its names and everything else about it are statements.

## 3. Statements
1. A statement has a subject thing, a predicate, and a value. The value is a thing or text.
2. A statement can carry qualifiers. A qualifier is a named value that narrows the statement. The name of a qualifier is a predicate of the vocabulary.
3. A fact that other facts must refer to becomes a thing. A business rule is a thing, so one statement can say where it applies and another can say where it stops.

## 4. Claims and verdicts
1. A claim is one statement, its evidence, its producer and the time it was recorded. A claim is never edited.
2. The id of a claim is a hash of its statement and evidence.
3. Evidence has two shapes, because verification differs.
    1. A passage: a document, a revision, a line range and a quote. A verifier can open it again.
    2. A report: who or what reported it, and what it reported. A verifier cannot open it again.
4. A producer is a script, an agent with its model, or a person.
5. A verdict is a separate record that upholds or rejects one claim. A rejection gives a reason and can name the claim that replaces the rejected one.
6. The state of a claim is computed from its verdicts.
7. Conflicting claims are stored together and shown to a person.
8. No record carries a numeric confidence score. A model's score measures nothing, so the evidence and the verdicts replace it.

## 5. Vocabulary
1. A term is a kind or a predicate. Each term has a definition that tells an agent when to use it.
2. A kind can name a broader kind. A query for datasets therefore finds tables, views and any kind that an agent adds below dataset.
3. A predicate can carry traits. A general query reads traits and never the name of a predicate.

    | Trait | Meaning |
    |---|---|
    | `classifies` | The text value names a kind of the subject. |
    | `names` | The text value is a name that people or systems use for the subject. |
    | `derivation` | The subject's data comes from the object. |
    | `applies_to_contents` | The statement also holds for each thing that the subject contains. |
    | `applies_to_derived` | The statement also holds for each thing whose data comes from the subject. |

4. The server ships seed terms in `seed_terms.jsonl`. A new atlas starts with a copy.
5. A statement that uses an undefined term is refused. The agent then fixes the statement or proposes the term with a definition.
6. A name with two different definitions is reported, so a person or an agent merges them.

## 6. Files
1. An atlas is a folder with three subfolders: `claims`, `verdicts` and `terms`.
2. Each holds JSON Lines files. Each writer appends to its own file, so writers that run at the same time never share a file.

## 7. Use cases
Each row is a question from the requirements and the seed terms that answer it.

| Question | Statements that answer it |
|---|---|
| Which columns do the services need? | `reads` and `writes` from code to fields, then `derived_from` upstream of those fields. |
| Where does a column come from, and is it derived? | `derived_from` with the qualifiers `how`, `expression` and `by`. A column with no `derived_from` and a writer is an origin. |
| Which process populates a table? | `writes`. |
| What if a trace cannot reach the origin? | `unknown` on the thing where the trace stops, with the reason. |
| How do renames and partial inputs appear? | `derived_from` with `how`, one statement per input. `same_as` links two keys of one thing. |
| Which upstream systems are in use? | Follow `derived_from` from the datasets that the services write. The first name of each key reached is the system. |
| Which columns hold the same data under different names? | `represents` from each column to one concept. The qualifier `subset` holds a filter. |
| Which filters must each query apply? | A rule thing, and `subject_to` from a dataset or a system to the rule. `resolves` marks where a downstream dataset has applied it. |

## 8. Concerns
1. A general model lets two agents record one fact in two ways. Term definitions and the merge of terms reduce this. They do not remove it.
2. Text values are easy to write and hard to compare. A value that a query must compare needs a thing or a defined qualifier.
3. Two roots with the same name, such as a system and a repository, would share keys. The first name of a key must be unique in the atlas.
4. A wrong `represents` statement creates false duplicates.
