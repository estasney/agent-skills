from datetime import datetime

from sqlalchemy import Connection

from agent_skills_mcp.atlas.chunks import (
    Passage,
    RangeId,
    Stage,
    add_chunks,
    add_lease,
    build_passage,
    list_chunks,
    read_stage,
    split_text,
)
from agent_skills_mcp.atlas.finding import CurrentFile, find_passage, find_uncut_file
from agent_skills_mcp.atlas.marking import Item, build_items
from agent_skills_mcp.atlas.marks import read_chunk_items
from agent_skills_mcp.atlas.reading import drop_shadowed, list_current_files
from agent_skills_mcp.atlas.records import Closed
from agent_skills_mcp.atlas.settings import RangeSearchSettings


class Leased(Closed):
    range: RangeId
    stage: Stage
    path: str
    text: str
    items: list[Item]


class NothingLeft(LookupError):
    pass


def lease_next_range(connection: Connection, settings: RangeSearchSettings, now: datetime) -> Leased:
    found = prepare_passage(connection, settings.range_max, now)
    if found is None:
        raise NothingLeft
    lease = add_lease(connection, found.chunk, settings.compute_lease_end(now))
    return Leased(
        range=f"R{lease}",
        stage=read_stage(connection, found.chunk),
        path=str(found.path),
        text=found.text,
        items=build_items(connection, read_chunk_items(connection, found.chunk), settings),
    )


def prepare_passage(connection: Connection, size: int, now: datetime) -> Passage | None:
    files = drop_shadowed(list_current_files(connection))
    for stage in (Stage.RESOLVE, Stage.MARK):
        if found := find_passage(list_chunks(connection, stage, now), files):
            return found
    match find_uncut_file(connection, files):
        case None:
            return None
        case found:
            return cut_file(connection, found, size)


def cut_file(connection: Connection, current: CurrentFile, size: int) -> Passage:
    file = current.file
    first, *_ = add_chunks(connection, file.entity, file.version, split_text(current.text, size))
    return build_passage(first, file.path, current.text)
