from pathlib import Path
from typing import NoReturn

from agent_skills_mcp.atlas.db import BrokenKey, DatabaseFailure
from agent_skills_mcp.atlas.git import GitMissing, GitRefused
from agent_skills_mcp.atlas.inventory.listing import ClosedRules, DatabaseLocation, NoLocation
from agent_skills_mcp.atlas.opening import NoDatabase, NoFolder, UnknownRevision
from agent_skills_mcp.atlas.ownership import DatabaseSigns, ForeignDatabase, get_application_id
from agent_skills_mcp.models.base import UnknownHome
from agent_skills_mcp.problems import end_sentence


def describe_error(error: Exception) -> str:
    return describe_database(error) or describe_location(error) or refuse_unknown(error)


def describe_failure(
    error: NoDatabase | NoFolder | ForeignDatabase | UnknownRevision | BrokenKey | DatabaseFailure | OSError,
    database: Path,
) -> str:
    match error:
        case NoDatabase() | NoFolder() | ForeignDatabase() | UnknownRevision():
            return end_sentence(describe_error(error))
        case BrokenKey():
            return end_sentence(f"{database} cannot be used. {error}")
        case DatabaseFailure() | OSError():
            return end_sentence(str(error))


def refuse_unknown(error: Exception) -> NoReturn:
    raise TypeError(error)


def describe_database(error: Exception) -> str | None:
    match error:
        case ForeignDatabase(path=path, found=found):
            return (
                f"{path} does not have the application id of Data Atlas, which is {get_application_id()}. "
                f"{describe_stamp(found)}. {describe_names(found)}"
            )
        case NoDatabase(path=path):
            return f"There is no database at {path}"
        case NoFolder(path=path):
            return f"There is no folder at {path}, so no database can be made in it"
        case UnknownRevision(path=path, revision=None):
            return f"Another version of Data Atlas wrote {path}. It has no revision"
        case UnknownRevision(path=path, revision=revision):
            return f"Another version of Data Atlas wrote {path}. This version does not know its revision {revision}"
        case _:
            return None


def describe_stamp(found: DatabaseSigns) -> str:
    match found.stamp:
        case 0:
            return "It has no application id"
        case stamp:
            return f"Its application id is {stamp}"


def describe_names(found: DatabaseSigns) -> str:
    match sorted(found.names):
        case []:
            return "It has no tables or indexes"
        case names:
            return f"Its tables and indexes are {', '.join(names)}"


def describe_location(error: Exception) -> str | None:
    match error:
        case NoLocation(location=location):
            return f"There is no file or folder at {location}"
        case DatabaseLocation(location=location):
            return f"{location} is the database. The database is never part of a source"
        case UnknownHome():
            return str(error)
        case ClosedRules(paths=paths):
            return f"This server cannot open {' and '.join(str(path) for path in paths)}, so it cannot tell what git ignores"
        case GitMissing(location=location):
            return f"git is not installed, so {location} cannot be listed"
        case GitRefused(location=location, code=code, output=output):
            return f"git ended with exit code {code} for {location} and wrote {output}"
        case _:
            return None
