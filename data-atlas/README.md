# data-atlas

`data-atlas-mcp` serves the tools of `team/read-link-contract.md`. All of them use one database, the path in `DATA_ATLAS_DATABASE` (default: `data-atlas.sqlite3` in the user data directory). No tool takes it as an argument.

- `inventory_list` lists the files at a location and returns the source's entity id. `inventory_tag` tags each one. The listing stores each text whole, once per version.
- Mark: `lease_range` leases a range of a text. `mark_range` stores one mention for each text fragment.
- Link: `lease_names` leases name items (mentions with equal token forms under one scope) with their candidates. `link` links them to an entity or creates one. `ask_user` puts one to the user.
- Classify: `list_classes`, `lease_entities`, `classify` and `propose_class`.
- Each lease returns an id that the matching write tool takes; the server refuses an id whose lease ended or was replaced. An item whose lease expires `DATA_ATLAS_MAX_ATTEMPTS` times is failed.
- `remaining` counts open, leased and failed work in each step. `list_questions` and `answer` serve the user's questions.

`data-atlas-supervise` starts a worker for each step that has open work, waits for leases to end, and stops when no work is open or leased. It reports the failed counts. `data-atlas-export [DATABASE]` writes the database's current state as Turtle.

Settings are listed in the contract. The shared agent-skills server mounts the tools as tool group `atlas`. Tests are in `atlas_tests/`.
