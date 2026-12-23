import sys

from data_atlas.commands import opened, read_atlas
from data_atlas.database import ForeignDatabase
from data_atlas.refusals import explain_settings
from data_atlas.settings import BadSettings, DatabaseSettings, get_variable_name, load_settings
from data_atlas.wording import describe


def main() -> None:
    match sys.argv[1:]:
        case []:
            try:
                atlas = opened(load_settings(DatabaseSettings))
            except BadSettings as error:
                sys.exit("\n".join(each.line() for each in explain_settings(error)))
            except ForeignDatabase as error:
                sys.exit(describe(error))
            with read_atlas(atlas):
                sys.stdout.write(atlas.exporter.exported().serialize(format="turtle"))
        case _:
            sys.exit(f"usage: data-atlas-export, with {get_variable_name('database')} set")


if __name__ == "__main__":
    main()
