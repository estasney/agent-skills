import sqlite3
import uuid
from datetime import datetime

from agent_skills_mcp.atlas.atlas import Atlas
from agent_skills_mcp.atlas.database import require_owner
from agent_skills_mcp.atlas.editing import Create, Terms
from agent_skills_mcp.atlas.entities import Duplicate
from agent_skills_mcp.atlas.marks import Unlined
from agent_skills_mcp.atlas.ownership import Owner, get_default_base, write_stamp
from agent_skills_mcp.atlas.places import build_inventory_terms
from agent_skills_mcp.atlas.reading import find_line_number
from agent_skills_mcp.atlas.records import EntityId, build_server_agent
from agent_skills_mcp.atlas.rows import fetch_rows
from agent_skills_mcp.atlas.vocabulary import get_prefix, list_start_terms


def get_projection_version() -> str:
    return "terms-5"


def claim_database(atlas: Atlas, base: str | None, now: datetime) -> None:
    match require_owner(atlas.database.path, atlas.database.connection):
        case Owner.EMPTY:
            write_stamp(atlas.database.connection)
            create_atlas(atlas, base or f"{get_default_base()}{uuid.uuid4()}:", now)
        case Owner.UNSTAMPED:
            write_stamp(atlas.database.connection)
            upgrade_atlas(atlas, now)
        case _:
            upgrade_atlas(atlas, now)


def create_atlas(atlas: Atlas, base: str, now: datetime) -> None:
    create_tables(atlas)
    atlas.settings.save_setting("base", base)
    atlas.editor.apply(
        build_server_agent(),
        [Create(prefix=get_prefix(start), label=label) for start, label in list_start_terms()],
        now,
    )
    atlas.settings.save_setting("projection", get_projection_version())


def upgrade_atlas(atlas: Atlas, now: datetime) -> None:
    if atlas.settings.read_setting("projection") == get_projection_version():
        create_tables(atlas)
        add_line_column(atlas.database.connection)
        return
    replay_changes(atlas)
    add_line_column(atlas.database.connection)
    name_inventory(atlas, now)
    atlas.settings.save_setting("projection", get_projection_version())


def create_tables(atlas: Atlas) -> None:
    for owner in (
        atlas.settings,
        atlas.ids,
        atlas.log,
        *atlas.log.projections,
        atlas.reader,
        atlas.listings,
        atlas.chunks,
        atlas.marks,
        atlas.decisions,
    ):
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


def name_inventory(atlas: Atlas, now: datetime) -> None:
    for entity in atlas.ids.list_entities():
        if atlas.terms.read_label(entity) is not None or not atlas.places.is_inventoried(entity):
            continue
        match atlas.places.find_path(entity):
            case None:
                continue
            case path:
                terms = Terms(entity=entity, **build_inventory_terms(path, atlas.places.read_kind(entity)))
                try:
                    atlas.editor.apply(build_server_agent(), [terms], now)
                except Duplicate:
                    continue


def add_line_column(connection: sqlite3.Connection) -> None:
    if not fetch_rows(connection, "SELECT 1 FROM pragma_table_info('annotation') WHERE name = 'line'"):
        connection.execute("ALTER TABLE annotation ADD COLUMN line INTEGER")


def fill_lines(atlas: Atlas, entities: list[EntityId]) -> None:
    unlined: dict[tuple[EntityId, str], list[Unlined]] = {}
    for entity in entities:
        for each in atlas.marks.list_unlined(atlas.terms.follow_redirects(entity)):
            unlined.setdefault((each.file, each.version), []).append(each)
    for (file, version), marks in unlined.items():
        match atlas.reader.read_current_file(file, version):
            case (_, str(whole)):
                atlas.marks.save_lines({each.annotation: find_line_number(whole, each.start) for each in marks})
            case _:
                continue
