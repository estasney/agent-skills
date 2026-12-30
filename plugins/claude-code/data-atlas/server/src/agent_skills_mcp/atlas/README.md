# Data Atlas

Data Atlas reads your files and stores what they name. Give an agent a folder. It reads each part of the text and marks the names that it finds. It records the entity that each marked name means. Then ask what a name means and where it is used. The export writes the database as RDF.

## How it works

1. An ingest adds the files below a root folder to the inventory. It stores the whole text of each text file and cuts it into ranges.
2. An agent reads each range and marks the names that it finds in the text.
3. The agent says which entity each marked name means. It creates the entity when Data Atlas does not have it.
4. Search and lookup answer from what was recorded.

Steps 2 and 3 are entity recognition and resolution. Recognition is step 2. Resolution is step 3.

The data-atlas plugin has an MCP server with one tool for each step. [tools/](tools) has one function for each tool. The docstring of the function is the text that an agent reads.

## The inventory

`atlas_ingest_location` ingests the files below a root folder that git does not ignore. A folder outside a repository has only its own `.gitignore` files. A folder with its own repository inside the root folder is not read. Ingest that folder as a root folder of its own. The reply has two counts: the files, and the new ranges to mark. When `new_ranges` is 0, these files are already ingested.

A file in the inventory is not an entity. An agent links a file to an entity with `atlas_edit_entity`, and unlinks it the same way. `atlas_get_entities` returns the linked files. A file has at most one entity, as a Wikipedia page has at most one Wikidata item. A link to a file that another entity has is refused.

A content of a file is the whole text that an ingest found in the file. The database stores that text one time. A file whose bytes are not UTF-8, or have a NUL byte, is not text. It is in the inventory and has no content.

The next ingest of a root folder brings the inventory in line with the disk.

- A changed file gets a new content with new ranges. The earlier content stays, with its ranges and their mentions.
- A file back at an earlier content gets the ranges of that content again. That content is not stored or cut a second time.
- A file that is gone or ignored keeps its records. Its ranges leave the work.
- A file that the server cannot read is skipped. It is not in the inventory until an ingest can read it.

## Ranges

A range is a part of the text of one content of a file. The database stores the text of the content whole, and a range stores only where it starts in that text. The first range of a content starts at the start of the text. Each range ends where the next range of its content starts, and the last range ends at the end of the text. So the ranges of a content, one after the other, are the whole text. No two of them overlap, and no text is between two of them.

A range ends at its last line end within the size limit. A line longer than the limit is cut at the limit.

A range has three stages: `mark`, `resolve` and `done`. The `mark` stage is entity recognition. The `resolve` stage is entity resolution. The server does not hand ranges to agents. `atlas_list_pending_ranges` gives the ranges below a root folder that are not done, and the agent that starts the workers gives each worker its ranges. A range that a worker leaves unfinished stays at its stage with its marks and its resolutions.

An agent marks each place where the text has a name with `atlas_mark_range`. It sends each mark as a Text Directive in the form `text=[prefix-,]start[,end][,-suffix]`. A directive must match exactly one place in the range. One directive that does not fails the whole call: the server stores no mark of that call, and the error names each such directive. The reply has the number of marks that the call stored.

The one argument `marks` has the range, the directives and `complete`. `complete` says whether the range has all its marks. A call with `complete` false leaves the range at the `mark` stage, so a later call can bring more marks. A call with `complete` true moves the range to the `resolve` stage. A range with no name gets null for the directives, and `complete` is then true. `marks` is a union of two shapes, and `complete` selects the shape, so null for the directives with `complete` false has no shape and Pydantic refuses it.

All marks of one name in a range are one mention, and one resolution covers the mention. A mention has an M id. The quotes of a mention are the exact texts of its marks. They are a set: each exact text is there one time. `atlas_list_unresolved_mentions` gives the mentions of a range that have no entity yet. Each one has its quotes and its candidates, which are the entities with a name like the name of the mention.

A resolution is a mention and the entity that it means. `atlas_resolve_mentions` stores the resolutions of a range at the `resolve` stage. One mention or one entity that the database does not have fails the whole call. The reply lists the mentions of the range that are still unresolved. A range at the `resolve` stage with no unresolved mention is done. So the last resolution of a range finishes it, and a range with no mention is done when its marks are complete. `atlas_revise_resolutions` changes the entity of mentions of ranges that are done.

## Entities

An entity has a label, a description and aliases. `atlas_create_entities` creates entities, and the reply has the Q id of each one. A resolution names an entity that exists, as a statement in Wikidata names an item that exists. Each exact text of a mention becomes an alias of the entity that the mention gets.

No two entities have the same label and the same description. Case and extra white space do not count. A merged id is not an entity of its own for this rule: the kept entity can take the label and the description of an id that was merged into it. A new entity with the label and the description of an entity fails the whole call, and the error names that entity. Two new entities in one call with the same label and description fail the whole call too.

A merge joins entities that are the same thing. The entity with the lowest id is kept. It gets the mentions of the others. Their labels and their aliases become its aliases. Each other id redirects to the kept entity. `atlas_get_entities` answers a merged id with the kept entity, as a Wikidata redirect does. That result names the merged id in `redirected_from`.

An edit makes one change, and the `kind` of the change says which: `relabel`, `describe`, `add_aliases`, `link_files` or `unlink_files`. An edit replaces the label or the description, or adds aliases. The old label becomes an alias. An edit can also link files of the inventory to the entity. A merge moves the linked files to the kept entity.

## Search

A search first looks for a label or an alias that equals the name. Case and extra white space do not count. The name without these differences is its normalized name.

When there is none, it gives the names that have at least half of the trigrams of the queried name, the most alike first. `customerAccount` finds `customer_account`, `order` finds `salesorderheader`, and `statuses` finds `status`.

## History

Data Atlas keeps each earlier state of what it knows about an entity, as Wikidata keeps the revisions of an entity. No tool reads the history yet.

The tables are of two kinds.

- A knowledge table records what is known about an entity. These are the tables of the entities, the aliases and the links of files to entities. Each one has history.
- An ingestion table records how the text was read and worked. These are the tables of the files, the contents, the ranges, the mentions and the quotes. They record work, so they have no history. A revised resolution does not keep the earlier resolution.

A revision is one tool call that changed a knowledge table, as one commit in Git. It has a number and a time. A call that changes no knowledge table makes no revision. So an ingest and a mark make none. A resolution makes a revision only when it adds an alias. A call that fails makes no revision.

A knowledge table holds the current state. Each row has the revision that wrote it. Each knowledge table has a history table. When a call changes or deletes a row, the earlier row goes to the history table, with the revision that wrote it and the revision that ended it. A row that one call changes two times goes there one time. An unlink keeps the link that the file had, and a merge keeps the earlier link of each file that it moves. The trigrams and the trigram counts have no history, because they are an index of the names.

Triggers in the database do this work. The code does one thing: each commit closes its revision. The database refuses a commit that leaves a revision open, when the connection checks foreign keys.

## What follows from a fact

A tool writes one fact. Triggers in the database write what follows from it. So no tool can write a fact and forget what follows.

| Fact | What follows |
| --- | --- |
| an entity or an alias has a new name | the search index gets the trigrams of the normalized name |
| an entity has a new label | the earlier label becomes an alias, and the new label is no alias |
| an entity was merged into another one | that one gets its names, its linked files, its mentions and its redirects |
| a mention has an entity | each exact text of the mention becomes an alias of the entity |
| a range is at the `resolve` stage and has no unresolved mention | the range is done |

The trigger of the search index calls `split_trigrams`, a function of the server. `Settings.get_engine` in [settings.py](settings.py) gives it to each connection of the engine. A connection of another program does not have it, so that connection cannot write a name.

## Refused arguments

Pydantic checks the arguments of a tool call against the schema of the tool. When it refuses them, the agent gets one line for each error, in the order of Pydantic. The server has no text of its own for a tool, a model or a field.

A line says where the error is, such as `resolutions[1].entity`. It shows a sent text or number, and cuts a long text. It gives the sentence of Pydantic. It ends with the first line of the description that the schema has there, so a better description gives a better line.

- A text that does not match a pattern gets the description. It gets the regular expression only when the schema has no description there.
- The sentence that a validator raised is the whole explanation.
- Some arguments are a tagged union: one key holds a tag, and the tag says which keys the object has. The change of `atlas_edit_entity` is one, and its key `kind` holds the kind of the change, such as `relabel`. Pydantic reports the errors of the sent tag only. The place in a line does not show the tag: it is `change.label`, and not `change.relabel.label`. The description is the one that the schema of that tag has there.
- A tag that is missing or is not in the schema gets one line. The line names the key of the tag and each tag that the schema accepts.

An error that the code raised passes as it is.

## Export

This command writes the database as Turtle in UTF-8. Run it in the plugin's `server` folder. It reads the same settings as the server.

```bash
uv run --frozen --no-dev python -m agent_skills_mcp.atlas.export > atlas.ttl
```

| Data Atlas | RDF |
| --- | --- |
| entity | the `rdf_base` setting, `urn:data-atlas:` by default, then `Q` and its number |
| label | `rdfs:label` |
| description | `schema:description` |
| alias | `skos:altLabel` |
| merged id | `owl:sameAs` |
| file | `schema:DigitalDocument` at the file URI of its path, with `schema:sha256` |
| link of a file to an entity | `schema:about` |
| quote of a mention | `oa:Annotation` with a position selector and a quote selector |

A merged id has only `owl:sameAs`.

## Settings

The server reads the settings one time, when it starts. Restart the server after you change one. The `update_settings` tool changes them in `settings.yaml`.

| Setting | Sets | Default |
| --- | --- | --- |
| `atlas_database` | the database file. A relative path starts at the data directory. | `data-atlas.sqlite3` |
| `atlas_range_max` | the most code points in a range | 20000 |

The server makes the database file when there is none. The folder of the file must exist. A database of an older version is brought to this version at the start. The server does not start with a database that it cannot bring to this version.

## The code

Read [server.py](server.py) first. It adds the tools and the middleware. `get_settings` in [settings.py](settings.py) reads the settings one time for the process. `get_engine` in [sessions.py](sessions.py) makes the engine one time for the process. Neither one belongs to the MCP server, so a second server in the process uses the same ones. The server runs the migrations one time, at its start: its lifespan calls `migrate_database`.

| Part | Holds |
| --- | --- |
| [tools/](tools) | the tools. Each one receives what its dependencies verified, writes or reads one thing, and commits what it wrote. |
| [models/](models) | what a tool takes and gives |
| [source_reader/](source_reader) | the `SourceReader` protocol, and the reader of the files that git does not ignore |
| [inventory/](inventory) | the ingest: it stores the files that a source reader read, stores each new content and cuts its text into ranges |
| [recognition/](recognition) | entity recognition: the Text Directive, the marks that it matches in a range, and the store of the marks |
| [resolution/](resolution) | entity resolution: the unresolved mentions with their candidates, and the store of the resolutions |
| [entities/](entities) | the mentions of an entity, the changes of an edit, and the redirect of a merged id |
| [search/](search) | the search by name |
| [tables/](tables) | the tables. A content has the whole text of a file. A range is a part of that text, and the database cuts the part when code reads it. |
| [tables/history.py](tables/history.py) | the revision, and the history table of each table that keeps its earlier rows |
| [names.py](names.py) | the normalized form of a name, its trigrams, and the normalized pair of a label and a description |
| [settings.py](settings.py) | the settings. `Settings.get_engine` is the one place that makes an engine. Each connection of the engine gets the pragmas and the function that the triggers call. Each commit on the engine closes its revision. `migrate_database` brings the tables to this version. |
| [sessions.py](sessions.py) | the one engine and the sessions of the process. |
| [deps/](deps) | what a tool or a command receives. A dependency checks an argument against the database and returns a type that records the check. |
| [argument_errors/](argument_errors) | the plain lines for arguments that Pydantic refuses, and the middleware that sends them |
| [export.py](export.py) | the RDF graph and its command |
| [migrations/](migrations) | the migrations that make the tables and their triggers. Alembic does not see a trigger, so a migration writes each one by hand. |

## Migrations

A migration is one file in [migrations/versions/](migrations/versions). Alembic calls it a revision. It is not a revision of the history. Alembic writes each migration from the tables. `alembic.ini` in the `server` folder says how. Alembic does not see triggers, so the triggers in a migration are SQL text that a person writes.

Each trigger names the columns of its table. So a migration that changes a table with history drops the three triggers of that table before the change, and creates them again with the new columns after it. `alembic check` does not find a trigger that lacks a column. The test in `tests/atlas/history/test_triggers.py` does. It compares the triggers of a new database with the tables, and `pytest -vv` shows the SQL that the tables need.

## Tests

Run `make test` at the root of the repository.
