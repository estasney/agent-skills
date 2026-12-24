import sys

from agent_skills_mcp.atlas.errors.base import AtlasError
from agent_skills_mcp.atlas.export.graph import build_graph
from agent_skills_mcp.atlas.settings import DatabaseSettings, get_variable_name, load_settings
from agent_skills_mcp.problems import end_sentence


def check_arguments(arguments: list[str]) -> None:
    if arguments:
        sys.exit(
            f"The export takes no arguments. Set {get_variable_name('database')} to the path of the database file."
        )


def build_turtle(settings: DatabaseSettings) -> bytes:
    with settings.get_engine().execution_options(begin="BEGIN").begin() as connection:
        return build_graph(connection).serialize(format="turtle", encoding="utf-8")


def export_atlas() -> None:
    check_arguments(sys.argv[1:])
    try:
        turtle = build_turtle(load_settings(DatabaseSettings))
    except (AtlasError, OSError) as error:
        sys.exit(end_sentence(str(error)))
    sys.stdout.buffer.write(turtle)


if __name__ == "__main__":
    export_atlas()
