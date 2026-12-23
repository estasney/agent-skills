import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from skillbuild.models import build_schemas


def write_json(path: Path, data: Mapping[str, object] | Sequence[object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def write_schemas(catalog: Path) -> None:
    for name, schema in build_schemas().items():
        write_json(catalog / "schemas" / name, schema)
