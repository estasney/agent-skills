import sys

from agent_skills_mcp.atlas.db import BrokenKey, DatabaseFailure
from agent_skills_mcp.atlas.export.graph import build_graph
from agent_skills_mcp.atlas.opening import NoDatabase, UnknownRevision
from agent_skills_mcp.atlas.ownership import ForeignDatabase
from agent_skills_mcp.atlas.refusals import explain_settings
from agent_skills_mcp.atlas.settings import BadRuntimeSettings, DatabaseSettings, get_variable_name, load_settings
from agent_skills_mcp.atlas.wording import describe_failure


def check_arguments(arguments: list[str]) -> None:
    if arguments:
        sys.exit(
            f"The export takes no arguments. Set {get_variable_name('database')} to the path of the database file."
        )


def require_settings() -> DatabaseSettings:
    try:
        return load_settings(DatabaseSettings)
    except BadRuntimeSettings as error:
        sys.exit("\n".join(each.format_line() for each in explain_settings(error, get_variable_name)))


def build_turtle(settings: DatabaseSettings) -> bytes:
    with settings.get_engine().execution_options(begin="BEGIN").begin() as connection:
        return build_graph(connection).serialize(format="turtle", encoding="utf-8")


def export_atlas() -> None:
    check_arguments(sys.argv[1:])
    settings = require_settings()
    try:
        turtle = build_turtle(settings)
    except (NoDatabase, ForeignDatabase, UnknownRevision, BrokenKey, DatabaseFailure, OSError) as error:
        sys.exit(describe_failure(error, settings.database))
    sys.stdout.buffer.write(turtle)


if __name__ == "__main__":
    export_atlas()
