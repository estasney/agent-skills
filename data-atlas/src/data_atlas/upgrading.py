import uuid

from data_atlas.atlas import Atlas
from data_atlas.editing import Create, Terms
from data_atlas.ownership import Owner, default_base
from data_atlas.places import inventory_terms
from data_atlas.records import server_agent
from data_atlas.terms import Duplicate
from data_atlas.vocabulary import prefix_of, starting


def projection_version() -> str:
    return "terms-5"


def claim(atlas: Atlas, base: str | None) -> None:
    match atlas.database.check_owner():
        case Owner.EMPTY:
            atlas.database.stamp()
            create(atlas, base or f"{default_base()}{uuid.uuid4()}:")
        case Owner.UNSTAMPED:
            atlas.database.stamp()
            upgrade(atlas)
        case _:
            upgrade(atlas)


def create(atlas: Atlas, base: str) -> None:
    create_tables(atlas)
    atlas.database.save_setting("base", base)
    atlas.editor.apply(server_agent(), [Create(prefix=prefix_of(start), label=label) for start, label in starting()])
    atlas.database.save_setting("projection", projection_version())


def upgrade(atlas: Atlas) -> None:
    if atlas.database.setting("projection") == projection_version():
        create_tables(atlas)
        return
    replay(atlas)
    name_inventory(atlas)
    atlas.database.save_setting("projection", projection_version())


def create_tables(atlas: Atlas) -> None:
    for owner in (atlas.database, atlas.log, *atlas.log.projections):
        for part in owner.schema().split(";\n"):
            if part.strip():
                atlas.database.connection.execute(part)


def drop_projections(atlas: Atlas) -> None:
    for projection in atlas.log.projections:
        for table in projection.tables():
            atlas.database.connection.execute(f"DROP TABLE IF EXISTS {table}")


def replay(atlas: Atlas) -> None:
    drop_projections(atlas)
    create_tables(atlas)
    for change in atlas.log.log():
        atlas.log.hand_out(change)


def name_inventory(atlas: Atlas) -> None:
    for entity in atlas.log.entities():
        if atlas.terms.label(entity) is not None or not atlas.places.inventoried(entity):
            continue
        match atlas.places.place(entity):
            case None:
                continue
            case path:
                terms = Terms(entity=entity, **inventory_terms(path, atlas.places.kind(entity)))
                try:
                    atlas.editor.apply(server_agent(), [terms])
                except Duplicate:
                    continue


def prepare_ranges(atlas: Atlas) -> None:
    for owner in (atlas.reader, atlas.chunks, atlas.marks, atlas.decisions):
        owner.prepare()
