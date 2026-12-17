# data-atlas

`data-atlas-mcp` serves four tools. `inventory_list` lists the files at a location, and `inventory_tag` tags each one.
These two write to the store, `<workspace>/store.sqlite3` (see `team/store-contract.md`). `data-atlas-export WORKSPACE` writes the store's current state as Turtle.
`annotate_read` returns a listed file's text and version. `annotate_mark` stores text fragments of that version as pending mentions in the `staged` table of the same database, outside the store (see `team/annotate-contract.md`).
The shared agent-skills server mounts it as tool group `atlas`. Tests are in `atlas_tests/`.
