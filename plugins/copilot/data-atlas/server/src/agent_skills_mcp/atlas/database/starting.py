from collections.abc import Callable
from pathlib import Path

from fastmcp.exceptions import ToolError
from fastmcp.utilities.logging import get_logger

from agent_skills_mcp.atlas.database.opening import create_database
from agent_skills_mcp.atlas.errors.base import AtlasError
from agent_skills_mcp.atlas.settings import DatabaseSettings
from agent_skills_mcp.problems import Problems, end_sentence


def read_start_settings(read_settings: Callable[[], DatabaseSettings]) -> DatabaseSettings | None:
    logger = get_logger(__name__)
    try:
        return read_settings()
    except (AtlasError, ToolError) as error:
        logger.warning("%s", error)
    except Problems as error:
        logger.warning("%s", "\n".join(each.format_line() for each in error.problems))
    return None


def make_data_folder(data_folder: Path, database: Path) -> None:
    if database.is_relative_to(data_folder.resolve()):
        data_folder.mkdir(parents=True, exist_ok=True)


def create_first_database(settings: DatabaseSettings, data_folder: Path) -> None:
    logger = get_logger(__name__)
    try:
        make_data_folder(data_folder, settings.database)
        created = create_database(settings.database, settings.start_timeout_seconds, settings.write_ahead_retry_seconds)
    except (AtlasError, OSError) as error:
        logger.warning("%s", end_sentence(str(error)))
    else:
        if created:
            logger.info("Data Atlas made a new database at %s.", settings.database)


def start_database(read_settings: Callable[[], DatabaseSettings], data_folder: Path) -> None:
    match read_start_settings(read_settings):
        case None:
            pass
        case settings:
            create_first_database(settings, data_folder)
