from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import Engine, String, column, insert, select, table, text, update

from agent_skills_mcp.atlas.inventory.cut import cut_text_into_ranges
from agent_skills_mcp.atlas.models.inventory import LocationIngested, get_folder_prefix
from agent_skills_mcp.atlas.source_reader.protocol import SourceFile
from agent_skills_mcp.atlas.tables.files import File
from agent_skills_mcp.atlas.tables.ranges import Range


def store_source_files(
    engine: Engine, root_folder: Path, source_files: Iterable[SourceFile], size: int
) -> LocationIngested:
    """Make the inventory match the files that were read below a root folder."""
    found = [{"path": str(file.path), "hash": file.hash, "text": file.text} for file in source_files]
    with engine.begin() as conn:
        conn.execute(text("CREATE TEMP TABLE found (path TEXT PRIMARY KEY, hash TEXT NOT NULL, text TEXT)"))
        if found:
            conn.execute(text("INSERT INTO found VALUES (:path, :hash, :text)"), found)
        # SQLite needs WHERE TRUE between a SELECT with no WHERE and ON CONFLICT.
        conn.execute(
            text("""
                INSERT INTO file (path, hash, listed)
                SELECT path, hash, TRUE FROM found WHERE TRUE
                ON CONFLICT (path) DO UPDATE SET hash = excluded.hash, listed = TRUE
            """)
        )
        found_paths = select(column("path", String)).select_from(table("found"))
        conn.execute(
            update(File)
            .where(File.is_inside(get_folder_prefix(root_folder)), File.path.not_in(found_paths))
            .values(listed=False)
        )
        new_contents = conn.execute(
            text("""
                INSERT INTO content (file_id, hash, text)
                SELECT file.id, found.hash, found.text
                FROM found JOIN file ON file.path = found.path
                WHERE found.text IS NOT NULL
                ON CONFLICT (file_id, hash) DO NOTHING
                RETURNING id, text
            """)
        ).all()
        ranges = [
            {"content_id": content_id, "start": cut.start, "line": cut.line}
            for content_id, content_text in new_contents
            for cut in cut_text_into_ranges(content_text, size)
        ]
        if ranges:
            conn.execute(insert(Range), ranges)
        conn.execute(text("DROP TABLE found"))
    return LocationIngested(files=len(found), new_ranges=len(ranges))
