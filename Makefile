.PHONY: build check lint test

# Render plugins/, the marketplace files and catalog/schemas/ from catalog/.
build:
	uv run skillbuild

test:
	uv run pytest

lint:
	uv run ruff check
	uv run basedpyright

# What CI runs: fail if a fresh build would change a committed file, then lint and test.
check:
	uv run skillbuild --check
	$(MAKE) lint
	$(MAKE) test
