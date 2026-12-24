# Data Atlas

Data Atlas extracts RDF data from your documents. Give an agent a folder and it records the things that the files name. Then ask what a name means and where it is used.

## How it works

1. A survey adds the files at a location to the inventory.
2. An agent leases a range of text and marks each name in it.
3. The agent matches each name to an entity. It creates an entity when none fits.
4. Search and lookup answer from what was recorded.

The data-atlas plugin has an MCP server with tools for these steps. [tools/](tools) has one function for each tool with its description.

## What it keeps

Every change goes into a change log. The log only grows.

- A changed file is read again after the next survey. The mentions from the old version stay.
- A deleted or ignored file keeps its records. The next survey takes its open ranges out of the work.
- A path that changes between a file and a folder keeps its entity. The entity gets the new kind. A path that turns into a folder loses its reason. The old reason stays in the log.
- A wrong match can be changed. The old match stays in the log.

## Ranges and leases

A survey cuts each text file into ranges. A range is a part of one text file. It ends at the last line end within the size limit. A line longer than the limit is cut at the limit.

An agent leases a range before it writes to it. Each successful call on the range renews the lease.

The entities and mentions stay when a lease ends. The next agent starts the open stage again.

## Entities

An entity has a label and a description. It can also have aliases.

The server refuses an entity whose label and description both equal those of another. Case and extra white space do not count.

A merge joins entities that are the same thing. The entity with the lowest id is kept and every other id leads to it. The labels and aliases of the others become aliases of the kept entity. The kept entity keeps its own description. The descriptions of the others go into its history.

An edit can replace a label or a description. The old label becomes an alias. The old description stays in the log.

A file or folder in the inventory cannot be merged. Its label is its path. An edit can only give it more aliases.

## Search

A search first looks for a label or an alias that equals the name. When there is none, it gives similar names in this order.

1. Names with the same words. `customerAccount` finds `customer_account`.
2. Names that share a word stem. `invoices` finds `invoice`.
3. Names that contain one of the words. `order` finds `salesorderheader`. A word needs three characters or more.
4. Names with similar spelling. `statuses` finds `status`.

The last step compares names as PostgreSQL's `pg_trgm` does.

An entity that an agent created is left out of search while it has no mentions.

## The database

The server makes the database when it starts, if there is no file at the path. It makes the default data folder too. Any other folder must exist. The log names each new database.

Nothing else makes a database. A tool and the export refuse a path without one. After you change `atlas_database` to a new path, restart the server.

## Export

The export writes the database as Turtle. Set `DATA_ATLAS_DATABASE` to the path of the database file. The `get_settings` tool shows the path. Then run this command in the plugin's `server` folder.

```bash
uv run --frozen --no-dev python -m agent_skills_mcp.atlas.export.command
```

The output is UTF-8. A failure ends with exit code 1 and says what is wrong on stderr.

| Data Atlas | RDF |
| --- | --- |
| label | `rdfs:label` |
| description | `schema:description` |
| alias | `skos:altLabel` |
| merged id | `owl:sameAs` |
| mention | `oa:Annotation` |

Each fact about a file has the agent that recorded it and the file as its source. It also has the time of its last change where the log records one.

## Databases of other versions

A database at a revision that this version does not know is refused and stays unchanged. The refusal names its path.

## Settings

The tools read four settings from `settings.yaml` on every call. The `update_settings` tool changes them. The new value counts on the next call. A new `atlas_database` needs a database at its path. A new `atlas_range_max` counts for the contents that a survey reads after it.

| Setting | Sets |
| --- | --- |
| `atlas_database` | the database file |
| `atlas_range_max` | the most code points in a range |
| `atlas_lease_seconds` | the lease time |
| `atlas_trigram_threshold` | the lowest similarity of a similar name |

The other settings are environment variables.

| Variable | Sets | Default |
| --- | --- | --- |
| `DATA_ATLAS_CANDIDATE_LIMIT` | the most candidates for a name | in `SearchSettings` |
| `DATA_ATLAS_BUSY_TIMEOUT_SECONDS` | how long SQLite waits for a lock | in `DatabaseSettings` |
| `DATA_ATLAS_START_TIMEOUT_SECONDS` | how long the start waits for a lock before it goes on without a new database | in `DatabaseSettings` |
| `DATA_ATLAS_WRITE_AHEAD_RETRY_SECONDS` | the wait between tries to turn on write-ahead logging | in `DatabaseSettings` |

## The code

Read `server.py` first. It adds the tools to the server.

| Part | Holds |
| --- | --- |
| [tools/](tools) | the tools that an agent calls |
| [inventory/](inventory) | the survey of files and their reasons |
| [extraction/](extraction) | the ranges and the names marked in them |
| [entities/](entities) | the entities with their names and search |
| [queries/](queries) | the selects that these parts share |
| [models/](models) | what a tool takes and gives |
| [orm/](orm) | the tables |
| [database/](database) | the engine and the migrations |
| [errors/](errors) | what can go wrong and what is accepted |
| [export/](export) | the RDF graph and its command |

## Tests

Run `make test` at the root of the repository.
