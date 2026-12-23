import sys
from datetime import UTC, datetime
from functools import partial

from agent_skills_mcp.atlas.db import get_atlas_engine
from agent_skills_mcp.atlas.export import build_graph
from agent_skills_mcp.atlas.ownership import ForeignDatabase
from agent_skills_mcp.atlas.preparing import UnknownRevision, prepare_database
from agent_skills_mcp.atlas.refusals import explain_settings
from agent_skills_mcp.atlas.settings import BadRuntimeSettings, DatabaseSettings, get_variable_name, load_settings
from agent_skills_mcp.atlas.wording import describe_error
from agent_skills_mcp.problems import end_sentence


def export_atlas() -> None:
    match sys.argv[1:]:
        case []:
            try:
                settings = load_settings(DatabaseSettings)
                engine = get_atlas_engine(settings).execution_options(begin="BEGIN")
                prepare_database(engine, settings, partial(datetime.now, UTC))
            except BadRuntimeSettings as error:
                sys.exit("\n".join(each.format_line() for each in explain_settings(error, get_variable_name)))
            except (ForeignDatabase, UnknownRevision) as error:
                sys.exit(end_sentence(describe_error(error)))
            with engine.begin() as connection:
                sys.stdout.write(build_graph(connection).serialize(format="turtle"))
        case _:
            sys.exit(
                f"The export takes no arguments. Set {get_variable_name('database')} to the path of the database file."
            )


if __name__ == "__main__":
    export_atlas()
