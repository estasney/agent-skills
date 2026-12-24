import argparse
import sys
from pathlib import Path

from agent_skills_mcp.atlas.export.graph import build_graph
from agent_skills_mcp.atlas.settings import build_settings
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings


def parse_database(text: str) -> str:
    if not Path(text).is_file():
        raise argparse.ArgumentTypeError(f"There is no file at {text}.")
    return text


def export_atlas() -> None:
    parser = argparse.ArgumentParser(description="Write a Data Atlas database as Turtle.")
    parser.add_argument("database", type=parse_database, help="The get_settings tool shows this path.")
    settings = build_settings(ServerSettings(), UserSettings(atlas_database=parser.parse_args().database))
    with settings.get_engine().begin() as connection:
        sys.stdout.buffer.write(build_graph(connection).serialize(format="turtle", encoding="utf-8"))


if __name__ == "__main__":
    export_atlas()
