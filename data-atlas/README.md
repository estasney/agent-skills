# Data Atlas

Records what sources and people say about data. Each fact has a quote as evidence. Answers come from the stored facts.

- Type system: RDF with PROV-O, DCAT 3, SKOS, Web Annotation, Croissant and Dublin Core. `src/data_atlas/model.py` holds the Pydantic models. `make build` writes `schema/data-atlas.schema.json` and `schema/context.jsonld`.
- Store: one pyoxigraph store per workspace folder, with a snapshot of each source version.
- Tools: `sources` (read files and person words), `write` (store, change, refuse), `answer` (views in `src/data_atlas/views/`), `report` (views in `src/data_atlas/reports/`), `settings`, `questions`.
- Open lists: a view is a SPARQL file, and a policy comparison is an ASK file in `src/data_atlas/policy/`. A file of the same kind in `<workspace>/views/`, `<workspace>/reports/` or `<workspace>/policy/` adds one or overrides one.
- Server: `data-atlas-mcp`. The shared agent-skills server mounts it as tool group `atlas`. The `data-atlas` plugin adds the skill that guides an agent through the tools.
- Tests: `atlas_tests/` and the cases in `corpus/`. `ATLAS_OUTPUT=<dir>` scores a real agent output `<dir>/<case>.jsonld` against the expected graphs.
