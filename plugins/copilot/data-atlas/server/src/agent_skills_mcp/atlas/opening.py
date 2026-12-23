from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import datetime

from agent_skills_mcp.atlas.atlas import Atlas, build_atlas
from agent_skills_mcp.atlas.database import NoDatabase, open_database
from agent_skills_mcp.atlas.settings import DatabaseSettings
from agent_skills_mcp.atlas.upgrading import claim_database


def open_atlas(settings: DatabaseSettings, read_time: Callable[[], datetime], base: str | None = None) -> Atlas:
    atlas = build_atlas(open_database(settings))
    try:
        with atlas.database.open_transaction():
            claim_database(atlas, base, read_time())
    except BaseException:
        atlas.database.close()
        raise
    return atlas


def open_existing_atlas(settings: DatabaseSettings, read_time: Callable[[], datetime]) -> Atlas:
    if not settings.database.is_file():
        raise NoDatabase(settings.database)
    return open_atlas(settings, read_time)


@contextmanager
def read_atlas(atlas: Atlas) -> Generator[Atlas]:
    try:
        with atlas.database.open_snapshot():
            yield atlas
    finally:
        atlas.database.close()


@contextmanager
def write_atlas(atlas: Atlas) -> Generator[Atlas]:
    try:
        with atlas.database.open_transaction():
            yield atlas
    finally:
        atlas.database.close()
