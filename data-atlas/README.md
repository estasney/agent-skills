# data-atlas

`data-atlas-mcp` serves five tools. `inventory_list` lists the files at a location, and `inventory_tag` tags each one.
These two write to the store, the database file that `DATA_ATLAS_DATABASE` names (see `team/store-contract.md`). The shared server sets it from `atlas_database` in `settings.yaml`, else `data-atlas.sqlite3` in its data directory. `data-atlas-export` writes the store's current state as Turtle.
`annotate_files` returns the text files of a listing that are not done, each with its size and status. `annotate_read` hands out the next range of one, held for a lease. `annotate_mark` marks that range and stores its text fragments as pending mentions in the `staged` table of the same database, outside the store (see `team/annotate-contract.md`). Settings: `DATA_ATLAS_READ_LIMIT` (code points per range, default 20000) and `DATA_ATLAS_LEASE_SECONDS` (default 600).
The shared agent-skills server mounts it as tool group `atlas`. Tests are in `atlas_tests/`.
