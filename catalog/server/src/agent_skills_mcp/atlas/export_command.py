import sys
from datetime import UTC, datetime
from functools import partial

from agent_skills_mcp.atlas.database import ForeignDatabase
from agent_skills_mcp.atlas.opening import open_atlas, read_atlas
from agent_skills_mcp.atlas.refusals import explain_settings
from agent_skills_mcp.atlas.settings import BadRuntimeSettings, DatabaseSettings, get_variable_name, load_settings
from agent_skills_mcp.atlas.wording import describe_error
from agent_skills_mcp.problems import end_sentence


def export_atlas() -> None:
    match sys.argv[1:]:
        case []:
            try:
                atlas = open_atlas(load_settings(DatabaseSettings), partial(datetime.now, UTC))
            except BadRuntimeSettings as error:
                sys.exit("\n".join(each.format_line() for each in explain_settings(error, get_variable_name)))
            except ForeignDatabase as error:
                sys.exit(end_sentence(describe_error(error)))
            with read_atlas(atlas):
                sys.stdout.write(atlas.exporter.build_graph().serialize(format="turtle"))
        case _:
            sys.exit(
                f"The export takes no arguments. Set {get_variable_name('database')} to the path of the database file."
            )


if __name__ == "__main__":
    export_atlas()
