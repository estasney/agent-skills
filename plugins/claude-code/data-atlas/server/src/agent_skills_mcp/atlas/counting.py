from collections import Counter
from datetime import datetime

from sqlalchemy import Connection

from agent_skills_mcp.atlas.chunks import count_chunks, split_text
from agent_skills_mcp.atlas.places import list_file_versions
from agent_skills_mcp.atlas.reading import State, StoredFile, list_stored_files, read_current_file
from agent_skills_mcp.atlas.records import Closed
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
    counted = count_chunks(connection, now)
    total = Counter[str]()
    for file in list_stored_files(connection, list_file_versions(connection)):
        total += count_file_ranges(file, counted.get((file.entity, file.version)), settings.range_max)
    return Counts(**{name: total[name] for name in Counts.model_fields})


def count_file_ranges(file: StoredFile, counted: Counter[str] | None, size: int) -> Counter[str]:
    match read_current_file(file), counted:
        case State.MISSING, _:
            return Counter(files_missing=1)
        case State.UNREADABLE, _:
            return Counter(files_unreadable=1)
        case State.CHANGED, _:
            return Counter(files_changed=1)
        case str(whole), None:
            return Counter(not_leased=len(split_text(whole, size)))
        case str(), Counter() as found:
            return found
        case _:
            return Counter()
