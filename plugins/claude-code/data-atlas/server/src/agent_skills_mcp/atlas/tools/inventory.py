from sqlalchemy import Engine

from agent_skills_mcp.atlas.deps.base import GetEngineDep, GetSettingsDep
from agent_skills_mcp.atlas.deps.source_reader import SourceReaderDep
from agent_skills_mcp.atlas.inventory.store import store_source_files
from agent_skills_mcp.atlas.models.inventory import LocationIngested, RootFolder
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.source_reader.protocol import SourceReader


def ingest_location(
    root_folder: RootFolder,
    source_reader: SourceReader = SourceReaderDep,
    engine: Engine = GetEngineDep,
    settings: Settings = GetSettingsDep,
) -> LocationIngested:
    """
    Ingest the files below a root folder.
    Call it again to pick up new and changed files.
    A changed file gets new ranges to mark and its old mentions stay.
    A file that is gone or ignored keeps its records and is no longer listed.
    The reply has the number of files and the number of new ranges to mark.
    When `new_ranges` is 0, these files are already ingested.
    """
    return store_source_files(engine, root_folder, source_reader.read_files(root_folder), settings.range_max)
