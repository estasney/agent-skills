from collections.abc import Callable
from pathlib import Path

from fastmcp.exceptions import ToolError
from fastmcp.utilities.logging import get_logger

from agent_skills_mcp.atlas.db import BrokenKey, DatabaseFailure
from agent_skills_mcp.atlas.opening import NoFolder, create_database
from agent_skills_mcp.atlas.ownership import ForeignDatabase
from agent_skills_mcp.atlas.refusals import explain_settings
from agent_skills_mcp.atlas.settings import BadRuntimeSettings, DatabaseSettings, get_setting_name
from agent_skills_mcp.atlas.wording import describe_failure
from agent_skills_mcp.problems import Problems


def read_start_settings(read_settings: Callable[[], DatabaseSettings]) -> DatabaseSettings | None:
    logger = get_logger(__name__)
    try:
        return read_settings()
    except BadRuntimeSettings as error:
        logger.warning("%s", Problems(explain_settings(error, get_setting_name)))
    except (ToolError, Problems, OSError) as error:
        logger.warning("%s", error)
    return None


def make_data_folder(data_folder: Path, database: Path) -> None:
    if database.is_relative_to(data_folder.resolve()):
        data_folder.mkdir(parents=True, exist_ok=True)


def create_first_database(settings: DatabaseSettings, data_folder: Path) -> None:
    logger = get_logger(__name__)
    try:
        make_data_folder(data_folder, settings.database)
        created = create_database(settings.database, settings.start_timeout_seconds, settings.write_ahead_retry_seconds)
    except (ForeignDatabase, NoFolder, BrokenKey, DatabaseFailure, OSError) as error:
        logger.warning("%s", describe_failure(error, settings.database))
    else:
        if created:
            logger.info("Data Atlas made a new database at %s.", settings.database)


def start_database(read_settings: Callable[[], DatabaseSettings], data_folder: Path) -> None:
    match read_start_settings(read_settings):
        case None:
            pass
        case settings:
            create_first_database(settings, data_folder)
