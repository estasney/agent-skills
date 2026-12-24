import argparse
import sys
from pathlib import Path

from agent_skills_mcp.atlas.database.engine import create_database_engine
from agent_skills_mcp.atlas.export.graph import build_graph


def parse_database(text: str) -> Path:
    path = Path(text)
    if not path.is_file():
        raise argparse.ArgumentTypeError(f"There is no file at {path}.")
    return path


def export_atlas() -> None:
    parser = argparse.ArgumentParser(description="Write a Data Atlas database as Turtle.")
    parser.add_argument("database", type=parse_database, help="The get_settings tool shows this path.")
    with create_database_engine(parser.parse_args().database).begin() as connection:
        sys.stdout.buffer.write(build_graph(connection).serialize(format="turtle", encoding="utf-8"))


if __name__ == "__main__":
    export_atlas()
