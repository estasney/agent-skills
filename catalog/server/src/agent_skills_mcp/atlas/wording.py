from pathlib import Path
from typing import NoReturn

from agent_skills_mcp.atlas.chunks import (
    FileChanged,
    FileMissing,
    FileUnreadable,
    LeaseEnded,
    RangeDone,
    Stage,
    UnknownRange,
)
from agent_skills_mcp.atlas.committing import Undecided
from agent_skills_mcp.atlas.correcting import NothingToEdit, PathNamed
from agent_skills_mcp.atlas.db import BrokenKey, DatabaseFailure
from agent_skills_mcp.atlas.deciding import CreatedInCall, MarkOpen, Repeated, UnknownItem
from agent_skills_mcp.atlas.directives import (
    BadDirective,
    Blank,
    EmptyTerm,
    NoStartTerm,
    NoTextPrefix,
    TooManyMiddleTerms,
    TooManyTerms,
    UndecodableTerm,
    UnencodedCharacters,
    UnencodedHyphen,
    Unmatched,
)
from agent_skills_mcp.atlas.editing import EmptyEntity, UnknownStatement
from agent_skills_mcp.atlas.entities import BuiltIn, Duplicate, Redirected, RemovedEntity
from agent_skills_mcp.atlas.git import GitMissing, GitRefused
from agent_skills_mcp.atlas.ids import UnknownEntity, UnknownReference
from agent_skills_mcp.atlas.leasing import NothingLeft
from agent_skills_mcp.atlas.listing import ClosedRules, DatabaseLocation, NoLocation
from agent_skills_mcp.atlas.lookup import NoLine
from agent_skills_mcp.atlas.marking import MarkClosed
from agent_skills_mcp.atlas.marks import NoItem, NotCommitted, NotFinished
from agent_skills_mcp.atlas.merging import Inventoried, SameEntity
from agent_skills_mcp.atlas.opening import NoDatabase, NoFolder, UnknownRevision
from agent_skills_mcp.atlas.ownership import DatabaseSigns, ForeignDatabase, get_application_id
from agent_skills_mcp.atlas.records import EntityId
from agent_skills_mcp.atlas.tagging import NotSurveyed
from agent_skills_mcp.models.base import UnknownHome
from agent_skills_mcp.problems import end_sentence


def describe_error(error: Exception) -> str:
    return (
        describe_database(error)
        or describe_location(error)
        or describe_entity(error)
        or describe_range(error)
        or describe_item(error)
        or describe_directive(error)
        or refuse_unknown(error)
    )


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
                f"{path} is a SQLite database of another program. {describe_stamp(found)}. "
                f"It has no Data Atlas base setting. {describe_names(found)}"
            )
        case NoDatabase(path=path):
            return f"There is no database at {path}"
        case NoFolder(path=path):
            return f"There is no folder at {path}, so no database can be made in it"
        case UnknownRevision(path=path, revision=revision):
            return f"A newer version of Data Atlas wrote {path}. This version does not know its revision {revision}"
        case _:
            return None


def describe_stamp(found: DatabaseSigns) -> str:
    match found.stamp:
        case 0:
            return "It has no application id"
        case stamp:
            return f"Its application id is {stamp} and the Data Atlas id is {get_application_id()}"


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
        case NotSurveyed(location=location):
            return f"{location} has not been surveyed"
        case ClosedRules(paths=paths):
            return f"This server cannot open {' and '.join(str(path) for path in paths)}, so it cannot tell what git ignores"
        case GitMissing(location=location):
            return f"git is not installed, so {location} cannot be listed"
        case GitRefused(location=location, code=code, output=output):
            return f"git ended with exit code {code} for {location} and wrote {output}"
        case _:
            return None


def describe_entity(error: Exception) -> str | None:
    match error:
        case UnknownEntity(entity=entity):
            return f"{entity} is not an entity in the database"
        case Duplicate(entity=entity):
            return f"{entity} already has this label and description"
        case EmptyEntity():
            return "A new entity needs a label, a description, an alias or a statement"
        case Redirected(entity=entity, target=target):
            return f"{entity} was merged into {target}"
        case UnknownStatement(entity=entity, unknown=unknown):
            return f"{entity} has no statements {unknown}"
        case UnknownReference(reference=reference):
            return f"{reference} is not a reference in the database"
        case BuiltIn(entity=entity):
            return f"{entity} is a built-in class or property. It cannot be matched, merged or edited"
        case RemovedEntity(entity=entity):
            return f"{entity} is removed. It has no label or description"
        case Inventoried(entity=entity):
            return (
                f"{entity} is a file or directory in the inventory and cannot be merged. A merge says that entities "
                "are the same thing. A link from a thing to the file that defines it is not supported"
            )
        case PathNamed(entity=entity):
            return (
                f"{entity} is a file or directory in the inventory. Its label is its path. Its label and "
                "description cannot be edited"
            )
        case SameEntity(entity=entity):
            return f"Every id in the list leads to {entity}"
        case NothingToEdit():
            return "An edit needs a label, a description or aliases"
        case NoLine(missing=missing):
            return ". ".join(describe_lost_line(entity, file, quote) for entity, file, quote in missing)
        case _:
            return None


def describe_lost_line(entity: EntityId, file: str, quote: str) -> str:
    return (
        f"{entity} is mentioned as {quote!r} in {file}. The mention was marked before lines were stored. "
        "The file has changed since then, is gone or cannot be read, so the line is not known"
    )


def describe_range(error: Exception) -> str | None:
    match error:
        case NothingLeft():
            return "No range is left to lease. Every range of a text file is held or done"
        case UnknownRange(leased=leased):
            return f"{leased} is not a range that lease_range returned"
        case LeaseEnded(leased=leased, seconds=seconds):
            return f"The lease on {leased} ended {seconds:.0f} seconds ago"
        case FileMissing(path=path, leased=leased):
            return f"{path} is gone since {leased} was leased"
        case FileChanged(path=path, leased=leased):
            return f"The bytes of {path} changed since {leased} was leased"
        case FileUnreadable(path=path):
            return f"{path} is there, but this server cannot read it"
        case MarkClosed(leased=leased):
            return f"The mark stage of {leased} is committed. It takes no more marks"
        case MarkOpen(leased=leased):
            return f"The mark stage of {leased} is not committed. Commit it before you resolve"
        case RangeDone(leased=leased, stages=stages):
            return f"{leased} is done. Its {describe_stages(stages)} committed"
        case Undecided(leased=leased, undecided=undecided):
            return f"This lease has no decision for {', '.join(undecided)} of {leased}"
        case _:
            return None


def describe_stages(stages: tuple[Stage, ...]) -> str:
    match stages:
        case [stage]:
            return f"{stage} stage is"
        case _:
            return f"{' and '.join(stages)} stages are"


def describe_item(error: Exception) -> str | None:
    match error:
        case UnknownItem(item=item, leased=leased):
            return f"{item} is not an item of {leased}"
        case NoItem(item=item):
            return f"{item} is not an item in the database"
        case NotCommitted(item=item):
            return f"{item} comes from a mark stage that was not committed"
        case NotFinished(item=item):
            return f"The range of {item} is not finished. {item} is decided with resolve under its lease"
        case Repeated(item=item):
            return f"{item} has more than one decision in this call"
        case CreatedInCall(decision=decision):
            return f"decisions[{decision}] in this call creates an entity with this label and description"
        case _:
            return None


def describe_directive(error: Exception) -> str | None:
    match error:
        case BadDirective():
            return describe_syntax(error)
        case Blank():
            return (
                "Its text begins or ends with white space. Mark the name without it. "
                "Put the space in the prefix or suffix"
            )
        case Unmatched(places=0):
            return "It matches no text"
        case Unmatched(places=places):
            return f"It matches {places} places"
        case _:
            return None


def describe_syntax(error: BadDirective) -> str | None:
    match error:
        case NoTextPrefix():
            return "It does not start with 'text='"
        case UnencodedCharacters(characters=characters):
            return f"Percent-encode the characters {characters}"
        case TooManyTerms():
            return "It has more than four terms"
        case NoStartTerm():
            return "It has no start term"
        case TooManyMiddleTerms():
            return "It has more than two terms between prefix and suffix"
        case EmptyTerm():
            return "A term is empty"
        case UnencodedHyphen(term=term):
            return f"The term {term!r} has an unencoded '-'"
        case UndecodableTerm(term=term):
            return f"The term {term!r} does not percent-decode to UTF-8"
        case _:
            return None
