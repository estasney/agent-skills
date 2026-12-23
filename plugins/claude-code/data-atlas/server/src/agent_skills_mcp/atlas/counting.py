import sqlite3

from agent_skills_mcp.atlas.chunks import ChunkStore, split_text
from agent_skills_mcp.atlas.places import Places
from agent_skills_mcp.atlas.reading import FileReader, State
from agent_skills_mcp.atlas.records import Closed
from agent_skills_mcp.atlas.rows import fetch_rows
from agent_skills_mcp.atlas.settings import RangeSettings


class Counts(Closed):
    not_leased: int
    held: int
    waiting_for_resolve: int
    done: int
    files_changed: int
    files_missing: int
    files_unreadable: int


class RangeCounter:
    def __init__(self, connection: sqlite3.Connection, places: Places, reader: FileReader, chunks: ChunkStore) -> None:
        self.connection = connection
        self.places = places
        self.reader = reader
        self.chunks = chunks

    def count_ranges(self, settings: RangeSettings) -> Counts:
        now = self.chunks.read_clock()
        done = self.chunks.read_chunked_versions()
        each = [
            self.count_file(file, version, done, settings.range_max, now)
            for file, version in self.places.list_file_versions()
        ]
        return Counts(**{name: sum(getattr(counted, name) for counted in each) for name in Counts.model_fields})

    def count_file(self, file: str, version: str, done: set[tuple[str, str]], size: int, now: float) -> Counts:
        match self.reader.read_current_file(file, version):
            case (_, State.MISSING):
                return Counts(
                    not_leased=0,
                    held=0,
                    waiting_for_resolve=0,
                    done=0,
                    files_changed=0,
                    files_missing=1,
                    files_unreadable=0,
                )
            case (_, State.UNREADABLE):
                return Counts(
                    not_leased=0,
                    held=0,
                    waiting_for_resolve=0,
                    done=0,
                    files_changed=0,
                    files_missing=0,
                    files_unreadable=1,
                )
            case (_, State.CHANGED):
                return Counts(
                    not_leased=0,
                    held=0,
                    waiting_for_resolve=0,
                    done=0,
                    files_changed=1,
                    files_missing=0,
                    files_unreadable=0,
                )
            case (_, str(whole)) if (file, version) not in done:
                return Counts(
                    not_leased=len(split_text(whole, size)),
                    held=0,
                    waiting_for_resolve=0,
                    done=0,
                    files_changed=0,
                    files_missing=0,
                    files_unreadable=0,
                )
            case (_, str()):
                return self.count_chunks(file, version, now)
            case _:
                return Counts(
                    not_leased=0,
                    held=0,
                    waiting_for_resolve=0,
                    done=0,
                    files_changed=0,
                    files_missing=0,
                    files_unreadable=0,
                )

    def count_chunks(self, file: str, version: str, now: float) -> Counts:
        match fetch_rows(
            self.connection,
            "SELECT "
            "count(*) FILTER (WHERE r.stage IS NOT NULL), "
            "count(*) FILTER (WHERE r.stage IS NULL AND l.chunk IS NOT NULL), "
            "count(*) FILTER (WHERE r.stage IS NULL AND l.chunk IS NULL AND m.stage IS NOT NULL), "
            "count(*) FILTER (WHERE r.stage IS NULL AND l.chunk IS NULL AND m.stage IS NULL) "
            "FROM chunk c "
            "LEFT JOIN stage_commit r ON r.chunk = c.id AND r.stage = 'resolve' "
            "LEFT JOIN stage_commit m ON m.chunk = c.id AND m.stage = 'mark' "
            "LEFT JOIN (SELECT DISTINCT chunk FROM lease WHERE held_until > ?) l ON l.chunk = c.id "
            "WHERE c.file = ? AND c.version = ?",
            str(now),
            file,
            version,
        ):
            case [(int(done), int(busy), int(waiting), int(left))]:
                return Counts(
                    not_leased=left,
                    held=busy,
                    waiting_for_resolve=waiting,
                    done=done,
                    files_changed=0,
                    files_missing=0,
                    files_unreadable=0,
                )
            case found:
                raise TypeError(found)
