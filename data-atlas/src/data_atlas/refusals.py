from fastmcp.exceptions import ValidationError as BadCall
from pydantic import JsonValue, TypeAdapter, ValidationError
from pydantic_core import ErrorDetails

from data_atlas.accepted import describe_accepted
from data_atlas.chunks import FileChanged, FileMissing, LeaseEnded, RangeDone, UnknownRange
from data_atlas.committing import Undecided
from data_atlas.correcting import NothingToEdit, PathNamed
from data_atlas.database import ForeignDatabase, NoDatabase
from data_atlas.deciding import CreatedInCall, DecisionsRefused, MarkOpen, Refusal, Repeated, UnknownItem
from data_atlas.directives import Refused
from data_atlas.entities import BuiltIn, RemovedEntity
from data_atlas.git import GitMissing, GitRefused
from data_atlas.leasing import NothingLeft
from data_atlas.listing import DatabaseLocation, NoLocation
from data_atlas.log import UnknownEntity
from data_atlas.lookup import NoLine
from data_atlas.marking import MarkClosed
from data_atlas.marks import NoItem, NotCommitted, NotFinished
from data_atlas.merging import Barred, Inventoried, MergeRefused, SameEntity
from data_atlas.problems import Problem, format_value
from data_atlas.schema import compact_schema, find_schema_at
from data_atlas.settings import AtlasSettings, BadSettings, DatabaseSettings, get_variable_name
from data_atlas.tagging import NotSurveyed
from data_atlas.terms import Duplicate
from data_atlas.tools import read_first_sentence
from data_atlas.validation import explain_validation_error
from data_atlas.wording import describe_error


def describe_problem(kind: type[AtlasSettings], error: ErrorDetails) -> Problem:
    problem = explain_validation_error(
        error, compact_schema(TypeAdapter(JsonValue).validate_python(kind.model_json_schema()))
    )
    name = get_variable_name(problem.name)
    changes = {
        "name": name,
        "wrong": f"{name} is not set" if error["type"] == "missing" else problem.wrong,
        "accepted": kind.model_fields[problem.name].description or problem.accepted,
    }
    return problem.model_copy(update=changes)


def explain_settings(error: BadSettings) -> list[Problem]:
    return [describe_problem(error.kind, each) for each in error.errors]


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
        sent=format_value(arguments.get(name)) if name in arguments else "nothing",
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
            wrong, accepted = describe_error(why), "this decision in a call to resolve"
        case CreatedInCall():
            wrong, accepted = (
                describe_error(why),
                "one create for that entity in this call, then a match on the id from its reply in a later call; "
                "or a create whose label or description tells the new entity apart",
            )
        case UnknownEntity():
            wrong, accepted = (
                f"{why.args[0]} is not an entity in the database",
                "the id of an entity, such as a candidate",
            )
        case BuiltIn(entity=entity):
            wrong, accepted = (
                describe_error(why),
                f"an entity other than {entity}, which is a built-in class or property",
            )
        case RemovedEntity(entity=entity):
            wrong, accepted = (
                describe_error(why),
                f"an entity other than {entity}, such as a candidate from a new mark or lease",
            )
        case Duplicate(entity=entity):
            wrong, accepted = (
                describe_error(why),
                f'a match on {entity}, {{"match":{{"item":…,"entity":"{entity}"}}}}, '
                "or a create whose label or description tells the new entity apart",
            )
    return Problem(name=f"decisions[{index}]", sent=format_value(sent), wrong=wrong, accepted=accepted)


def explain_barred(name: str, sent: object, why: Barred | PathNamed) -> Problem:
    match why:
        case UnknownEntity():
            wrong, accepted = (
                f"{why.args[0]} is not an entity in the database",
                "the id of an entity, such as a result of search_entities",
            )
        case PathNamed():
            wrong, accepted = describe_error(why), "new aliases for this entity, or the id of another entity"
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
            accepted=f"this location after edit_entity gives {entity} another label or description, "
            "or a location without that path",
        )
    if "entities" in arguments:
        return Problem(
            name="entities",
            sent=format_value(arguments["entities"]),
            wrong=f"{terms}, which the merged entity would get",
            accepted=f"these entities after edit_entity gives {entity} another label or description",
        )
    sent = {name: arguments[name] for name in ("label", "description") if arguments.get(name) is not None}
    return Problem(
        name=" and ".join(sent),
        sent=", ".join(format_value(value) for value in sent.values()),
        wrong=describe_error(why),
        accepted=f"a label or description that tells the entity apart from {entity}, "
        f"or merge_entities with {entity} when the two are the same thing",
    )


def explain_error(error: Exception, arguments: dict[str, object], schema: JsonValue) -> Problem | None:
    match error:
        case ForeignDatabase(path=path):
            return Problem(
                name=get_variable_name("database"),
                sent=format_value(str(path)),
                wrong=describe_error(error),
                accepted=DatabaseSettings.model_fields["database"].description or "",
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
        case SameEntity():
            return build_refusal("entities", arguments, error, read_accepted(("entities",), schema))
        case UnknownEntity():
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
                name=get_variable_name("database"),
                sent=format_value(str(path)),
                wrong=describe_error(error),
                accepted="a database that inventory_list has written",
            )
        case NoLocation():
            return build_refusal("location", arguments, error, read_accepted(("location",), schema))
        case DatabaseLocation():
            return build_refusal("location", arguments, error, "a folder or file other than the database")
        case NotSurveyed():
            return build_refusal("location", arguments, error, read_accepted(("location",), schema))
        case GitRefused() | GitMissing():
            return build_refusal("location", arguments, error, "a folder that git can read")
        case NothingLeft():
            return Problem(
                name="lease_range",
                sent="a call",
                wrong=describe_error(error),
                accepted="a call while status counts a range not leased",
            )
        case UnknownRange():
            return build_refusal("range", arguments, error, read_accepted(("range",), schema))
        case LeaseEnded():
            return build_refusal(
                "range", arguments, error, "the R id of a lease that has not ended; lease_range gives new work"
            )
        case FileChanged() | FileMissing():
            return build_refusal("range", arguments, error, "a range whose file on disk has the bytes that were read")
        case MarkClosed():
            return build_refusal("range", arguments, error, "a range whose mark stage is not committed")
        case MarkOpen():
            return build_refusal("range", arguments, error, "a range whose mark stage is committed")
        case RangeDone():
            return build_refusal("range", arguments, error, "a range that is not done; lease_range gives new work")
        case Undecided():
            return build_refusal(
                "range", arguments, error, "a commit after resolve has a decision for every item of the range"
            )
        case _:
            return None


def list_problems(error: Exception, arguments: dict[str, object], schema: JsonValue) -> list[Problem]:
    match error:
        case BadCall(__cause__=ValidationError() as cause):
            return [explain_validation_error(each, schema) for each in cause.errors()]
        case BadSettings():
            return explain_settings(error)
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
