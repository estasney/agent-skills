# Data Atlas

Data Atlas is Wikidata for an agent. It ingests the files of a folder and cuts each text into ranges. An agent marks the names in a range and says which entity each name means. People and agents then search, read, edit and merge the entities. The export writes the database as RDF.

## How it works

1. An ingest stores the text of each file below a root folder and cuts it into ranges.
2. An agent marks the names in each range. This is entity recognition.
3. The agent says which entity each name means. This is entity resolution.
4. Search and lookup answer from what was recorded.

[tools/](tools) has one function for each tool. Its docstring is the text that an agent reads.

## The inventory

An ingest reads the files below a root folder that git does not ignore. A folder outside a repository has only its own `.gitignore` files. A repository inside the root folder is not read. Ingest it as a root folder of its own.

A content is the whole text of a file, stored one time. A file whose bytes are not UTF-8, or have a NUL byte, is in the inventory with no content.

The next ingest of a root folder updates the inventory from the disk.

- A changed file gets a new content with new ranges. The earlier content keeps its ranges and their mentions.
- A file back at an earlier content gets the ranges of that content again.
- A file that is gone or ignored keeps its records. Its ranges leave the work.
- A file that the server cannot read is skipped.

A file is not an entity. An edit links a file to an entity. A file has at most one entity.

## Ranges

A range is a part of the text of one content. It stores only where it starts, and it ends where the next range starts. So the ranges of a content are the whole text, with no overlap.

A range ends at its last line end within the size limit. A line longer than the limit is cut at the limit.

| Stage | The range waits for |
| --- | --- |
| `mark` | marks |
| `resolve` | resolutions |
| `done` | nothing |

The server does not hand ranges to agents. The agent that starts the workers gives each worker its ranges. A range that a worker leaves unfinished keeps its stage, its marks and its resolutions.

A mark is a Text Directive that matches exactly one place in the range. Marks with `complete` true move the range to the `resolve` stage. A range with no name gets null for the directives.

All marks of one name in a range are one mention. Its quotes are the exact texts of its marks, each one time.

A resolution is a mention and the entity that it means. A mention takes a resolution when the marks of its range are complete, also when the range is done. So the same tool corrects a resolution. A range at the `resolve` stage with no unresolved mention is done.

## Entities

An entity has a label, a description and aliases. Each exact text of a mention becomes an alias of its entity.

No two entities have the same label and the same description. Case and extra white space do not count. A merged id does not count: the kept entity can take the label and the description of an id that was merged into it.

A merge keeps the entity with the lowest id. It gets the names, the mentions and the linked files of the others. Each other id redirects to it.

An edit makes one change: `relabel`, `describe`, `add_aliases`, `link_files` or `unlink_files`. An old label becomes an alias.

## Search

A search looks for a label or an alias that equals the name. Case and extra white space do not count.

When there is none, it gives the names that have at least half of the trigrams of the queried name, the most alike first. `customerAccount` finds `customer_account`, `order` finds `salesorderheader`, and `statuses` finds `status`.

## History

Data Atlas keeps each earlier state of an entity. No tool reads the history yet.

- A knowledge table records what is known about an entity: the entities, the aliases, and the links of files to entities. Each one has a history table.
- An ingestion table records work: the files, the contents, the ranges, the mentions and the quotes. It has no history.
- The trigram tables are an index of the names. They have no history.

A revision is one tool call that changed a knowledge table. It has a number and a time. A call that fails makes none.

Each row of a knowledge table has the revision that wrote it. When a call changes or deletes a row, the earlier row goes to the history table, with the revision that wrote it and the revision that ended it.

Triggers do this work. The code does one thing: each commit closes its revision. The database refuses a commit that leaves a revision open, when the connection checks foreign keys.

## What follows from a fact

A tool writes one fact. Triggers write what follows from it.

| Fact | What follows |
| --- | --- |
| an entity or an alias has a new name | the search index gets the trigrams of the normalized name |
| an entity has a new label | the earlier label becomes an alias, and the new label is no alias |
| an entity was merged into another one | that one gets its names, its linked files, its mentions and its redirects |
| a mention has an entity | each exact text of the mention becomes an alias of the entity |
| a range is at the `resolve` stage and has no unresolved mention | the range is done |

The triggers and the search call `split_trigrams`, a function of the server. `get_engine` in [settings.py](settings.py) gives it to each connection. A connection of another program does not have it, so it cannot write a name.

## Refused arguments

Pydantic checks the arguments of a tool call. When it refuses them, the agent gets one line for each error. A line has the place of the error, such as `resolutions[1].entity`, the sent value, the sentence of Pydantic, and the first line of the description that the schema has there. So a better description gives a better line.

- A text that does not match a pattern gets the regular expression only when the schema has no description there.
- The sentence that a validator raised is the whole explanation.
- For a tagged union, the place does not show the tag: it is `change.label`, and not `change.relabel.label`.
- A tag that is missing or is not in the schema gets one line, with the key of the tag and each accepted tag.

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

The server reads the settings when it starts. `update_settings` changes them in `settings.yaml`.

| Setting | Sets | Default |
| --- | --- | --- |
| `atlas_database` | the database file. A relative path starts at the data directory. | `data-atlas.sqlite3` |
| `atlas_range_max` | the most code points in a range | 20000 |

The server makes the database file when there is none. The folder of the file must exist. At its start, the server brings a database of an older version to this version, or it does not start.

## The code

Read [server.py](server.py) first. It adds the tools and the middleware. Its lifespan runs the migrations one time.

| Part | Holds |
| --- | --- |
| [tools/](tools) | the tools. Each one receives what its dependencies verified, does one thing, and commits what it wrote. |
| [deps/](deps) | the dependencies. Each one checks an argument against the database and returns a type that records the check. |
| [models/](models) | what a tool takes and gives |
| [source_reader/](source_reader) | the `SourceReader` protocol and the reader of the files that git does not ignore |
| [inventory/](inventory) | the ingest |
| [recognition/](recognition) | the Text Directive and the marks |
| [resolution/](resolution) | the unresolved mentions, their candidates and the resolutions |
| [entities/](entities) | the mentions of an entity, the changes of an edit, and the redirect of a merged id |
| [search/](search) | the search by name |
| [tables/](tables) | the tables |
| [tables/history.py](tables/history.py) | the revision and the history tables |
| [names.py](names.py) | the normalized name and its trigrams |
| [settings.py](settings.py) | the settings, the engine and `migrate_database` |
| [argument_errors/](argument_errors) | the plain lines for refused arguments |
| [export.py](export.py) | the RDF graph and its command |
| [migrations/](migrations) | the migrations |

## Migrations

A migration is one file in [migrations/versions/](migrations/versions). Alembic calls it a revision. It is not a revision of the history. Alembic writes each migration from the tables. `alembic.ini` in the `server` folder says how. Alembic does not see triggers, so the triggers in a migration are SQL text that a person writes.

Each trigger names the columns of its table. So a migration that changes a table with history drops the three triggers of that table before the change, and creates them again with the new columns after it. `alembic check` does not find a trigger that lacks a column. The test in `tests/atlas/history/test_triggers.py` does. It compares the triggers of a new database with the tables, and `pytest -vv` shows the SQL that the tables need.

## Tests

Run `make test` at the root of the repository.
