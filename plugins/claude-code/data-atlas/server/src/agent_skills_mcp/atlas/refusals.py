from collections.abc import Callable

from fastmcp.exceptions import ValidationError as BadCall
from pydantic import JsonValue, TypeAdapter, ValidationError
from pydantic_core import ErrorDetails

from agent_skills_mcp.accepted import describe_accepted
from agent_skills_mcp.atlas.chunks import FileChanged, FileMissing, FileUnreadable, LeaseEnded, RangeDone, UnknownRange
from agent_skills_mcp.atlas.committing import Undecided
from agent_skills_mcp.atlas.correcting import NothingToEdit, PathNamed
from agent_skills_mcp.atlas.deciding import CreatedInCall, DecisionsRefused, MarkOpen, Refusal, Repeated, UnknownItem
from agent_skills_mcp.atlas.directives import Refused
from agent_skills_mcp.atlas.entities import BuiltIn, Duplicate, RemovedEntity
from agent_skills_mcp.atlas.git import GitMissing, GitRefused
from agent_skills_mcp.atlas.ids import UnknownEntity
from agent_skills_mcp.atlas.leasing import NothingLeft
from agent_skills_mcp.atlas.listing import ClosedRules, DatabaseLocation, NoLocation
from agent_skills_mcp.atlas.lookup import NoLine
from agent_skills_mcp.atlas.marking import MarkClosed
from agent_skills_mcp.atlas.marks import NoItem, NotCommitted, NotFinished
from agent_skills_mcp.atlas.merging import Barred, Inventoried, MergeRefused, SameEntity
from agent_skills_mcp.atlas.ownership import ForeignDatabase
from agent_skills_mcp.atlas.preparing import NoDatabase, UnknownRevision
from agent_skills_mcp.atlas.settings import BadRuntimeSettings, DatabaseSettings, RuntimeSettings, get_setting_name
from agent_skills_mcp.atlas.tagging import NotSurveyed
from agent_skills_mcp.atlas.tools import read_first_sentence
from agent_skills_mcp.atlas.wording import describe_error
from agent_skills_mcp.models.base import UnknownHome
from agent_skills_mcp.problems import Problem, Problems, format_value
from agent_skills_mcp.schema import compact_schema, find_schema_at
from agent_skills_mcp.validation import explain_validation_error


def describe_problem(kind: type[RuntimeSettings], error: ErrorDetails, name_setting: Callable[[str], str]) -> Problem:
    problem = explain_validation_error(
        error, compact_schema(TypeAdapter(JsonValue).validate_python(kind.model_json_schema()))
    )
    name = name_setting(problem.name)
    changes = {
        "name": name,
        "accepted": kind.model_fields[problem.name].description or problem.accepted,
    }
    return problem.model_copy(update=changes)


def explain_settings(error: BadRuntimeSettings, name_setting: Callable[[str], str]) -> list[Problem]:
    return [describe_problem(error.kind, each, name_setting) for each in error.errors]


def read_accepted(loc: tuple[int | str, ...], schema: JsonValue) -> str:
    match find_schema_at(schema, loc):
        case {"description": str(text)}:
            return read_first_sentence(text)
        case other:
            return describe_accepted(other, schema)


def read_choice(decision: JsonValue) -> str:
    match decision:
        case {"match": _}:
            return "match"
        case _:
            return "create"


def build_refusal(name: str, arguments: dict[str, object], wrong: Exception, accepted: str) -> Problem:
    return Problem(
        name=name,
        sent=format_value(arguments.get(name)) if name in arguments else "missing",
        wrong=describe_error(wrong),
        accepted=accepted,
    )


def explain_decision(index: int, sent: JsonValue, why: Refusal, schema: JsonValue) -> Problem:
    match why:
        case UnknownItem() | NoItem() | NotCommitted():
            wrong, accepted = (
                describe_error(why),
                read_accepted(("decisions", index, read_choice(sent), "item"), schema),
            )
        case Repeated():
            wrong, accepted = describe_error(why), read_accepted(("decisions",), schema)
        case NotFinished():
            wrong, accepted = describe_error(why), "resolve for this decision"
        case CreatedInCall():
            wrong, accepted = (
                describe_error(why),
                "one create for that entity in this call and match its id in a later call. "
                "Or use a create whose label or description tells the new entity apart",
            )
        case UnknownEntity():
            wrong, accepted = describe_error(why), "the id of an entity such as a candidate"
        case BuiltIn(entity=entity):
            wrong, accepted = (
                describe_error(why),
                f"an entity other than {entity}",
            )
        case RemovedEntity(entity=entity):
            wrong, accepted = (
                describe_error(why),
                f"an entity other than {entity} such as a candidate from a new mark or lease",
            )
        case Duplicate(entity=entity):
            wrong, accepted = (
                describe_error(why),
                f'a match on {entity}. Send {{"match":{{"item":…,"entity":"{entity}"}}}}. '
                "Or use a create whose label or description tells the new entity apart",
            )
    return Problem(name=f"decisions[{index}]", sent=format_value(sent), wrong=wrong, accepted=accepted)


def explain_barred(name: str, sent: object, why: Barred | PathNamed) -> Problem:
    match why:
        case UnknownEntity():
            wrong, accepted = describe_error(why), "the id of an entity such as a result of search_entities"
        case PathNamed():
            wrong, accepted = describe_error(why), "only new aliases for this entity or the id of another entity"
        case Inventoried():
            wrong, accepted = (
                describe_error(why),
                "the id of an entity that is not a file or directory in the inventory",
            )
        case BuiltIn() | RemovedEntity():
            wrong, accepted = describe_error(why), "the id of an entity that is not built-in or removed"
    return Problem(name=name, sent=format_value(sent), wrong=wrong, accepted=accepted)


def explain_duplicate(arguments: dict[str, object], why: Duplicate) -> Problem:
    entity = why.entity
    terms = (
        f"{entity} already has the label {format_value(why.label)} and the description {format_value(why.description)}"
    )
    if "location" in arguments:
        return Problem(
            name="location",
            sent=format_value(arguments["location"]),
            wrong=f"{terms}, which the inventory gives to that path",
            accepted=f"this location again after edit_entity gives {entity} another label or description. "
            "Or use a location without that path",
        )
    if "entities" in arguments:
        return Problem(
            name="entities",
            sent=format_value(arguments["entities"]),
            wrong=f"{terms}, which the merged entity would get",
            accepted=f"these entities again after edit_entity gives {entity} another label or description",
        )
    sent = {name: arguments[name] for name in ("label", "description") if arguments.get(name) is not None}
    return Problem(
        name=" and ".join(sent),
        verb="is" if len(sent) == 1 else "are",
        sent=" and ".join(format_value(value) for value in sent.values()),
        wrong=describe_error(why),
        accepted=f"a label or description that tells the entity apart from {entity}. "
        f"Or use merge_entities when it is the same thing as {entity}",
    )


def explain_error(error: Exception, arguments: dict[str, object], schema: JsonValue) -> Problem | None:
    match error:
        case ForeignDatabase(path=path):
            return Problem(
                name=get_setting_name("database"),
                sent=format_value(str(path)),
                wrong=describe_error(error),
                accepted=read_accepted(
                    ("database",), TypeAdapter(JsonValue).validate_python(DatabaseSettings.model_json_schema())
                ),
            )
        case UnknownRevision(path=path):
            return Problem(
                name=get_setting_name("database"),
                sent=format_value(str(path)),
                wrong=describe_error(error),
                accepted="this database again after an update of the data-atlas plugin",
            )
        case UnknownEntity() | BuiltIn() | RemovedEntity() | PathNamed() if "entity" in arguments:
            return explain_barred("entity", arguments["entity"], error)
        case Duplicate():
            return explain_duplicate(arguments, error)
        case NothingToEdit():
            return Problem(
                name="arguments",
                sent=format_value(arguments),
                wrong=describe_error(error),
                accepted="at least one of label, description and aliases",
            )
        case SameEntity() | UnknownEntity():
            return build_refusal("entities", arguments, error, read_accepted(("entities",), schema))
        case NoLine():
            return build_refusal(
                "entities",
                arguments,
                error,
                "ids of entities whose mentions all have a line",
            )
        case NoDatabase(path=path):
            return Problem(
                name=get_setting_name("database"),
                sent=format_value(str(path)),
                wrong=describe_error(error),
                accepted="a database that inventory_list has written",
            )
        case NoLocation() | NotSurveyed() | UnknownHome():
            return build_refusal("location", arguments, error, read_accepted(("location",), schema))
        case DatabaseLocation():
            return build_refusal("location", arguments, error, "a folder or file other than the database")
        case ClosedRules():
            return build_refusal("location", arguments, error, "it again after this server can open them")
        case GitRefused() | GitMissing():
            return build_refusal("location", arguments, error, "a folder that git can read")
        case NothingLeft():
            return Problem(
                name="lease_range",
                sent="refused",
                wrong=describe_error(error),
                accepted="it again when status counts a range that is not leased",
            )
        case UnknownRange():
            return build_refusal("range", arguments, error, read_accepted(("range",), schema))
        case LeaseEnded():
            return build_refusal(
                "range", arguments, error, "the R id of a lease that has not ended. Call lease_range for new work"
            )
        case FileChanged() | FileMissing():
            return build_refusal("range", arguments, error, "a range whose file on disk has the bytes that were read")
        case FileUnreadable():
            return build_refusal("range", arguments, error, "it again after this server can read the file")
        case MarkClosed():
            return build_refusal("range", arguments, error, "a range whose mark stage is not committed")
        case MarkOpen():
            return build_refusal("range", arguments, error, "a range whose mark stage is committed")
        case RangeDone():
            return build_refusal("range", arguments, error, "a range that is not done. Call lease_range for new work")
        case Undecided():
            return build_refusal("range", arguments, error, "commit again after every item of the range has a decision")
        case _:
            return None


def list_problems(error: Exception, arguments: dict[str, object], schema: JsonValue) -> list[Problem]:
    match error:
        case BadCall(__cause__=ValidationError() as cause):
            return [explain_validation_error(each, schema) for each in cause.errors()]
        case RuntimeError(__cause__=BadRuntimeSettings() as cause):
            return explain_settings(cause, get_setting_name)
        case RuntimeError(__cause__=Problems(problems=found)):
            return found
        case BadRuntimeSettings():
            return explain_settings(error, get_setting_name)
        case DecisionsRefused(failures=failures):
            sent = TypeAdapter(list[JsonValue]).validate_python(arguments.get("decisions"))
            return [explain_decision(index, sent[index], why, schema) for index, why in failures.items()]
        case MergeRefused(failures=failures):
            entities = TypeAdapter(list[str]).validate_python(arguments.get("entities"))
            return [explain_barred(f"entities[{index}]", entities[index], why) for index, why in failures.items()]
        case Refused(failures=failures):
            accepted = read_accepted(("directives",), schema)
            return [
                Problem(
                    name=f"directives[{index}]",
                    sent=format_value(sent),
                    wrong=describe_error(failures[sent]),
                    accepted=accepted,
                )
                for index, sent in enumerate(TypeAdapter(list[str]).validate_python(arguments.get("directives")))
                if sent in failures
            ]
        case _:
            return [found] if (found := explain_error(error, arguments, schema)) else []
