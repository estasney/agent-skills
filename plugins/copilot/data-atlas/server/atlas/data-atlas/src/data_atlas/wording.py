from data_atlas.chunks import FileChanged, FileMissing, LeaseEnded, RangeDone, Stage, UnknownRange
from data_atlas.committing import Undecided
from data_atlas.correcting import NothingToEdit, PathNamed
from data_atlas.database import ForeignDatabase, NoDatabase
from data_atlas.deciding import CreatedInCall, MarkOpen, Repeated, UnknownItem
from data_atlas.directives import (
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
from data_atlas.editing import EmptyEntity, UnknownAlias, UnknownStatement
from data_atlas.entities import BuiltIn, Redirected, RemovedEntity
from data_atlas.git import GitMissing, GitRefused
from data_atlas.leasing import NothingLeft
from data_atlas.listing import DatabaseLocation, NoLocation
from data_atlas.log import UnknownEntity, UnknownReference
from data_atlas.lookup import NoLine
from data_atlas.marking import MarkClosed
from data_atlas.marks import NoItem, NotCommitted, NotFinished
from data_atlas.merging import Inventoried, SameEntity
from data_atlas.ownership import Found, get_application_id
from data_atlas.records import EntityId
from data_atlas.tagging import NotSurveyed
from data_atlas.terms import Duplicate


def describe_error(error: Exception) -> str:
    return (
        describe_database(error)
        or describe_location(error)
        or describe_entity(error)
        or describe_range(error)
        or describe_item(error)
        or describe_directive(error)
        or describe_unknown(error)
    )


def describe_unknown(error: Exception) -> str:
    match error:
        case UnknownEntity():
            return str(error)
        case _:
            raise TypeError(error)


def describe_database(error: Exception) -> str | None:
    match error:
        case ForeignDatabase(path=path, found=found):
            return (
                f"{path} is a SQLite database of another program, not of Data Atlas: it has {describe_stamp(found)}, "
                f"no Data Atlas base setting, and these tables and indexes: {', '.join(sorted(found.names)) or 'none'}"
            )
        case NoDatabase(path=path):
            return f"no database at {path}"
        case _:
            return None


def describe_stamp(found: Found) -> str:
    match found.stamp:
        case 0:
            return "no application id"
        case stamp:
            return f"application id {stamp}, not the Data Atlas id {get_application_id()}"


def describe_location(error: Exception) -> str | None:
    match error:
        case NoLocation(location=location):
            return str(location)
        case DatabaseLocation(location=location):
            return f"location {location} is the database; the database is never part of a source"
        case NotSurveyed(location=location):
            return f"not surveyed: {location}"
        case GitMissing(location=location):
            return f"git is not installed; cannot list {location}"
        case GitRefused(location=location, code=code, output=output):
            return f"git refused {location} (exit {code}): {output}"
        case _:
            return None


def describe_entity(error: Exception) -> str | None:
    match error:
        case Duplicate(entity=entity):
            return f"{entity} already has this label and description"
        case EmptyEntity():
            return "a new entity needs a label, a description, an alias or a statement"
        case Redirected(entity=entity, target=target):
            return f"{entity} was merged into {target}"
        case UnknownStatement(entity=entity, unknown=unknown):
            return f"{entity} has no statements {unknown}"
        case UnknownAlias(entity=entity, unknown=unknown):
            return f"{entity} has no aliases {unknown}"
        case UnknownReference(reference=reference):
            return f"{reference} is not a reference in the database"
        case BuiltIn(entity=entity):
            return f"{entity} is a built-in class or property; it cannot be matched, merged or edited"
        case RemovedEntity(entity=entity):
            return f"{entity} is removed; it has no label or description"
        case Inventoried(entity=entity):
            return (
                f"{entity} is a file or directory in the inventory and cannot be merged; a merge says two entities "
                "are the same thing, and a link from a thing to the file that defines it is not supported"
            )
        case PathNamed(entity=entity):
            return (
                f"{entity} is a file or directory in the inventory; its label is its path, so its label and "
                "description cannot be edited"
            )
        case SameEntity(entity=entity):
            return f"the two ids are one entity, {entity}"
        case NothingToEdit():
            return "an edit needs a label, a description or aliases"
        case NoLine(missing=missing):
            return "; ".join(describe_lost_line(entity, file, quote) for entity, file, quote in missing)
        case _:
            return None


def describe_lost_line(entity: EntityId, file: str, quote: str) -> str:
    return (
        f"{entity} is mentioned as {quote!r} in {file}, which changed or is gone since it was marked "
        "before lines were stored, so its line is not known"
    )


def describe_range(error: Exception) -> str | None:
    match error:
        case NothingLeft():
            return "no range is left to lease: every range of a text file is held or done"
        case UnknownRange(leased=leased):
            return f"{leased} is not a range that lease_range returned"
        case LeaseEnded(leased=leased, seconds=seconds):
            return f"the lease on {leased} ended {seconds:.0f} seconds ago"
        case FileMissing(path=path, leased=leased):
            return f"{path} is gone since {leased} was leased"
        case FileChanged(path=path, leased=leased):
            return f"the bytes of {path} changed since {leased} was leased"
        case MarkClosed(leased=leased):
            return f"the mark stage of {leased} is committed; it takes no more marks"
        case MarkOpen(leased=leased):
            return f"the mark stage of {leased} is not committed; commit it before resolve"
        case RangeDone(leased=leased, stages=stages):
            return f"{leased} is done: its {describe_stages(stages)} committed"
        case Undecided(leased=leased, undecided=undecided):
            return f"{', '.join(undecided)} of {leased} have no decision from this lease"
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
            return f"the range of {item} is not finished; {item} is decided with resolve under its lease"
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
                "its text begins or ends with white space; mark the name without it, "
                "and put the space in the prefix or suffix"
            )
        case Unmatched(places=0):
            return "it matches no text"
        case Unmatched(places=places):
            return f"it matches {places} places"
        case _:
            return None


def describe_syntax(error: BadDirective) -> str | None:
    match error:
        case NoTextPrefix():
            return "it does not start with 'text='"
        case UnencodedCharacters(characters=characters):
            return f"these characters must be percent-encoded: {characters}"
        case TooManyTerms():
            return "it has more than four terms"
        case NoStartTerm():
            return "it has no start term"
        case TooManyMiddleTerms():
            return "it has more than two terms between prefix and suffix"
        case EmptyTerm():
            return "a term is empty"
        case UnencodedHyphen(term=term):
            return f"term {term!r} has an unencoded '-'"
        case UndecodableTerm(term=term):
            return f"term {term!r} does not percent-decode to UTF-8"
        case _:
            return None
