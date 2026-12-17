# data-atlas

`data-atlas-mcp` serves six tools. `inventory_list` lists the files at a location, and `inventory_tag` tags each one.
These two write to the store, `<workspace>/store.sqlite3` (see `team/store-contract.md`). `data-atlas-export WORKSPACE` writes the store's current state as Turtle.
`annotate_files` returns the text files of a listing that are not done, each with its size and status. `annotate_done` marks a file's version done. `annotate_read` returns one's text and its version, the content hash in the store. `annotate_mark` stores text fragments of that version as pending mentions in the `staged` table of the same database, outside the store (see `team/annotate-contract.md`).
The shared agent-skills server mounts it as tool group `atlas`. Tests are in `atlas_tests/`.
