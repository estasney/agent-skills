.PHONY: atlas-score build check lint test validate

# Render plugins/, the marketplace files and catalog/schemas/ from catalog/.
build:
	uv run skillbuild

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

# What CI runs: fail if a fresh build would change a committed file, then lint, validate and test.
check:
	uv run skillbuild --check
	$(MAKE) lint
	$(MAKE) validate
	$(MAKE) test

# Score an atlas store against the reference model of the fixture corpus: make atlas-score STORE=<store file>.
atlas-score:
	uv run python -m tests.atlas_score $(STORE)
