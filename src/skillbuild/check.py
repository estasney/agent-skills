import tempfile
from pathlib import Path

from skillbuild.build import build_catalog
from skillbuild.models import Harness, build_schemas


def read_generated_files(base: Path, harnesses: list[Harness]) -> dict[Path, bytes]:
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
    return plugin_files | marketplace_files | schema_files


def list_stale_files(root: Path) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        harnesses = build_catalog(root, Path(tmp))
        expected = read_generated_files(Path(tmp), harnesses)
    actual = read_generated_files(root, harnesses)
    return sorted(str(path) for path in expected.keys() | actual.keys() if expected.get(path) != actual.get(path))
