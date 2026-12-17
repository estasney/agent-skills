# data-atlas

`data-atlas-mcp` serves two tools: `inventory_list` lists the files at a location, and `inventory_tag` tags each one.
Both write to the store, `<workspace>/store.sqlite3` (see `team/store-contract.md`). `data-atlas-export WORKSPACE` writes the store's current state as Turtle.
The shared agent-skills server mounts it as tool group `atlas`. Tests are in `atlas_tests/`.
