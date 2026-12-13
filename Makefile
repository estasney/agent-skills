.PHONY: build check lint test validate

# Render plugins/, the marketplace files and catalog/schemas/ from catalog/.
build:
	uv run skillbuild
	uv run data-atlas-export

test:
	uv run pytest

lint:
	uv run ruff check
	uv run basedpyright

# Validate the catalog YAML against the generated JSON schemas.
validate:
	uv run check-jsonschema --schemafile catalog/schemas/marketplace.schema.json catalog/marketplace.yaml
	uv run check-jsonschema --schemafile catalog/schemas/plugin.schema.json catalog/plugins/*.yaml
	uv run check-jsonschema --schemafile catalog/schemas/harness.schema.json catalog/harnesses/*.yaml
	uv run check-jsonschema --schemafile catalog/schemas/mcp.schema.json catalog/mcp.yaml
	uv run check-jsonschema --schemafile data-atlas/schema/data-atlas.schema.json data-atlas/examples/*.jsonld data-atlas/vocab/*.jsonld data-atlas/corpus/*/expected/*.jsonld data-atlas/corpus/*/replay/*.jsonld data-atlas/jobs/*/ideal/*.jsonld

# What CI runs: fail if a fresh build would change a committed file, then lint, validate and test.
check:
	uv run skillbuild --check
	uv run data-atlas-export --check
	$(MAKE) lint
	$(MAKE) validate
	$(MAKE) test

