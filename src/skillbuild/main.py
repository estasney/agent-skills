import argparse
import sys
from pathlib import Path

from skillbuild.build import build_catalog
from skillbuild.check import list_stale_files


def run_build() -> None:
    parser = argparse.ArgumentParser(description="Render each harness's plugin from the shared skill catalog.")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository root (default: current directory)")
    parser.add_argument("--check", action="store_true", help="fail if the committed output is out of date")
    args = parser.parse_args()
    root: Path = args.root
    check_only: bool = args.check
    match check_only:
        case True:
            stale = list_stale_files(root)
            if stale:
                print("Out of date. Run `make build` and commit the result:", *stale, sep="\n  ", file=sys.stderr)
                sys.exit(1)
            print("Generated output is up to date.")
        case False:
            for harness in build_catalog(root, root):
                print(f"{harness.name}: {', '.join(harness.plugins)} -> {harness.plugins_dir}")
