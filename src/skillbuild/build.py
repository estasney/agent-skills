import shutil
from pathlib import Path

from jinja2 import Environment

from skillbuild.bundles import collect_name_files, map_shared_files
from skillbuild.catalog import load_harnesses, load_plugin
from skillbuild.models import Harness, Marketplace, load_yaml
from skillbuild.output import write_json, write_schemas
from skillbuild.plugin import build_plugin
from skillbuild.render import create_environment


def build_harness(env: Environment, catalog: Path, out: Path, marketplace: Marketplace, harness: Harness) -> None:
    shutil.rmtree(out / harness.plugins_dir, ignore_errors=True)
    plugins = [load_plugin(catalog, name) for name in harness.plugins]
    for plugin in plugins:
        build_plugin(env, catalog, out, marketplace, harness, plugin)
    write_json(
        out / harness.marketplace,
        {
            "name": marketplace.name,
            "owner": {"name": marketplace.author.name},
            "plugins": [
                {
                    "name": plugin.name,
                    "source": f"./{(harness.plugins_dir / plugin.name).as_posix()}",
                    "description": plugin.description,
                    "version": plugin.version,
                }
                for plugin in plugins
            ],
        },
    )


def build_catalog(root: Path, out: Path) -> list[Harness]:
    catalog = root / "catalog"
    env = create_environment(catalog)
    write_schemas(out / "catalog")
    for target, source in map_shared_files(root).items():
        (out / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, out / target)
    for target, names in collect_name_files(catalog).items():
        write_json(out / target, names)
    marketplace = load_yaml(Marketplace, catalog / "marketplace.yaml")
    harnesses = load_harnesses(catalog)
    for harness in harnesses:
        build_harness(env, catalog, out, marketplace, harness)
    return harnesses
