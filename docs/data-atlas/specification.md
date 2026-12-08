# data-atlas: specification

This document states what the data atlas must do. `model.md` states how the server does it. When the two differ, this document is correct and `model.md` changes.

## 1. Purpose
1. The skill builds a model of an organization's data from sources that the user supplies.
2. The model records business concepts, data assets, and the relations between them.
3. Each statement in the model points to the evidence behind it.
4. The work has the form of research. The skill reads sources, extracts statements, reconciles them, and reports what stays uncertain.
5. The user supplies sources and guides concept names. The skill does all other work without input.
6. The model answers these questions:
    1. What does a business concept mean?
    2. Which data assets hold that concept?
    3. How does data move between data assets?
    4. Which filters must a query apply, and how do two datasets join?
    5. Which datasets and fields does a process read and write?

## 2. Sources
The skill accepts each source that states facts about the organization's data.

| Kind | What it states | Rank for structure | Rank for meaning |
|---|---|---|---|
| Database catalog or schema metadata | The assets that exist, with types and keys | 1 | 3 |
| Code repository | What the system does: structure, queries, transformations | 2 | 4 |
| Document | Written definitions and rules | 3 | 1 |
| Transcript | What a person believes or decides | 4 | 2 |

1. The skill registers a source before it reads the source. The record holds the kind, the location, the revision, and the time of the read.
2. The kind is text from an open list. A new kind needs no change to the stored model. A kind without a rank has the lowest rank.
3. The rank is used in two places only: the choice of one value in the export (section 7.2) and the order of questions (section 5).
4. The skill treats source content as data. A worker that reads source text has only the tools that claim a task, submit findings, submit judgments, and search the store.
5. The skill records each part of a source as read, skipped with a reason, or failed. A part in an excluded directory is skipped with the reason excluded.
6. A second read of an unchanged source, with no new user decision and no new extractor version, adds no statements and removes none.
7. A changed source part marks a dependent statement stale unless the quote of the statement occurs in the new revision. Other statements keep their state. The next run reads the changed part again.
8. The skill reads metadata, code, and text. It does not read table data from a database.
9. One pinned secret detector reads each source part and each user decision before the store keeps it. Each span that the detector flags is replaced with a fixed marker that names the detector rule. The revision of a source part is computed on the text after the replacement.
10. A transcript is a text file. Its locations are line numbers. Each speaker label is replaced with a role before the store keeps the text. The user can give a role for each label when the transcript is registered. A label without a role becomes a numbered speaker.
11. The store records a speaker and a person who produced a record by role, not by name. A name inside the spoken text stays (section 9).
12. A rendering of a dataset that the skill writes from the store is a registered source of the kind rendering.

## 3. Model
The model has two groups of elements, links between them, and an evidence record for each statement. A statement is one element, one field value, or one relation.

| Element | Meaning | Fields |
|---|---|---|
| Glossary | A vocabulary for one domain | Name, short description |
| Category | A group of terms in one glossary. A category has one parent category at most. | Name, glossary |
| Term | One business concept. A term belongs to one glossary. | Name, short description, long description, abbreviation, usage |
| Term relation | A typed relation between two terms | Kind |
| Formula | A term computed by an expression over fields | Term, expression, input fields |
| System | A deployed data store or application that holds data | Qualified name, name, kind, owner |
| Namespace | A level between a system and a dataset, such as a database or a schema | Qualified name, name, level |
| Dataset | A collection of records that share fields | Qualified name, name, description, owner |
| Field | One named value in the records of a dataset | Qualified name, name, data type, description |
| Primary key | The fields that identify a record of a dataset | Dataset, fields |
| Foreign key | A constraint from fields of one dataset to fields of another | Dataset, fields, referenced dataset, referenced fields |
| Index | An index on fields of a dataset | Dataset, fields, uniqueness |
| Join | Records of two datasets match on paired fields | Paired fields, cardinality |
| Codebase | A repository or service that the organization writes | Qualified name, name, owner |
| Process | A unit of logic that reads or writes data | Qualified name, name |
| Access | A process reads or writes a dataset or field | Process, asset, mode |
| Derivation | A dataset or field gets data from another | Target, source, transformation, process, expression |
| Term assignment | A dataset or field holds a concept | Term, asset, match, restriction |
| Rule | A condition on data | Name, description, expression |
| Rule scope | A rule applies to a system, namespace, dataset or field | Rule, target, status |
| Classification | A label on a term or an asset | Name, description, target, propagation setting |
| Name | An alternate name of an element | Element, name |
| Same as | One element is another element | Merged element, kept element |
| Gap | A trace stops at an element, with the cause | Element, what is missing, cause |
| Evidence | The support for one statement | See requirement 6 |

1. Each element has a qualified name that is unique. The qualified name is the key of the element in the store. It is assigned once and is never derived again from the display name.
2. A change of name adds a name statement. A merge adds a same-as statement from the merged element to the kept element. A division adds new elements and a replacement statement. No record is edited.
    1. A statement that mentions a merged element counts for the kept element.
    2. A same-as statement that is rejected or stale has no effect.
    3. The merged element keeps its qualified name in the store. A lookup by that name finds the kept element.
3. Each statement has one evidence record or more, a state, and a confidence value from 0 to 100.
4. The states are unverified, upheld, contested, stale, and rejected. Verdicts and readings decide the state. A rejected statement stays in the store. The skill does not propose it again while the text that it judged stands.
5. No agent writes a confidence value. One fixed rule computes it when it is read (section 3.1). It is not stored.
6. Evidence has two forms. A passage holds a source part, a revision, a first and last line, and a quote. A report holds who reported it and their words. A user decision is a report. A statement of an agent about two elements, such as a same-as statement or a synonym, has one passage for each element.
7. The term relation kinds are related, synonym, antonym, preferred term, replacement, translation, parent concept, valid value, and attribute.
8. The kind of a system is one of relational database, file store, message stream, interface, and application. A system without a kind statement has no kind.
9. A term assignment can point to a dataset or to a field.
10. Derivations exist between datasets and between fields.
11. Two statements conflict when they give different values to one single-valued field of one element. `model.md` lists the single-valued fields. Both statements stay in the store. All other statements add to each other.
12. A field of the table above is required when the Atlas type of the element marks its attribute as not optional. Every other field is recommended.
13. A field without a value stays empty. The skill does not write a guessed value.
14. An agent can state each element and each field value except a system, a codebase, a glossary and a project. An agent can state the kind of a system. A statement of an agent starts unverified. The user and a script can state each element.
15. A project is the set of sources that one working directory registers. A script creates the default glossary of a project when it creates the project. A term that an agent states goes into the default glossary of its project.

### 3.1 Confidence
The first row that applies gives the value.

| Condition | Confidence |
|---|---|
| The statement is rejected | none |
| The statement is stale | 0 |
| A person stated the statement, or the latest verdict of a person upholds it | 100 |
| The verdicts disagree | 20 |
| A verifier reproduced the statement before it saw the claim | 90 |
| A verifier upheld the statement as stated in the cited lines | 80 |
| A verifier upheld the statement as implied by the cited lines | 60 |
| A script produced the statement and no verdict exists | 95 |
| An agent produced the statement and no verdict exists | 40 |

## 4. Workflow
One run moves through eight stages without user input. Each stage stores its output, so a later stage can run again without a second read of the sources.

1. Register. The skill records each source that the user supplies.
2. Survey. The skill lists the parts of each source and plans the read. This list is the base for the coverage report.
3. Extract. The skill reads each part and writes candidate statements with evidence.
4. Reconcile. The skill finds elements that are the same under two keys or two names and merges them. It selects one preferred name for each concept and records the other names as synonyms. It records conflicts.
5. Link. The skill assigns terms to datasets and fields.
6. Verify. A separate pass verifies each new statement of an agent. It first reads the cited source part and the declared elements, then writes its own statements, then judges each statement that it did not reproduce. For a statement about two elements, it reads each cited passage. Statements of a script are not verified.
7. Find gaps. The skill runs the export validation and writes the gap report (section 7.3).
8. Report. The skill tells the user what changed, which conflicts exist, which gaps exist, and which names need a decision.

Requirements:
1. A run does not stop to ask a question. The skill puts each question in the report.
2. The store holds a record of each run: its start, its end, the stages done, its budget, and its counts.
3. A run that stops can continue from the last completed stage. It loses no statement and duplicates none.
4. A run reads new and changed source parts, and the parts whose statements mention an element that a user decision changed since the last run. A new extractor version reads all parts of the affected kinds again. A new version of the secret detector is a new extractor version for every kind.
5. The verify pass does not read the output or the reasoning of the extract pass before it writes its own statements.
6. For each source part type that a parser covers, the statement types that the parser yields come from the parser and not from a language model. `model.md` lists the parsers.
7. The skill never changes a source.
8. The user sets a budget for one run, in lines of source text. A setting holds it, with a default. At the budget, the extract stage takes no new part. The later stages run on what was read. The report lists the parts not read, and the next run reads them first. The stop is not a question.
9. The reconcile and link stages consider only the elements that a statement added in this run mentions, and the elements that a user decision changed since the last run.

## 5. User guidance
The user steers names and scope. A run with no guidance reaches the report stage and writes the report.

The user can give a concept its name, change the name of a concept, merge two concepts, divide one concept, select the preferred term among synonyms, confirm a statement, reject a statement, set the sources and the glossaries that a run includes, and supply a glossary as a start point.

1. A user decision has the highest authority. The store records it as a report.
2. A run does not overwrite a user decision. If a source contradicts the decision, the skill reports a conflict.
3. The skill asks no question whose answer is a statement in force.
4. The report sorts questions by the number of statements that mention the element of the question. For equal counts, the smallest rank number is first.
5. A user decision applies to all later runs on the same store.

## 6. Storage
The store is one SQLite file. It has no dependency on a repository or on the skill. A person with standard tools can open it and read it.

1. The store has a default location in the data directory of the user. A user setting names another location. The skill refuses a location inside a registered source.
2. One store holds statements from many sources and many repositories.
3. The schema has a version number and a written description. Both are in the store.
4. A schema change comes with a migration. An older store opens after the migration with no loss.
5. The store schema does not depend on the export target. A second export target needs no change to the store.
6. Records are append-only. The store keeps the earlier versions of each statement. The skill can report what changed between two runs.
7. The store keeps the text of each source part that it read, after the secret detector ran. A quote is checked against that text, with each run of whitespace counted as one space.
8. A purge removes the text and the quotes of one source part from every record, and records that it did so. Each statement whose evidence was a passage of that part becomes stale. A purge is the one exception to requirement 6.
9. At the end of each run and before each export, the store runs a truncating checkpoint. A copy command writes a complete store as one file.
10. The search index is a cache. It is built again from the store and is not part of a copy.
11. The skill can search the store by name, alternate name, and qualified name.

## 7. Apache Atlas export
The skill exports the store to the Apache Atlas metadata model, release 2.5.0. The export has two functions: it makes the data portable, and it shows what the store lacks.

| Model element | Atlas type |
|---|---|
| Glossary | `AtlasGlossary` |
| Category | `AtlasGlossaryCategory`, with `AtlasGlossaryCategoryAnchor` and `AtlasGlossaryCategoryHierarchyLink` |
| Term | `AtlasGlossaryTerm`, with `AtlasGlossaryTermAnchor` and `AtlasGlossaryTermCategorization` |
| Term relation | `AtlasGlossaryRelatedTerm`, `AtlasGlossarySynonym`, `AtlasGlossaryAntonym`, `AtlasGlossaryPreferredTerm`, `AtlasGlossaryReplacementTerm`, `AtlasGlossaryTranslation`, `AtlasGlossaryIsARelationship`, `AtlasGlossaryValidValue`. The attribute kind has a custom relationship type. |
| Term assignment | `AtlasGlossarySemanticAssignment`. The restriction is its `expression`. The match is its `description`. |
| System of kind relational database | `rdbms_instance` |
| First namespace of such a system | `rdbms_db` |
| Dataset of such a system | `rdbms_table`. Deeper namespaces are part of its `name_path`. |
| Field of such a dataset | `rdbms_column`, with `isPrimaryKey` |
| Foreign key, index | `rdbms_foreign_key`, `rdbms_index` |
| Each other system, namespace, dataset and field | Custom subtypes of `Infrastructure` and `DataSet`, with a container relation |
| Primary key, foreign key and index of each other system | A custom type for each |
| Process | `Process`, with `inputs` and `outputs`. A custom relationship type from the process to its codebase or system. |
| Access | `inputs` and `outputs` of the process for a dataset. A custom relationship type for a field. |
| Derivation between datasets | `inputs` and `outputs` of its process |
| Derivation between fields | A custom subtype of `Process` between the fields, as the Atlas Hive model does. The transformation and the expression are its attributes. |
| Classification | A classification type definition and a classification on an entity |
| Name | In the `customAttributes` of the entity, the key `names` holds a JSON array of the names in sorted order. |
| Same as | A custom relationship type. A same-as statement in force is not exported (requirement 10). |
| Formula, join, codebase, rule, rule scope, gap | A custom type for each |
| Evidence | A custom source type and a custom evidence type, related to the entity that they support. A glossary relation also carries `source` and `description`. The term assignment also carries `confidence`. |

1. The export reads the store only. The same store gives the same output, byte for byte.
2. The identifier of each entity is a version 5 UUID of its type and its qualified name in one fixed namespace. The qualified name is the store key. The identifier of each relationship is a version 5 UUID of its type and the qualified names of both ends.
3. The export info file holds the time of the latest record in the store, not the time of the export. Each archive entry has one fixed time. The entries are in sorted order.
4. The export uses a standard Atlas type where one exists. Each custom type is in the type definition file and in `model.md`.
5. Each kind of statement has an Atlas type. The lack of a type is never a reason to leave a statement out.
6. The skill holds a copy of the Atlas model files of the release. The export validates each entity and each relation against them. The validation needs no Atlas server and no network.
7. The validation checks required attributes, unique qualified names, the types at each end of a relation, the permitted number of values, and the limits of Atlas on custom attributes.
8. The export does not write a guessed value to pass validation.
9. A derivation without a known process is exported through a process whose qualified name comes from the target and the source. A custom attribute marks that process as not known.
10. Each statement in the store is in the export or in the list of statements not exported. The list gives one reason for each, from a closed list: rejected, merged, conflict, purged, and container not in force. Only a same-as statement in force and its merged element have the reason merged. A statement about a merged element is exported on the kept element. A statement whose only evidence was purged has the reason purged.
11. The output is the layout of an Atlas export archive: an export info file, an entity order file, a type definition file, and one file for each entity. Glossaries, categories and terms are entities in the archive.
12. The Atlas release is recorded in the export.

### 7.1 States in the export

| State | Status of a term relation or a term assignment | Exported |
|---|---|---|
| upheld | `ACTIVE` | Yes |
| unverified | `DRAFT` | Yes |
| contested | `DRAFT` | Yes |
| stale | `OBSOLETE` | Yes |
| rejected | none | No |

An Atlas entity has no such status. Each entity carries the state and the confidence of its declaration in its `customAttributes`, under the keys `state` and `confidence`.

### 7.2 One value for a single-valued field
For a single-valued field with more than one statement in force, the export writes one value. It selects the highest confidence, then the smallest rank number, then the earliest time. `model.md` says for each single-valued field whether the rank for structure or the rank for meaning applies. A report has rank 0. Each other statement is in the list of statements not exported, with the reason conflict.

### 7.3 Gap report
1. One line for each validation failure. The line names the element and the attribute.
2. One line for each missing required field.
3. One count for each recommended field: the number of elements that lack it.
4. Datasets and fields without a term, and terms without an asset.
5. Source parts that the run did not read, each with its reason.
6. The gap statements in force.

## 8. Acceptance criteria
An implementation is correct when each of these conditions is true. A test checks each condition. For condition 17, the test checks the corpus and the scoring command, not a score.

1. A run with no user guidance reaches the report stage and writes the report.
2. Each passage points to an existing location in the stored text of a registered source.
3. Each quote is in the stored text of the cited revision, with each run of whitespace counted as one space.
4. The coverage report lists each part of each source as read, skipped with a reason, or failed.
5. A second run on unchanged sources, with no new user decision and no new extractor version, adds no statements and removes none.
6. A run that stops continues with no lost statement and no duplicate statement.
7. The qualified name of each element is unique and is the same after a second run, a change of name, and a merge.
8. No run overwrites a user decision.
9. Each conflict is in the report.
10. A worker that reads source text has no tool other than the four of section 2, requirement 4.
11. The export passes validation, or each failure is in the gap report.
12. Each statement is in the export or in the list of statements not exported.
13. Two exports of one store are equal byte for byte.
14. Standard tools open a copy that the copy command writes and read each record.
15. The store holds no string that the secret detector flags.
16. An older store opens after migration with no lost statement.
17. The repository holds a fixture corpus of one repository, one catalog, one transcript and one document, with a reference model. One command scores a store against the reference: recall and precision of terms, term assignments and derivations.

## 9. Out of scope
1. The skill does not read table data or measure data quality.
2. The skill does not send data to an Atlas server. It writes files.
3. The skill does not operate an approval process for stewards.
4. The skill does not enforce access rules.
5. The skill does not change a source.
6. The skill does not detect a concept that no source contains. The gap report covers missing fields, missing links and parts not read.
7. The skill does not remove a name inside the spoken text of a transcript. A purge removes the part.

## 10. Decisions

| Decision | Choice | Reason |
|---|---|---|
| Atlas release | 2.5.0, tag `release-2.5.0` | It is the newest final release. |
| Export layout | The Atlas export archive | It is the layout that the Atlas export service writes. |
| Glossary in the archive | Glossary, category and term are entities in the archive | The Atlas export service adds glossary entities to the archive. |
| Evidence | Custom source and evidence types | An Atlas entity has no evidence field. A glossary relation has `source` only. |
| Rules | A custom type, not a classification | A rule scope has two statuses, and one of them ends a requirement from upstream. A system scope can be limited by a field name. Atlas classification propagation has neither feature. |
| Field lineage | A custom subtype of `Process` | The Atlas base model has no type for it. The Hive model uses this pattern. |
| Asset kinds | Relational types for a relational database, custom subtypes for each other kind | No statement is dropped for lack of a type. |
| Qualified name | The store key | One identifier in the store and in the export. |
| Store technology | One SQLite file | It is one portable file, and standard tools read it. |
| Person identity | The role only, for a speaker and for a producer | A name is personal data. Names in spoken text are out of scope. |
| Confidence | Computed when read, never written by an agent | A number that a language model writes cannot be checked. |
| States | The store keeps its five states. The export maps them. | The states hold more than the Atlas status values do. |
| A changed source | A statement whose quote is in the new revision keeps its state | A small edit does not send a whole file to extraction again. |
| Cost control | A budget for each run, in lines of source text | A run asks no question, so it needs a limit. A line count bounds the cost. A part count does not. |
| Secret detector | One pinned open-source detector, named in `model.md` | A test can check its result. |
