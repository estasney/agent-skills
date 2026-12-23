import uuid

from agent_skills_mcp.atlas.atlas import Atlas
from agent_skills_mcp.atlas.editing import Create, Terms
from agent_skills_mcp.atlas.ownership import Owner, get_default_base
from agent_skills_mcp.atlas.places import build_inventory_terms
from agent_skills_mcp.atlas.records import build_server_agent
from agent_skills_mcp.atlas.terms import Duplicate
from agent_skills_mcp.atlas.vocabulary import get_prefix, list_start_terms


def get_projection_version() -> str:
    return "terms-5"


def claim_database(atlas: Atlas, base: str | None) -> None:
    match atlas.database.check_owner():
        case Owner.EMPTY:
            atlas.database.write_stamp()
            create_atlas(atlas, base or f"{get_default_base()}{uuid.uuid4()}:")
        case Owner.UNSTAMPED:
            atlas.database.write_stamp()
            upgrade_atlas(atlas)
        case _:
            upgrade_atlas(atlas)


def create_atlas(atlas: Atlas, base: str) -> None:
    create_tables(atlas)
    atlas.database.save_setting("base", base)
    atlas.editor.apply(
        build_server_agent(), [Create(prefix=get_prefix(start), label=label) for start, label in list_start_terms()]
    )
    atlas.database.save_setting("projection", get_projection_version())


def upgrade_atlas(atlas: Atlas) -> None:
    if atlas.database.read_setting("projection") == get_projection_version():
        create_tables(atlas)
        return
    replay_changes(atlas)
    name_inventory(atlas)
    atlas.database.save_setting("projection", get_projection_version())


def create_tables(atlas: Atlas) -> None:
    for owner in (atlas.database, atlas.log, *atlas.log.projections):
        for part in owner.get_schema().split(";\n"):
            if part.strip():
                atlas.database.connection.execute(part)


def drop_projections(atlas: Atlas) -> None:
    for projection in atlas.log.projections:
        for table in projection.list_tables():
            atlas.database.connection.execute(f"DROP TABLE IF EXISTS {table}")


def replay_changes(atlas: Atlas) -> None:
    drop_projections(atlas)
    create_tables(atlas)
    for change in atlas.log.list_changes():
        atlas.log.hand_out(change)


def name_inventory(atlas: Atlas) -> None:
    for entity in atlas.log.list_entities():
        if atlas.terms.read_label(entity) is not None or not atlas.places.is_inventoried(entity):
            continue
        match atlas.places.find_path(entity):
            case None:
                continue
            case path:
                terms = Terms(entity=entity, **build_inventory_terms(path, atlas.places.read_kind(entity)))
                try:
                    atlas.editor.apply(build_server_agent(), [terms])
                except Duplicate:
                    continue


def prepare_ranges(atlas: Atlas) -> None:
    for owner in (atlas.reader, atlas.chunks, atlas.marks, atlas.decisions):
        owner.prepare_tables()
