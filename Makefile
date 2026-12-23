.PHONY: build check lint test validate

build:
	uv run skillbuild

test:
	uv run pytest

lint:
	uv run ruff check
	uv run basedpyright
	uv run ast-grep test --skip-snapshot-tests
	uv run ast-grep scan

validate:
	uv run check-jsonschema --schemafile catalog/schemas/marketplace.schema.json catalog/marketplace.yaml
	uv run check-jsonschema --schemafile catalog/schemas/plugin.schema.json catalog/plugins/*.yaml
	uv run check-jsonschema --schemafile catalog/schemas/harness.schema.json catalog/harnesses/*.yaml
	uv run check-jsonschema --schemafile catalog/schemas/mcp.schema.json catalog/mcp.yaml

check:
	uv run skillbuild --check
	$(MAKE) lint
	$(MAKE) validate
	$(MAKE) test

