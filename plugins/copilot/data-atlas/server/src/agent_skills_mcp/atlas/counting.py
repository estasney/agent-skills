from collections import Counter
from datetime import datetime

from sqlalchemy import Connection

from agent_skills_mcp.atlas.chunks import count_chunks, list_cut_versions, split_text
from agent_skills_mcp.atlas.places import list_file_versions
from agent_skills_mcp.atlas.reading import State, read_current_file
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.settings import RangeSettings


class Counts(Closed):
    not_leased: int
    held: int
    waiting_for_resolve: int
    done: int
    files_changed: int
    files_missing: int
    files_unreadable: int


def count_all_ranges(connection: Connection, settings: RangeSettings, now: datetime) -> Counts:
    cut = list_cut_versions(connection)
    total = Counter[str]()
    for file, version in list_file_versions(connection):
        total += count_file_ranges(connection, file, version, cut, settings.range_max, now)
    return Counts(**{name: total[name] for name in Counts.model_fields})


def count_file_ranges(
    connection: Connection, file: EntityId, version: str, cut: set[tuple[EntityId, str]], size: int, now: datetime
) -> Counter[str]:
    match read_current_file(connection, file, version):
        case (_, State.MISSING):
            return Counter(files_missing=1)
        case (_, State.UNREADABLE):
            return Counter(files_unreadable=1)
        case (_, State.CHANGED):
            return Counter(files_changed=1)
        case (_, str(whole)) if (file, version) not in cut:
            return Counter(not_leased=len(split_text(whole, size)))
        case (_, str()):
            return count_chunks(connection, file, version, now)
        case _:
            return Counter()
