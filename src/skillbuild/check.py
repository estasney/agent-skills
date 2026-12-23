import tempfile
from collections.abc import Collection
from pathlib import Path

from skillbuild.build import build_catalog
from skillbuild.bundles import list_generated_sources
from skillbuild.models import Harness, build_schemas


def read_generated_files(base: Path, harnesses: list[Harness], copied: Collection[Path]) -> dict[Path, bytes]:
    plugin_files = {
        path.relative_to(base): path.read_bytes()
        for harness in harnesses
        if (base / harness.plugins_dir).is_dir()
        for path in (base / harness.plugins_dir).rglob("*")
        if path.is_file() and not {".venv", "__pycache__"} & set(path.relative_to(base).parts)
    }
    marketplace_files = {
        harness.marketplace: (base / harness.marketplace).read_bytes()
        for harness in harnesses
        if (base / harness.marketplace).is_file()
    }
    schema_files = {
        Path("catalog/schemas") / name: (base / "catalog/schemas" / name).read_bytes()
        for name in build_schemas()
        if (base / "catalog/schemas" / name).is_file()
    }
    copies = {path: (base / path).read_bytes() for path in copied if (base / path).is_file()}
    return plugin_files | marketplace_files | schema_files | copies


def list_stale_files(root: Path) -> list[str]:
    """Build into a temporary directory and list the paths that differ from the committed output."""
    copied = list_generated_sources(root)
    with tempfile.TemporaryDirectory() as tmp:
        harnesses = build_catalog(root, Path(tmp))
        expected = read_generated_files(Path(tmp), harnesses, copied)
    actual = read_generated_files(root, harnesses, copied)
    return sorted(str(path) for path in expected.keys() | actual.keys() if expected.get(path) != actual.get(path))
