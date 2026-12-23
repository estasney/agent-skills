import tempfile
from collections.abc import Collection
from pathlib import Path

from skillbuild.build import build
from skillbuild.bundles import list_generated_sources
from skillbuild.models import Harness, schemas


def generated_files(base: Path, harnesses: list[Harness], copied: Collection[Path]) -> dict[Path, bytes]:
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
        for name in schemas()
        if (base / "catalog/schemas" / name).is_file()
    }
    copies = {path: (base / path).read_bytes() for path in copied if (base / path).is_file()}
    return plugin_files | marketplace_files | schema_files | copies


def check(root: Path) -> list[str]:
    """Build into a temporary directory and list the paths that differ from the committed output."""
    copied = list_generated_sources(root)
    with tempfile.TemporaryDirectory() as tmp:
        harnesses = build(root, Path(tmp))
        expected = generated_files(Path(tmp), harnesses, copied)
    actual = generated_files(root, harnesses, copied)
    return sorted(str(path) for path in expected.keys() | actual.keys() if expected.get(path) != actual.get(path))
