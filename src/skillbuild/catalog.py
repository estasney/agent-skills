from pathlib import Path

from skillbuild.models import Harness, Plugin, load_yaml


def load_plugin(catalog: Path, name: str) -> Plugin:
    path = catalog / "plugins" / f"{name}.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"plugin {name!r} has no {path}")
    plugin = load_yaml(Plugin, path)
    if plugin.name != name:
        raise ValueError(f"{path} names plugin {plugin.name!r}, not {name!r}")
    return plugin


def load_harnesses(catalog: Path) -> list[Harness]:
    return [load_yaml(Harness, path) for path in sorted((catalog / "harnesses").glob("*.yaml"))]
