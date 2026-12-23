import uuid
from datetime import datetime

from sqlalchemy import Connection, delete

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.editing import Create, Terms, apply_edits
from agent_skills_mcp.atlas.entities import Duplicate
from agent_skills_mcp.atlas.ids import list_entities
from agent_skills_mcp.atlas.log import apply_change, list_changes
from agent_skills_mcp.atlas.marks import Unlined, list_unlined, save_lines
from agent_skills_mcp.atlas.ownership import get_default_base
from agent_skills_mcp.atlas.places import build_inventory_terms, find_path, is_inventoried, read_kind
from agent_skills_mcp.atlas.reading import find_line_number, read_current_file
from agent_skills_mcp.atlas.records import EntityId, build_server_agent
from agent_skills_mcp.atlas.setting_store import read_setting, save_setting
from agent_skills_mcp.atlas.terms import follow_redirects, read_label
from agent_skills_mcp.atlas.vocabulary import get_prefix, list_start_terms


def get_projection_version() -> str:
    return "terms-5"


def write_contents(connection: Connection, base: str | None, now: datetime) -> None:
    if read_setting(connection, "base") is None:
        create_atlas(connection, base or f"{get_default_base()}{uuid.uuid4()}:", now)
    elif read_setting(connection, "projection") != get_projection_version():
        rebuild_projections(connection)
        name_inventory(connection, now)
    save_setting(connection, "projection", get_projection_version())


def create_atlas(connection: Connection, base: str, now: datetime) -> None:
    save_setting(connection, "base", base)
    apply_edits(
        connection,
        build_server_agent(),
        [Create(prefix=get_prefix(start), label=label) for start, label in list_start_terms()],
        now,
    )


def rebuild_projections(connection: Connection) -> None:
    for table in (
        orm.Current,
        orm.CurrentReference,
        orm.History,
        orm.Label,
        orm.LabelHistory,
        orm.Description,
        orm.DescriptionHistory,
        orm.Alias,
        orm.Redirect,
        orm.EntityMention,
        orm.Term,
        orm.TermName,
        orm.TermWords,
        orm.TermGrams,
        orm.TrigramName,
        orm.Trigram,
    ):
        connection.execute(delete(table))
    for change in list_changes(connection):
        apply_change(connection, change)


def name_inventory(connection: Connection, now: datetime) -> None:
    for entity in list_entities(connection):
        if read_label(connection, entity) is not None or not is_inventoried(connection, entity):
            continue
        match find_path(connection, entity):
            case None:
                continue
            case path:
                terms = Terms(entity=entity, **build_inventory_terms(path, read_kind(connection, entity)))
                try:
                    apply_edits(connection, build_server_agent(), [terms], now)
                except Duplicate:
                    continue


def fill_lines(connection: Connection, entities: list[EntityId]) -> None:
    unlined: dict[tuple[EntityId, str], list[Unlined]] = {}
    for entity in entities:
        for each in list_unlined(connection, follow_redirects(connection, entity)):
            unlined.setdefault((each.file, each.version), []).append(each)
    for (file, version), marks in unlined.items():
        match read_current_file(connection, file, version):
            case (_, str(whole)):
                save_lines(connection, {each.annotation: find_line_number(whole, each.start) for each in marks})
            case _:
                continue
