import sys

from data_atlas.commands import open_atlas, read_atlas
from data_atlas.database import ForeignDatabase
from data_atlas.problems import end_sentence
from data_atlas.refusals import explain_settings
from data_atlas.settings import BadSettings, DatabaseSettings, get_variable_name, load_settings
from data_atlas.wording import describe_error


def export_atlas() -> None:
    match sys.argv[1:]:
        case []:
            try:
                atlas = open_atlas(load_settings(DatabaseSettings))
            except BadSettings as error:
                sys.exit("\n".join(each.format_line() for each in explain_settings(error)))
            except ForeignDatabase as error:
                sys.exit(end_sentence(describe_error(error)))
            with read_atlas(atlas):
                sys.stdout.write(atlas.exporter.build_graph().serialize(format="turtle"))
        case _:
            sys.exit(
                f"data-atlas-export takes no arguments. Set {get_variable_name('database')} to the path of the database file."
            )


if __name__ == "__main__":
    export_atlas()
