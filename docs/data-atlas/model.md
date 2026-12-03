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
2. A process in code: each segment of the file's path relative to the codebase as its own name, then the names of the function or class. The home is the codebase. No segment is escaped with `%2F`.
3. A file that runs as a whole: the segments of its path alone.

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
4. The verdicts that count: if a person gave a verdict, only the latest verdict of a person counts. Otherwise all verdicts count.
5. The index computes the state of each claim. It applies the rules in this order:

| Order | State | Rule |
|---|---|---|
| 1 | rejected | Every verdict that counts rejects the claim. |
| 2 | stale | The claim cites a document. The latest reading of that document has another revision than the claim cites, and that reading does not keep the claim (section 7). |
| 3 | unverified | The claim has no verdict. |
| 4 | upheld | Every verdict that counts upholds the claim. |
| 5 | contested | Some verdicts uphold and some reject the claim. |

6. "Latest" orders by the recorded time, then by load order.
7. A rejected claim stays rejected. It never becomes stale.
8. A claim with a report as evidence is never stale.
9. A lookup result names the person when a person's verdict decided the state. It names the producer of an unverified claim, so that a reader can tell a claim of a verifier from a claim of an extractor.
10. The statement tables of the index hold only claims that are unverified, upheld or contested. A rejected or stale claim stays in the claim table with its state.
11. A thing is declared while at least one of its declarations is neither rejected nor stale.

## 7. Readings and the stale rule
1. A reading says: the atlas saw this document at this revision at this time. It has no line range.
2. A reading also lists the claims that it keeps (`kept`).
3. The revision of a document is the first 16 hexadecimal digits of a SHA-256 hash of its text.
4. A script writes readings when it plans or imports a document. The producer is a script. A worker's submission writes no reading.
5. A script writes a reading only if the latest reading of the document has another revision.
6. Before it writes a reading, the script checks each claim of the document that cites another revision and is not rejected, a stale claim included. If the claim's quote occurs in the new text, the reading keeps the claim. The check counts each run of whitespace, line breaks included, as one space.
7. A stale claim whose quote comes back in a later revision is kept by that revision's reading. A claim comes back when its quote comes back.
8. A rejected claim is never kept. It stays rejected and never shows as stale.
9. One statement is in force once. The reading does not keep a claim if a claim that cites the new revision, and is not rejected, has the same comparison key (section 11.1). Of several claims with one comparison key, the reading keeps only the first: a claim in force before a stale claim, then the earliest.
10. A kept claim keeps its id, its verdicts and its state. Its citation still names the revision and the lines where it was read.
11. A claim that the latest reading does not keep, and that cites another revision, is stale. Its source text is gone. It is history, not a fact.
12. A document that a plan covered before and that is gone now gets a reading at the revision of the empty text. The empty text keeps no claim, so all its claims that are not rejected go stale.
13. When a reading is loaded, the index computes the state of each claim of that document again. A claim goes stale when the new revision is seen, not when a worker finishes.
14. When the script writes a reading, the unfinished tasks of other revisions of the document end as superseded (section 10.1).
15. The same rule covers source files, definition files, dataset renderings and catalog rows files. A meaning claim on a field line that did not change survives a new rendering.

### 7.1 A statement that the atlas already holds
1. A claim holds its statement while it is unverified, upheld or contested.
2. A new statement that a claim of the same document already holds creates no second claim. This applies to an extraction, a review and a catalog import.
3. A new statement creates no claim either if a rejected claim of the same document has the same comparison key and its quote occurs in the text that the new claim cites: the text of the unit, or the rows file of a catalog import. A rejection stands while the text that it judged stands.
4. Two statements are the same statement when their comparison keys are equal (section 11.1).
5. A stale claim holds no statement, and neither does a rejected claim whose quote is gone. A new revision can therefore state it again as a new claim.

## 8. Files of an atlas directory
The atlas directory is its own git repository. The server picks it from the project, and no person names it:

1. The project is the git repository that holds the agent's working directory, or that directory when no repository holds it.
2. The atlas directory is `<data_dir>/atlases/<project folder>-<hash>`. The hash is the start of the SHA-256 of the URL of the project's `origin` remote, or of the project's path when it has no such remote. So every clone of one repository shares one atlas.
3. `atlas_locate` returns the directory, and creates it with `git init` when it is missing.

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
    1. The derived index: one table per statement type, and the tables `claim`, `mention`, `reading`, `kept` and `verdict`.
    2. The load offsets: the table `source_file`, one row per record file.
    3. The ledger: the tables `task`, `lease` and `source_match`.
2. The index and the offsets are derived. The ledger is local state and is not derived.
3. All SQL in Python goes through SQLAlchemy 2. Tables are declarative ORM classes in one module, with a naming convention and explicit SQL types. Statements are Core statements built from these classes and run on a `Connection`. No `Session` is used.
4. Statement builders are pure functions. Functions that take a `Connection` run the statements and map rows to dataclasses or Pydantic models.
5. Each column whose meaning is not clear from its name has a comment. The schema tool prints the tables, columns and comments from the metadata.
6. Alembic owns the schema. The server runs Alembic from code, without an ini file, when it opens the database of a directory for the first time in a process. The migration runs inside one immediate transaction. After the migration, a foreign key check runs.
7. The view `rule_in_scope` is created in a migration. Python code refers to it through a table object in a separate metadata, so Alembic does not compare it.
8. The engine is synchronous. The database file is made in WAL mode under a name of its own, a draft, and then gets its name by a hard link. The link fails if another process made the file first. WAL mode stays with the file.
    1. The atlas directory needs a file system with hard links. On another file system, opening a new atlas fails with an error that says so.
    2. A draft is needed only until the database file exists. A process whose draft is removed after that finds the file and uses it. So each open removes, once the database file exists, every draft and its journal files that a crash left.
9. The writer engine passes the driver a `timeout` of five minutes, which sets the busy timeout when the driver opens the file, before any statement. Before the first `BEGIN IMMEDIATE` of each driver connection, the `begin` listener turns on foreign keys and sets normal synchronous mode with `text()`, because the foreign key pragma does nothing inside a transaction.
10. Each database has two engines:
    1. The writer engine serves the code that writes. Each of its transactions is an immediate transaction. Writers of one atlas, also in different processes, run one after another.
    2. The reader engine serves the lookups and SQL from an agent. It opens the file in read-only mode and opens a new connection for each use. Each of its transactions is a deferred transaction. It reads one snapshot and takes no write lock.
11. An authorizer on each connection of the reader engine refuses each part of a statement except a select, a function call, a recursive common table expression, a transaction and a read. It refuses a read of a ledger table and of the tables of SQLite itself. So the database refuses a write, `ATTACH`, `VACUUM INTO` and a pragma.
12. SQL from an agent has a time bound, the setting `query_time`. A progress handler stops the statement when the bound has passed. The handler runs only between two steps of a statement, and one function call on a long text is one step. So the reader engine limits each string and blob to ten million bytes, far more than a value or a row of the index, and one function call cannot build a value of gigabytes.
13. The atlas directory must exist. Opening a database does not create it.
14. A registry in the server's lifespan holds the engines of each opened directory. It disposes them at the end. An engine whose migration failed is disposed, and the next open migrates again.

### 9.1 Transactions
1. A build tool runs the sync, its reads and its writes in one immediate transaction of the writer engine. A write to the record files and its change of task state happen in that transaction.
2. A lookup tool first syncs the index in an immediate transaction of the writer engine, and commits. Then it reads in a transaction of the reader engine. The read holds no write lock.

### 9.2 Sync and rebuild
1. Each tool call syncs the index first.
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
6. Planning is idempotent. The same document, revision, lines and kind give no second task. A superseded task is pending again when a plan finds its unit again, because its document is back at that revision.
7. The rendering of a dataset shows its names and descriptions, the processes that write it, its dataset-level sources with the transformation, the rules in force, and one line per field with types, names and descriptions. Claims that cite the rendering itself are left out of it.
8. A claim-task result gives the lease id, the document, the thing it is about and the unit as numbered lines. It then lists declared things by key, at most `listed_keys`:
    1. For a file unit: the systems and codebases, the concepts whose name occurs in the unit text, and the other declared things that the unit names. Each listed dataset has its field names and the rules in scope, with key, status and expression.
    2. For a dataset rendering: all concepts, and the other declared things that the rendering names. It does not repeat the fields and rules of the rendered dataset.
    3. For a review task: also the processes and rules that the claims of the unit declared.

### 10.1 Task states

| State | Kind | Meaning |
|---|---|---|
| pending | extract, review | Waits for a worker. |
| claimed | extract, review | A worker holds a lease and must submit findings. |
| judging | review | The verifier must judge the claims it did not reproduce. |
| done | extract, review | The task ended with records. It keeps its worker. |
| failed | extract, review | The last refusal used the last attempt. It keeps its problems. |
| superseded | extract, review | The document was seen at another revision before the task ended. The task ended without a result. Progress counts it apart from failed tasks. |

Each state is a separate type. A stored row that lacks a field its state needs raises an error.

### 10.2 Leases and attempts
1. A worker claims the oldest open task of a kind. An open task is pending, or claimed or judging with a lease older than the lease time.
2. Each claim writes a new lease. The id that the claim result prints is the lease id.
3. A submission under a lease that is not the latest lease of its task is refused. A submission to a superseded task is refused with a text that says that the document changed.
4. A judging task that another worker claims starts again in state claimed. Its list of claims to judge is cleared. Verdicts and claims of the earlier lease stay.
5. A worker never gets the review task of a unit whose extract task it held last, by agent name and model.
6. A refused submission adds one attempt. The refusal that reaches the attempt limit fails the task.
7. A submission whose arguments do not parse also costs an attempt if its task id parses.
8. A submission with zero findings is valid. It completes the task.
9. Each change of a task checks that the state, lease, lease time and attempts are as the caller read them.

### 10.3 Settings

The defaults are in `AtlasSettings` in `settings.py`.

| Setting | Meaning |
|---|---|
| `unit_lines` | The most lines in one unit. |
| `lease` | How long a worker holds a task. |
| `max_attempts` | Refusals after which a task fails. |
| `listed_keys` | The most keys in a claim-task result. |
| `listed_problems` | The most problems in a refusal. |
| `listed_matches` | The most keys in an `atlas_find` result. |
| `listed_facts` | The most lines of facts in an `atlas_about` or `atlas_rules` result. |
| `listed_contents` | The most contained things in an `atlas_about` result. |
| `listed_steps` | The most derivation lines in a trace. |
| `listed_gaps` | The most gap lines in a trace. |
| `query_rows` | The most rows of one SQL statement from an agent. |
| `query_line_width` | The most characters of one row of an agent's SQL result before the row is cut. |
| `query_time` | The longest run of one SQL statement from an agent. |

## 11. Boundaries
Each boundary parses its input and checks it before a record is written. One problem refuses the whole input. A refusal lists every problem, each with its position. A finding that does not parse does not stop the checks of the other findings, so all problems come back in one pass.

| Boundary | Caller | Accepts | Refuses |
|---|---|---|---|
| Extraction | An extracting agent or a verifier, on a claimed task. | Findings: one statement, a line range and a quote each. Declarations of datasets, fields, processes and rules, and all other statement types. | A statement that does not parse. Lines outside the unit. A quote that is not in the cited lines (whitespace is ignored). A mention of an undeclared thing. A process path that breaks the path rule (section 11.3). A new rule that repeats a rule in scope (section 11.3). A missing rule scope on a derived dataset (section 12). A declaration of a system, codebase or concept. |
| Review | The review script, after a verifier's findings pass the extraction boundary. | See section 11.1. | As for extraction. |
| Judgments | A verifier, on a judging task. | One judgment per listed claim: upheld with method `stated` or `implied`, or rejected with a reason and an optional replacement. The listed claims are read by the ids that the task lists. | A claim that is not listed. A listed claim without a judgment. Two judgments of one claim. A replacement that is not a claim of the unit or a listed claim, or the judged claim itself. A second submission of findings, with a text that says to submit the judgments. |
| Controlled declarations | The orchestrating agent, for a person. | Declarations of all kinds, names, descriptions, concept relations and rule scopes, with a report as evidence. The producer is the agent. | A mention of an undeclared thing. Any derivation, access, meaning, formula or gap. |
| A person's verdicts | The orchestrating agent, with the person's name. | Judgments on any claim that the index holds. A replacement can be any such claim. The producer is a person. | An id that the index does not hold. Two judgments of one claim. A claim that replaces itself. |
| Catalog import | The import script. | A rows file of one declared system (section 11.2). | A row that does not parse, an empty text, an unknown member, a row of another system, a thing declared twice in the file, a mention of an undeclared thing. Each problem names its line. |

1. A problem about an undeclared thing suggests up to three declared keys of the same kind with the same last name.
2. A slug field says in its schema and in its error that it takes the bare name.
3. Each build tool refuses an atlas directory that does not exist, as the lookup tools do.

### 11.1 Review
1. A claim belongs to a unit in two cases:
    1. It cites lines of the unit at the unit's revision, and the latest reading of its document does not keep it for another revision.
    2. The latest reading of its document keeps it, and the unit is the first unit of the latest revision, in the order of lines, whose text holds its quote. A kept claim belongs to one unit only. One function decides this for review planning and for the claims of a unit.
2. Review tasks are planned for the extract units that hold unverified passage claims of agents or people. A kept claim is reviewed in the one unit that it belongs to. A script's claims are not reviewed.
3. A unit gets one review task. The claims that its verifier adds stay unverified.
4. The verifier gets the unit text and the declared things that the unit names. It also gets the keys of the processes and rules that the claims of the unit declared. It sees no derivation, access, meaning or rule scope of a claim.
5. The verifier extracts again. Its findings pass the extraction boundary. All its findings go into its first accepted submission. After that submission, the task is done or waits for judgments, and it takes no more findings.
6. The script compares the verifier's statements with the claims of the unit that the verifier did not produce. A verifier never upholds its own claim.
7. The comparison key of a statement ignores each difference of whitespace in text. It also ignores an optional field that only copies source text and without which the statement is the same statement: the data type of a field declaration and the expression of a derivation. A required text field counts. A condition that an agent writes counts too: the expression of a rule declaration and the restriction of a meaning. `deleted_at is null` and `deleted_at is not null` are two statements.
8. An unverified claim whose statement the verifier reproduced gets `Upheld` with method `reproduced`.
9. A statement of the verifier that no claim of the document holds (section 7.1), in the text of the unit, becomes a new claim by the verifier.
10. Each unverified claim that the verifier did not reproduce goes back to it as one line. The result also lists the verifier's new claims with their ids, so that a rejection can name a replacement. The task is then judging.

### 11.2 Catalog import
1. The rows file is JSON Lines. Each row has `kind`, `system` and `path`. Kinds: `dataset`, `field`, `foreign_key` and `routine`.
2. A dataset row gives a dataset declaration and an optional description. A field row gives a field declaration with an optional data type, and an optional description. A routine row gives a process declaration in the system, and an optional description. A foreign key row gives a relationship with cardinality `many_to_one`.
3. Each claim cites its row as a passage. The quote copies only the members of the row that show the statement.
4. The source text of a view or a routine is written to a definition file. Each definition file gets extract tasks.
5. The producer is the script `catalog-import`.
6. A new export with any change is a new revision of the rows file. A claim of the earlier revision whose quote occurs in the new revision is kept (section 7). The other claims of the earlier revision go stale. The import adds a claim only for a statement that no claim of the rows file holds (section 7.1).

#### 11.2.1 Rows file format
1. One JSON object per line. Only a line feed ends a line. Blank lines are skipped, and line numbers count every line of the file.
2. One file holds the catalog of one system that the atlas already declares. Each row names that `system` by its bare name, without `system:`.
3. `path` is the list of names from the system to a dataset or routine, as the catalog spells them, at any depth: for example database, schema and table.
4. The row kinds and their members:

| `kind` | Thing | Required | Optional |
|---|---|---|---|
| `dataset` | A table or a view. | `system`, `path` | `description` (the comment), `definition` (the SQL of a view) |
| `field` | A column. | `system`, `path` (of its dataset), `field` | `data_type` (as the catalog reports it), `description` (the comment) |
| `foreign_key` | One constraint. | `system`, `path` and `fields` of the referencing dataset, `target_path` and `target_fields` of the referenced dataset, both lists in key order | |
| `routine` | A stored procedure or function. | `system`, `path` | `description`, `definition` (its source) |

5. Leave out an optional value or give null. Empty text is refused, so an export query turns an empty comment into null. An unknown member is refused.
6. A row may mention a dataset that another line of the same file declares.
7. One bad row refuses the whole file.
8. The quote of a claim copies the members that identify the row and those that show the statement, never a definition.

### 11.3 Names that the extraction boundary checks
1. A process that a finding declares with a codebase as home, on a file of that codebase, has the segments of the file's relative path as the first names of its path. The boundary refuses another path. The problem prints the expected first names.
2. A file that creates a database routine declares a database process. Its home is the system, and its path is the qualified name, split at the dots.
3. A new rule whose expression equals the expression of a rule in scope, of either status, on a dataset that the submission mentions is refused. A field stands for its dataset. So a rule that holds only on the target of a derivation still counts for a new rule on the source. The comparison ignores whitespace and letter case. The problem names the existing rule.

## 12. Rule check for derivations
1. A submission that derives a dataset, or one of its fields, from another dataset forms a dataset flow. A field stands for its dataset.
2. For each flow, the script gets the rules that a scope of their own requires on the source dataset or on its containers, as rule propagation (section 13) decides them. A rule that reaches the source only through derivations is left out. The derivation that brought it to the source already needed its status, and propagation still carries it to the target.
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
All tools are in the `atlas` tool group of the shared server. Each tool other than `atlas_locate` takes `atlas_dir`, the directory that `atlas_locate` returns.

| Tool | Caller | Purpose |
|---|---|---|
| `atlas_locate` | build skill, lookup skill | The atlas directory of the project that holds a working directory (section 8). Creates it as a git repository when it is missing. |
| `atlas_declare` | build skill | Record systems, codebases, concepts and other controlled statements that a person made. |
| `atlas_import_catalog` | build skill | Import the rows file of one system, keep its definitions, plan extract tasks for them. |
| `atlas_add_sources` | build skill | Read matching text files below a root, write readings, plan extract tasks. |
| `atlas_add_datasets` | build skill | Render each dataset of a system, write readings, plan extract tasks. |
| `atlas_plan_reviews` | build skill | Plan review tasks for units with unverified claims of agents or people. |
| `atlas_progress` | build skill | Task counts by kind and state, superseded tasks included, failed tasks with their first problem, claim counts by state. |
| `atlas_record_verdicts` | build skill | Record a person's verdicts on claims. |
| `atlas_claim_task` | extractor, verifier | Claim the next task. Returns the lease id, the unit as numbered lines and the declared things that section 10, item 8 lists. |
| `atlas_submit_findings` | extractor, verifier | Submit findings. Returns the accepted count, the problems, or the claims to judge. |
| `atlas_submit_judgments` | verifier | Submit one judgment per listed claim. |
| `atlas_find` | lookup skill, build skill, subagents | Keys of things whose name, a given name or a description holds the text. Letter case is ignored, and a space, `_` and `-` match each other. |
| `atlas_about` | lookup skill, build skill | Every claim about one thing that is not rejected, for a dataset also the relationships of its fields, then the things it contains, then the count of rejected claims that it left out. |
| `atlas_upstream` | lookup skill | Derivations in force toward the origin, by step, and the gaps where the trace stops. The trace of a field follows the derivations of that field and the dataset-level derivations of its dataset. |
| `atlas_downstream` | lookup skill | Derivations in force away from the thing, by step, and the gaps. |
| `atlas_rules` | lookup skill | The rules in force for a thing, with status, declaration and deciding scopes. |
| `atlas_query` | lookup skill, build skill | One select statement on the index tables and the view, with no quoted text, with each value in `parameters` and named in the statement as `:name`. At most `query_rows` rows and `query_time`. |
| `atlas_schema` | lookup skill, build skill | The index tables and the view, with their comments. |

1. Results are lines of text. A fact that several claims state is one line, with each claim's id, state and citation. A state that a person's verdict decided names the person. An unverified state names its producer.
2. A citation gives the revision of a document only at its first use in a result.
3. The schema of findings and judgments reaches the agent through the tool definition. A prompt does not repeat it.
4. SQL from an agent runs inside `text()`. The agent names each value, such as a key, a claim state or a name pattern, as `:name` in the statement and gives it in `parameters`, so a value reaches the database only as a bound parameter. The tool refuses a statement that holds a single quote, which covers text and blob literals and an apostrophe in a comment. Otherwise it refuses a name without a value and a value that the statement does not name, and lists every such problem in one answer. The reader engine turns off SQLite's reading of an unknown double-quoted word as text (`SQLITE_DBCONFIG_DQS_DML`), so a double-quoted word is only a name.
5. The lookup skill tells an agent not to use a stale claim as a fact.

## 15. Order of a build
1. Call `atlas_locate` with the working directory. Call `atlas_progress`.
2. Declare the systems and codebases that the user confirms.
3. Import the catalog of each system.
4. Add the sources of each system and codebase, notes and glossaries included.
5. Declare the concepts that the notes define, after the user confirms them.
6. Start extractor subagents until no extract task is pending or claimed.
7. Plan reviews. Start verifier subagents until no review task is pending, claimed or judging.
8. Propose concepts for field names, declare the confirmed ones, call `atlas_add_datasets` for each system, and repeat steps 6 and 7.
9. Report the counts from `atlas_progress`.
10. Commit `catalog/`, `claims/`, `verdicts/` and `readings/` in the atlas directory.

A refresh repeats step 1, step 3 for changed catalogs and step 4, then steps 6 and 7 for the new tasks, then `atlas_add_datasets`, steps 6 and 7 again, and steps 9 and 10. A claim whose quote is still in the new source keeps its state. A subagent does at most five tasks. The skill starts at most eight subagents at a time.

## 16. How each question is answered

| Question | Statements | Tools |
|---|---|---|
| Which columns does a service need? | Access with mode `read` by processes whose home is the service's codebase. A class that maps columns reads each mapped field. | `atlas_about` on the codebase lists its processes. `atlas_query` on `access` joined with `thing`, with the codebase key as a parameter, as in `where thing.container = :codebase`. |
| Where does a column come from? | Derivation, followed toward the origin. A field also follows the dataset-level derivations of its dataset. | `atlas_upstream` |
| Which process populates a table? | Access with mode `write`. The process of a derivation. | `atlas_about` on the dataset. |
| Partial traces and renames? | Gap on the thing or process where a trace stops. Derivation with `identity` for a rename. An indirect transformation for a partial input. | `atlas_upstream`, `atlas_downstream` |
| Which upstream systems are in use? | Derivation upstream of the datasets that the organization's processes write. Each key names its system. | `atlas_upstream`, `atlas_query` |
| Which columns hold the same data under different names? | Meaning of each field to one concept. A `narrower` match with its restriction for a subset. | `atlas_query` on `meaning` by concept, with the concept key as a parameter, as in `select asset, match from meaning where concept = :concept`. `atlas_about` on the concept. |
| Which filters must a query apply? | Rule scope, propagated as section 13 describes. | `atlas_rules` |

## 17. Concerns
1. Names that agents choose can still differ between units. Two units can declare one dataset under two keys. The claim-task result lists declared things whose names occur in the unit. A problem line suggests keys with the same last name. The boundary checks the path of a process in code (section 11.3). No check merges two keys for one thing.
2. Two agents can still declare two rules for one condition if they spell the expression differently. The boundary compares expressions only after it removes differences of whitespace and letter case.
3. Claims by a script are never reviewed. The atlas treats them as exact, but they stay unverified.
4. Claims that a verifier adds stay unverified. A unit gets one review only.
5. Claims with a report as evidence are never reviewed. A person's verdict is the only way to change their state.
6. Text fields that copy the source can differ in form: letter case, quotes, a data type spelling. The review comparison ignores whitespace and optional fields that only copy the source. A difference in a required text field sends a correct claim to judgment. In the rendering, two spellings of one data type show as two types.
7. A reading keeps a claim when its quote occurs anywhere in the new text. A short quote can occur in another place of the document, after the cited lines changed. The claim then stays in force, and a stale claim comes back. A rejected statement is likewise not claimed again while its short quote occurs anywhere in the unit.
8. A kept claim cites the lines of the revision where it was read. In the new revision, the quote can be on other lines.
9. SQL from an agent runs inside `text()` without a parse of its grammar, and its values are bound parameters. The authorizer limits what a statement can do, and the time bound stops a long statement. The authorizer allows every function that the driver offers. A statement holds no text or blob literal, but functions can still build text from numbers, such as `char`, `printf` and `hex`. The tool does not chase them: the authorizer, the read-only connection, the length limit and the time bound bound what such a statement can do.
10. The verifier's tier is set in its subagent definition. A harness can ignore that setting or map the top tier to a weaker model. The server cannot check this. The agent name and model that a worker passes are self-reported. The rule that a worker never reviews its own extraction, and the rule that a verifier never upholds its own claim, use these names.
11. The person's name in `atlas_record_verdicts` is an argument. The tool does not verify it. A person's latest verdict overrides all verdicts of agents.
12. A lookup syncs the index in an immediate transaction of the writer engine before it reads. While a build writes, the sync waits, up to the busy timeout. The read itself takes no write lock.
13. The rendering of a dataset changes when other knowledge of the dataset changes. Claims whose quote is gone from the new rendering go stale, and the changed units are extracted and reviewed again.
14. A rendering shows no field-level derivations. A meaning task cannot see where a single field comes from.
15. The ledger is local. A new clone of the atlas has no tasks and no source matches. Reviews cannot be planned for claims whose unit is not in the ledger. A file that an earlier plan found and that is gone is not noticed. A reading that arrives from another clone supersedes no local task.
16. A declaration that goes stale removes the thing from the declared keys. Claims in force that mention that thing stay in the statement tables.
17. Claim files are named by the writer name. All extractors write to one file. Two clones that build at the same time give a merge conflict in git on that file.
18. The sync notices a rewritten file only through its last loaded line. A change before that line, with the last line unchanged in place, is not noticed until the index is rebuilt. Deleting `.work/` forces a rebuild, but also deletes the ledger.
19. A future migration that changes a derived table must delete the offset rows. No check enforces this.
20. A claim with the same statement and evidence from a second producer has the same id. The file keeps both records. The index keeps only the first.
21. A physical replica that a process reads is not recorded.
22. A target table that a process decides at run time is not declared. The trace has a gap on the process only, and no dataset shows the gap.
23. A glossary formula that names no field cannot be stated. A formula needs fields as its inputs.
24. The model cannot hold these kinds of knowledge yet: the definition of a view or routine as a statement (it is kept only as a file), owners, schedules and the order in which processes run, value domains and units of measure, data volume and quality, and access rights. Knowledge that fits no statement type is not stored.
25. A catalog foreign key can refer only to a dataset in the same system. A rows file holds one system.

## 18. Concepts and modules

| Concept | Module in `catalog/server/src/agent_skills_mcp/` |
|---|---|
| Bare names, claim ids | `atlas/base.py` |
| Things, references, keys | `atlas/refs.py` |
| Statements, comparison key | `atlas/statements.py` |
| Claims, evidence, producers, verdicts, claim states, readings, the quote check of kept claims, the reading of a changed document | `atlas/claims.py` |
| Record files | `atlas/files.py` |
| Units, windows, revisions, line splitter | `atlas/units.py` |
| Accepted or refused: the result of a boundary | `atlas/boundary.py` |
| Extraction boundary, rule check | `atlas/submission.py` |
| Review and judgments, a person's verdicts | `atlas/review.py` |
| Controlled declarations | `atlas/declaration.py` |
| Catalog import, file names of catalog documents | `atlas/catalog.py` |
| Engines, pragmas, the authorizer, the time bound, migration at open | `atlas/db.py` |
| Tables and the view | `atlas/orm.py`, `atlas/migrations/` |
| Statement builders | `atlas/queries/` |
| State changes, lookups, rule propagation, SQL from an agent | `atlas/index.py` |
| What the index knows of one dataset | `atlas/datasets.py` |
| Values of SQL from an agent, table descriptions | `atlas/agent_sql.py` |
| Sync and rebuild | `atlas/sync.py` |
| Tasks and leases | `atlas/ledger.py` |
| Text lines of results and renderings | `atlas/render.py` |
| Operations on one atlas directory | `atlas/service.py` |
| Tools | `tools/atlas_build.py`, `tools/atlas_lookup.py` |
