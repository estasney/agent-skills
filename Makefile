.PHONY: build check test

# Render plugins/, the marketplace files and catalog/schemas/ from catalog/.
build:
	uv run skillbuild

test:
	uv run pytest

# What CI runs: fail if a fresh build would change a committed file, then test.
check:
	uv run skillbuild --check
	$(MAKE) test
