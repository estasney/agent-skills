# data-atlas: model

## 1. Purpose
1. An organization has many data systems. Agents collect knowledge about the data from catalogs, code and notes.
2. Each fact names its source. A stronger agent or a person can check it.
3. Agents use the collected knowledge to answer questions about data and to write correct queries.
4. The atlas must answer these questions: which columns a service needs, where a column comes from, which process populates a table, partial traces and renames, which upstream systems are in use, which columns hold the same data under different names, and which filters a query must apply.
5. These questions test the model. The model does not contain a special case for one of them.

## 2. Principles
1. The domain model is a set of Pydantic types written by hand. A record that does not parse into these types does not enter the atlas.
2. Each handoff between two models is an interface with a type. The receiver parses the input. Bad input is refused with a list of problems. Bad input never becomes a record.
3. An agent never returns free text as a result. A field that needs a judgment is a reference to a declared thing or a member of a closed list.
4. A field is free text only where it copies the source: a name, a description, a definition, an expression, a data type, a quote.
5. Closed lists come from standards where one exists: OpenLineage for transformations, SKOS for meaning matches.
6. No record has a confidence score. A claim has a state that its verdicts and readings decide.
7. Records are append-only. A claim is never edited. A verdict, a reading or a new claim follows it.
8. Scripts do exact work. Agents do only the work that needs reading and judgment.
9. A model of the small tier extracts. A model of the top tier verifies. The verifier reads the source before it sees a claim.
10. Tokens are a cost. A worker gets its input from a tool and sends its result to a tool. Tool results are short lines of text.

## 3. Things and keys
1. A thing has a typed reference. The reference shows the container of the thing.
2. A record stores a reference as an object. An agent writes it as its key. Each reference type parses its key.
3. A key is the kind, a colon, a bare name, and more names after `/`. Example: `field:crm/public/customer/email`.
4. A bare name is lowercase words joined by `-`. It has no prefix such as `system:`.
5. Inside a name, `%` is written `%25` and `/` is written `%2F`. Only the exact form that the code prints is accepted.
6. A tool's input schema shows each reference as one string with a pattern, not as an object.

| Thing | Meaning | Container | Key form |
|---|---|---|---|
| System | A deployed data store or application that holds data. | none | `system:<system>` |
| Codebase | A repository or service that the organization writes. | none | `codebase:<codebase>` |
| Dataset | A collection of records that share fields. | System | `dataset:<system>/<names>` |
| Field | One named value in the records of a dataset. | Dataset | `field:<system>/<dataset names>/<field>` |
| Process | A unit of logic that runs and reads or writes data. | System or Codebase | `process:<home key>/<names>` |
| Concept | A business idea, apart from where it is stored. | none | `concept:<concept>` |
| Rule | A condition on data. | none | `rule:<rule>` |

The path of a process follows one rule:
1. A process in a database: its qualified name there, split at the dots. The home is the system.
2. A process in code: the file's path relative to the codebase, then the qualified name of the function or class as one name. The home is the codebase.
3. A file that runs as a whole: its path alone.

## 4. Statements
A statement can mention only declared things. A declaration needs its container to be declared.

| Statement | What it says | Closed lists | Question it answers |
|---|---|---|---|
| Declaration | A thing exists. One type per kind of thing. A field declaration can give the data type. A concept declaration gives its definition. A rule declaration gives its description and an optional expression. | none | What exists, and its type. |
| Name | A name that people or systems use for a thing. | none | Find a thing by another name. |
| Description | What the source says a thing is. | none | What a thing is. |
| Derivation | A dataset or field gets data from another, with the process and expression where known. One statement per source. | transformation | Where data comes from. Renames. Partial inputs. Upstream systems. |
| Access | A process reads or writes a dataset or field. | mode | Which process populates a table. Which columns a service needs. |
| Meaning | A dataset or field stores a concept. A `narrower` match can give the condition that selects the part. | match | Which columns hold the same data. |
| Concept relation | One concept is narrower than, an attribute of, or related to another. | relation | How concepts relate. |
| Relationship | Records of two datasets match on paired fields. | cardinality | How to join. |
| Rule scope | A rule applies to a system, dataset or field. Status `required`: a reader must apply it. Status `holds`: the data already meets it. A system scope can name a field: the rule then applies only to datasets with a field of that name. | status | Which filters a query must apply. |
| Formula | A concept is computed by an expression over fields. | none | How a metric is computed. |
| Gap | A dataset, field or process has a derivation, an access or a meaning that the source does not show, and why. | missing, cause | Where a trace stops. |

Transformation values: `identity`, `transformation` and `aggregation` supply the value. `join`, `group_by`, `filter`, `sort`, `window` and `conditional` only decide which rows or which value.

## 5. Claims, evidence and producers
1. A claim is one statement, its evidence, its producer and the time it was recorded.
2. The id of a claim is `c-` and 16 hexadecimal digits of a hash of the statement and the evidence. Fields at their default are not hashed. The producer and the time are not hashed.
3. Evidence has two forms:
    1. A passage: a document, a revision, a first and last line, and a quote. A verifier can open it again.
    2. A report: who reported it and what they reported. A verifier cannot open it again.
4. A producer is one of three kinds:
    1. A script, with its name.
    2. An agent, with its name and its model.
    3. A person, with their name.

## 6. Verdicts and states
1. A verdict is a separate record on one claim. It has a producer and a time.
2. `Upheld` gives a method: `reproduced`, `stated` or `implied`. Only the review script writes `reproduced`.
3. `Rejected` gives a reason: `not_stated`, `wrong_thing` or `wrong_detail`. It can name a replacement claim.
4. The index computes the state of each claim. It applies the rules in this order:

| Order | State | Rule |
|---|---|---|
| 1 | stale | The claim cites a document, the document has a reading, and the revision of its latest reading differs from the revision that the claim cites. |
| 2 | upheld or rejected | A person gave a verdict. The latest verdict of a person decides. |
| 3 | unverified | The claim has no verdict. |
| 4 | upheld | Every verdict upholds the claim. |
| 5 | rejected | Every verdict rejects the claim. |
| 6 | contested | Some verdicts uphold and some reject the claim. |

5. "Latest" orders by the recorded time, then by load order.
6. A claim with a report as evidence is never stale.
7. The statement tables of the index hold only claims that are unverified, upheld or contested. A rejected or stale claim stays in the claim table with its state.
8. A thing is declared while at least one of its declarations is neither rejected nor stale.

## 7. Readings and the stale rule
1. A reading says: the atlas saw this document at this revision at this time. It has no line range.
2. The revision of a document is the first 16 hexadecimal digits of a SHA-256 hash of its text.
3. A script writes readings when it plans or imports a document. The producer is a script. A worker's submission writes no reading.
4. A script writes a reading only if the latest reading of the document has another revision.
5. A document that a plan covered before and that is gone now gets a reading at the revision of the empty text. All its claims go stale.
6. When a reading is loaded, the index computes the state of each claim of that document again. Old claims go stale when the new revision is seen, not when a worker finishes.

## 8. Files of an atlas directory
The atlas directory is its own git repository.

| Path | Content | Committed |
|---|---|---|
| `claims/` | Claims, JSON Lines, one file per writer name. | yes |
| `verdicts/` | Verdicts, JSON Lines, one file per writer name. | yes |
| `readings/` | Readings, JSON Lines, one file per writer name. | yes |
| `catalog/<system>/rows.jsonl` | The latest rows file of a catalog import. | yes |
| `catalog/<system>/definitions/` | The source text of each view and routine of the latest import, one file each. | yes |
| `.work/` | The database. It holds its own ignore file. | no |

1. The writer name is the producer's name: the agent name, the person name, `add-sources`, `add-datasets` or `catalog-<system>`.
2. An append first cuts a file that does not end with a line feed back to its last line feed.
3. One line splitter is used everywhere. It splits only at line feeds and removes the carriage return of a CRLF ending.
4. A catalog import replaces the definitions folder of its system each time.

## 9. Database
1. Each atlas directory has one database file: `.work/atlas.sqlite`. It holds three groups of tables:
    1. The derived index: one table per statement type, and the tables `claim`, `mention`, `reading` and `verdict`.
    2. The load offsets: the table `source_file`, one row per record file.
    3. The ledger: the tables `task`, `lease` and `source_match`.
2. The index and the offsets are derived. The ledger is local state and is not derived.
3. All SQL in Python goes through SQLAlchemy 2. Tables are declarative ORM classes in one module, with a naming convention and explicit SQL types. Statements are Core statements built from these classes and run on a `Connection`. No `Session` is used.
4. Statement builders are pure functions. Functions that take a `Connection` run the statements and map rows to dataclasses or Pydantic models.
5. Each column whose meaning is not clear from its name has a comment. The schema tool prints the tables, columns and comments from the metadata.
6. Alembic owns the schema. The server runs Alembic from code, without an ini file, when it opens the database of a directory for the first time in a process. The migration runs inside one immediate transaction. After the migration, a foreign key check runs.
7. The view `rule_in_scope` is created in a migration. Python code refers to it through a table object in a separate metadata, so Alembic does not compare it.
8. The engine is synchronous. A connect listener sets WAL mode, foreign keys, normal synchronous mode and a busy timeout of five minutes.
9. Each database has two engines:
    1. The writer engine serves the server code. Each of its transactions is an immediate transaction. Writers of one atlas, also in different processes, run one after another.
    2. The reader engine serves SQL from an agent. It opens the file in read-only mode, sets `query_only`, and opens a new connection for each statement.
10. A registry in the server's lifespan holds the engines of each opened directory. It disposes them at the end.

### 9.1 Sync and rebuild
1. Each tool call syncs the index first, inside its immediate transaction.
2. A sync loads only the complete lines appended to each record file since the last sync. An offset row records the bytes and lines loaded, and a hash of the last loaded line.
3. A last line without a line feed is not loaded. It waits until it is complete.
4. Claims load first, then verdicts, then readings.
5. A claim whose id the index holds is skipped.
6. A full rebuild deletes every row of the derived tables, the offsets included. It never drops a table. Then it loads all files.
7. A full rebuild happens when no offset is stored, when a loaded file is missing, or when a file no longer has its last loaded line at the recorded place.
8. A migration that changes a derived table must delete the offset rows. The next sync then rebuilds the index.

## 10. Units and tasks
1. A unit is a window of numbered lines of one document at one revision.
2. A unit's text comes from one of three sources:
    1. A file below the root directory of a system or codebase. The document name is the home key, `/`, and the file's relative POSIX path.
    2. A definition file of a catalog import.
    3. A rendering of one dataset. The document name is the dataset's key.
3. A long document becomes several units of at most `unit_lines` lines. A window ends at the last blank line in its second half, if one exists. A window of blank lines is left out. Line numbers are the document's own line numbers.
4. The ledger stores the text of each unit at planning time. A worker and its verifier read the same text, also after the file changed.
5. A task is one unit, a kind (`extract` or `review`) and the key of the thing that the document is about.
6. Planning is idempotent. The same document, revision, lines and kind give no second task.
7. The rendering of a dataset shows its names and descriptions, the processes that write it, its dataset-level sources with the transformation, the rules in force, and one line per field with types, names and descriptions. Claims that cite the rendering itself are left out of it.

### 10.1 Task states

| State | Kind | Meaning |
|---|---|---|
| pending | extract, review | Waits for a worker. |
| claimed | extract, review | A worker holds a lease and must submit findings. |
| judging | review | The verifier must judge the claims it did not reproduce. |
| done | extract, review | The task ended with records. It keeps its worker. |
| failed | extract, review | The last refusal used the last attempt. It keeps its problems. |

Each state is a separate type. A stored row that lacks a field its state needs raises an error.

### 10.2 Leases and attempts
1. A worker claims the oldest open task of a kind. An open task is pending, or claimed or judging with a lease older than the lease time.
2. Each claim writes a new lease. The id that the claim result prints is the lease id.
3. A submission under a lease that is not the latest lease of its task is refused.
4. A judging task that another worker claims starts again in state claimed. Its list of claims to judge is cleared. Verdicts and claims of the earlier lease stay.
5. A worker never gets the review task of a unit whose extract task it held last, by agent name and model.
6. A refused submission adds one attempt. The refusal that reaches the attempt limit fails the task.
7. A submission whose arguments do not parse also costs an attempt if its task id parses.
8. A submission with zero findings is valid. It completes the task.
9. Each change of a task checks that the state, lease, lease time and attempts are as the caller read them.

### 10.3 Settings

| Setting | Default | Meaning |
|---|---|---|
| `unit_lines` | 150 | The most lines in one unit. |
| `lease` | 30 minutes | How long a worker holds a task. |
| `max_attempts` | 3 | Refusals after which a task fails. |
| `listed_keys` | 40 | The most keys in a claim-task result. |
| `listed_problems` | 20 | The most problems in a refusal. |

## 11. Boundaries
Each boundary parses its input and checks it before a record is written. One problem refuses the whole input. A refusal lists every problem, each with its position.

| Boundary | Caller | Accepts | Refuses |
|---|---|---|---|
| Extraction | An extracting agent or a verifier, on a claimed task. | Findings: one statement, a line range and a quote each. Declarations of datasets, fields, processes and rules, and all other statement types. | A statement that does not parse. Lines outside the unit. A quote that is not in the cited lines (whitespace is ignored). A mention of an undeclared thing. A missing rule scope on a derived dataset (section 12). A declaration of a system, codebase or concept. |
| Review | The review script, after a verifier's findings pass the extraction boundary. | See section 11.1. | As for extraction. |
| Judgments | A verifier, on a judging task. | One judgment per listed claim: upheld with method `stated` or `implied`, or rejected with a reason and an optional replacement. | A claim that is not listed. A listed claim without a judgment. Two judgments of one claim. A replacement that is not a claim of the unit, or the judged claim itself. |
| Controlled declarations | The orchestrating agent, for a person. | Declarations of all kinds, names, descriptions, concept relations and rule scopes, with a report as evidence. The producer is the agent. | A mention of an undeclared thing. Any derivation, access, meaning, formula or gap. |
| A person's verdicts | The orchestrating agent, with the person's name. | Judgments on any claim that the index holds. A replacement can be any such claim. The producer is a person. | An id that the index does not hold. Two judgments of one claim. A claim that replaces itself. |
| Catalog import | The import script. | A rows file of one declared system (section 11.2). | A row that does not parse, an empty text, an unknown member, a row of another system, a thing declared twice in the file, a mention of an undeclared thing. Each problem names its line. |

1. A problem about an undeclared thing suggests up to three declared keys of the same kind with the same last name.
2. A slug field says in its schema and in its error that it takes the bare name.

### 11.1 Review
1. Review tasks are planned for the extract units that hold passages of unverified claims of agents or people. A script's claims are not reviewed.
2. A unit gets one review task. The claims that its verifier adds stay unverified.
3. The verifier gets the unit text and the declared things that the unit names. It also gets the keys of the processes and rules that claims of this unit declared. It sees no derivation, access, meaning or rule scope of a claim.
4. The verifier extracts again. Its findings pass the extraction boundary.
5. The script compares the verifier's statements with the claims that cite the unit. Two statements are equal when they are equal after each run of whitespace in text becomes one space.
6. An unverified claim whose statement the verifier reproduced gets `Upheld` with method `reproduced`.
7. A statement of the verifier that no claim of the unit states becomes a new claim by the verifier. A stale claim does not count, so the verifier's equal statement on a new revision is new.
8. Each unverified claim that the verifier did not reproduce goes back to it as one line. The result also lists the verifier's new claims with their ids, so that a rejection can name a replacement. The task is then judging.

### 11.2 Catalog import
1. The rows file is JSON Lines. Each row has `kind`, `system` and `path`. Kinds: `dataset`, `field`, `foreign_key` and `routine`.
2. A dataset row gives a dataset declaration and an optional description. A field row gives a field declaration with an optional data type, and an optional description. A routine row gives a process declaration in the system, and an optional description. A foreign key row gives a relationship with cardinality `many_to_one`.
3. Each claim cites its row as a passage. The quote copies only the members of the row that show the statement.
4. The source text of a view or a routine is written to a definition file. Each definition file gets extract tasks.
5. The producer is the script `catalog-import`.
6. A new export with any change is a new revision of the rows file. All claims of the earlier revision go stale. The import adds a claim for each row of the new revision.

## 12. Rule check for derivations
1. A submission that derives a dataset, or one of its fields, from another dataset forms a dataset flow. A field stands for its dataset.
2. For each flow, the script gets the rules that are required on the source dataset, as rule propagation (section 13) computes them.
3. For each such rule, a rule scope on the target dataset must exist, in the atlas or in the same submission. Any status answers.
4. If it is missing, the submission is refused. The problem line names the rule, its expression, the source and the target. It asks for status `holds` if the process applied the rule, and `required` if not.
5. The check is a pure function. The caller passes in the required rules of each source.

## 13. How rules propagate
1. The walk starts at the thing. It follows containers (field to dataset to system) and the sources of derivations in force, of every transformation type.
2. A rule scope on a system with a field name applies to each dataset of that system that has a field of that name. Letter case is ignored.
3. For each rule, the nearest scopes decide:
    1. A scope on the thing or on one of its containers decides for the thing. The nearest one in the container chain wins.
    2. Only where no such scope exists, the sources of the thing and of its containers decide, by the same rule, recursively.
4. A rule is `required` if any deciding scope is `required`. One input that arrives unfiltered is enough.
5. A `holds` scope ends a requirement from upstream on its path.
6. For the rendering of a dataset, derivations and scopes whose claims cite that rendering do not count.

## 14. Tools
All tools are in the `atlas` tool group of the shared server. Each tool takes `atlas_dir`, an absolute path.

| Tool | Caller | Purpose |
|---|---|---|
| `atlas_declare` | build skill | Record systems, codebases, concepts and other controlled statements that a person made. |
| `atlas_import_catalog` | build skill | Import the rows file of one system, keep its definitions, plan extract tasks for them. |
| `atlas_add_sources` | build skill | Read matching text files below a root, write readings, plan extract tasks. |
| `atlas_add_datasets` | build skill | Render each dataset of a system, write readings, plan extract tasks. |
| `atlas_plan_reviews` | build skill | Plan review tasks for units with unverified claims of agents or people. |
| `atlas_progress` | build skill | Task counts by kind and state, failed tasks with their first problem, claim counts by state. |
| `atlas_record_verdicts` | build skill | Record a person's verdicts on claims. |
| `atlas_claim_task` | extractor, verifier | Claim the next task. Returns the lease id, the unit as numbered lines and the declared things it names. |
| `atlas_submit_findings` | extractor, verifier | Submit findings. Returns the accepted count, the problems, or the claims to judge. |
| `atlas_submit_judgments` | verifier | Submit one judgment per listed claim. |
| `atlas_find` | lookup skill, build skill, subagents | Keys of things whose name, a given name or a description holds the text. |
| `atlas_about` | lookup skill, build skill | Every claim about one thing in every state, then the things it contains. |
| `atlas_upstream` | lookup skill | Derivations in force toward the origin, by step, and the gaps where the trace stops. |
| `atlas_downstream` | lookup skill | Derivations in force away from the thing, by step, and the gaps. |
| `atlas_rules` | lookup skill | The rules in force for a thing, with status, declaration and deciding scopes. |
| `atlas_query` | lookup skill, build skill | One read-only SQL statement on the database. At most 50 rows. |
| `atlas_schema` | lookup skill, build skill | The index tables and the view, with their comments. |

1. Results are lines of text. A fact that several claims state is one line, with each claim's id, state and citation.
2. A citation gives the revision of a document only at its first use in a result.
3. The schema of findings and judgments reaches the agent through the tool definition. A prompt does not repeat it.

## 15. Order of a build
1. Locate or create the atlas directory as a git repository. Call `atlas_progress`.
2. Declare the systems and codebases that the user confirms.
3. Import the catalog of each system.
4. Add the sources of each system and codebase, notes and glossaries included.
5. Declare the concepts that the notes define, after the user confirms them.
6. Start extractor subagents until no extract task is pending or claimed.
7. Plan reviews. Start verifier subagents until no review task is pending, claimed or judging.
8. Propose concepts for field names, declare the confirmed ones, call `atlas_add_datasets` for each system, and repeat steps 6 and 7.
9. Report the counts from `atlas_progress`.
10. Commit `catalog/`, `claims/`, `verdicts/` and `readings/` in the atlas directory.

A refresh repeats steps 1, 3 (for changed catalogs) and 4 to 10. A subagent does at most five tasks. The skill starts at most eight subagents at a time.

## 16. How each question is answered

| Question | Statements | Tools |
|---|---|---|
| Which columns does a service need? | Access with mode `read` by processes whose home is the service's codebase. A class that maps columns reads each mapped field. | `atlas_about` on the codebase lists its processes. `atlas_query` on `access` joined with `thing`. |
| Where does a column come from? | Derivation, followed toward the origin. A field also follows the derivations of its dataset. | `atlas_upstream` |
| Which process populates a table? | Access with mode `write`. The process of a derivation. | `atlas_about` on the dataset. |
| Partial traces and renames? | Gap on the thing or process where a trace stops. Derivation with `identity` for a rename. An indirect transformation for a partial input. | `atlas_upstream`, `atlas_downstream` |
| Which upstream systems are in use? | Derivation upstream of the datasets that the organization's processes write. Each key names its system. | `atlas_upstream`, `atlas_query` |
| Which columns hold the same data under different names? | Meaning of each field to one concept. A `narrower` match with its restriction for a subset. | `atlas_query` on `meaning` by concept, `atlas_about` on the concept. |
| Which filters must a query apply? | Rule scope, propagated as section 13 describes. | `atlas_rules` |

## 17. Concerns
1. Names that agents choose can still differ between units. Two units can declare one process, rule or dataset under two keys. The claim-task result lists declared things whose names occur in the unit. A problem line suggests keys with the same last name. The path rule for processes is in the schema. No check merges two keys for one thing.
2. Claims by a script are never reviewed. The atlas treats them as exact, but they stay unverified.
3. Claims that a verifier adds stay unverified. A unit gets one review only.
4. Claims with a report as evidence are never reviewed. A person's verdict is the only way to change their state.
5. Text fields that copy the source can differ in form: letter case, quotes, a data type spelling. The review comparison ignores only whitespace. Such a difference sends a correct claim to judgment. In the rendering, two spellings of one data type show as two types.
6. SQL from an agent runs without a parse. The driver gets the text unchanged. The reader engine keeps the database read-only. The result is bounded to 50 rows, but the run time has no bound. The agent can also read the ledger tables, which the schema tool does not list.
7. The verifier's tier is set in its subagent definition. A harness can ignore that setting or map the top tier to a weaker model. The server cannot check this. The agent name and model that a worker passes are self-reported. The rule that a worker never reviews its own extraction uses these names.
8. The person's name in `atlas_record_verdicts` is an argument. The tool does not verify it. A person's latest verdict overrides all verdicts of agents.
9. Each lookup syncs the index in an immediate transaction of the writer engine. A lookup waits while a build writes, up to the busy timeout.
10. The rendering of a dataset changes when any other knowledge of the dataset changes. Its next rendering is a new revision. All claims on the earlier rendering then go stale, and the dataset is extracted and reviewed again.
11. A catalog export with any change makes every claim of the earlier export stale. The import writes a new claim for each row, so the claim files grow with each changed export.
12. The ledger is local. A new clone of the atlas has no tasks and no source matches. Reviews cannot be planned for claims whose unit is not in the ledger. A file that an earlier plan found and that is gone is not noticed.
13. A declaration that goes stale removes the thing from the declared keys. Claims in force that mention that thing stay in the statement tables.
14. Claim files are named by the writer name. All extractors write to one file. Two clones that build at the same time give a merge conflict in git on that file.
15. The sync notices a rewritten file only through its last loaded line. A change before that line, with the last line unchanged in place, is not noticed until the index is rebuilt. Deleting `.work/` forces a rebuild, but also deletes the ledger.
16. A future migration that changes a derived table must delete the offset rows. No check enforces this.
17. A claim with the same statement and evidence from a second producer has the same id. The file keeps both records. The index keeps only the first.
18. The model cannot hold these kinds of knowledge yet: the definition of a view or routine as a statement (it is kept only as a file), owners, schedules and the order in which processes run, value domains and units of measure, data volume and quality, and access rights. Knowledge that fits no statement type is not stored.
19. A catalog foreign key can refer only to a dataset in the same system. A rows file holds one system.

## 18. Concepts and modules

| Concept | Module in `catalog/server/src/agent_skills_mcp/` |
|---|---|
| Slugs, claim ids | `atlas/base.py` |
| Things, references, keys | `atlas/refs.py` |
| Statements, comparison key | `atlas/statements.py` |
| Claims, evidence, producers, verdicts, readings | `atlas/claims.py` |
| Record files | `atlas/files.py` |
| Units, revisions, line splitter | `atlas/units.py` |
| Extraction boundary, rule check | `atlas/submission.py` |
| Review and judgments, a person's verdicts | `atlas/review.py` |
| Controlled declarations | `atlas/declaration.py` |
| Catalog import | `atlas/catalog.py` |
| Engines, pragmas, migration at open | `atlas/db.py` |
| Tables and the view | `atlas/orm.py`, `atlas/migrations/` |
| Statement builders | `atlas/queries/` |
| States, lookups, rule propagation | `atlas/index.py` |
| Sync and rebuild | `atlas/sync.py` |
| Tasks and leases | `atlas/ledger.py` |
| Text lines of results and renderings | `atlas/render.py` |
| Operations on one atlas directory | `atlas/service.py` |
| Tools | `tools/atlas_build.py`, `tools/atlas_lookup.py` |
