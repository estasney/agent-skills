import json
from pathlib import Path
from typing import Annotated

import mcp.types as mt
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.exceptions import ValidationError as BadCall
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, ValidationError
from pydantic_core import ErrorDetails

from data_atlas.directives import BadDirective, Blank, Refused, Unmatched
from data_atlas.entities import (
    Barred,
    Found,
    Mentioned,
    MergeRefused,
    NoLine,
    NothingToEdit,
    SameEntity,
    edit,
    lookup,
    mentions,
    merge,
)
from data_atlas.entities import search as find
from data_atlas.inventory import (
    Checked,
    DatabaseLocation,
    GitRefused,
    NoLocation,
    NotSurveyed,
    Row,
    Tag,
    survey,
    tag,
)
from data_atlas.ranges import (
    Committed,
    Counts,
    CreatedInCall,
    Decided,
    Decision,
    DecisionsRefused,
    FileChanged,
    FileMissing,
    Item,
    Leased,
    LeaseEnded,
    MarkClosed,
    MarkOpen,
    NoItem,
    NotCommitted,
    NotFinished,
    NothingLeft,
    RangeDone,
    RangeId,
    Refusal,
    Repeated,
    Resolved,
    Undecided,
    UnknownItem,
    UnknownRange,
    commit,
    lease_range,
    mark,
    revise,
    status,
)
from data_atlas.ranges import resolve as resolve_range
from data_atlas.store import (
    BadLimit,
    BadSetting,
    BuiltIn,
    Duplicate,
    EntityId,
    Hit,
    Inventoried,
    ItemId,
    NoDatabase,
    PathNamed,
    RemovedEntity,
    Text,
    UnknownEntity,
    database_path,
)


class Problem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    sent: str
    wrong: str
    accepted: str


def counted(problems: int) -> str:
    match problems:
        case 1:
            return "1 problem"
        case _:
            return f"{problems} problems"


class Problems(Exception):
    def __init__(self, problems: list[Problem]) -> None:
        self.problems = problems
        super().__init__(
            "\n".join(
                [
                    f"Refused; nothing changed. {counted(len(problems))}, one per line:",
                    *(
                        f"- {each.name}: sent {each.sent}. Problem: {each.wrong}. Accepted: {each.accepted}."
                        for each in problems
                    ),
                ]
            )
        )


def shown(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 120 else f"{text[:119]}…"


def segment(part: int | str) -> str:
    match part:
        case int():
            return f"[{part}]"
        case str():
            return f".{part}"


def located(loc: tuple[int | str, ...]) -> str:
    return "".join(segment(part) for part in loc).lstrip(".") or "arguments"


def resolve(schema: JsonValue, root: JsonValue) -> JsonValue:
    match schema, root:
        case {"$ref": str(ref)}, {"$defs": dict(defs)}:
            return resolve(defs.get(ref.rsplit("/", 1)[-1], {}), root)
        case _:
            return schema


def branches(schema: JsonValue, root: JsonValue) -> list[JsonValue]:
    match resolve(schema, root):
        case {"anyOf": list(options)} | {"oneOf": list(options)}:
            return [branch for option in options for branch in branches(option, root)]
        case other:
            return [other]


def tagged(schema: JsonValue, tag: int | str, root: JsonValue) -> JsonValue:
    match resolve(schema, root):
        case {"oneOf": list(options)}:
            return next(
                (each for each in options if each == {"$ref": f"#/$defs/{tag}"}),
                None,
            )
        case _:
            return None


def child(branch: JsonValue, part: int | str) -> JsonValue:
    match branch, part:
        case {"items": items}, int():
            return items
        case {"properties": dict(properties)}, str() if part in properties:
            return properties[part]
        case _:
            return None


def step(schema: JsonValue, part: int | str, root: JsonValue) -> JsonValue:
    if (branch := tagged(schema, part, root)) is not None:
        return branch
    found = [each for branch in branches(schema, root) if (each := child(branch, part)) is not None]
    return found[0] if found else schema


def walked(schema: JsonValue, loc: tuple[int | str, ...]) -> JsonValue:
    here = schema
    for part in loc:
        here = step(here, part, schema)
    return resolve(here, schema)


def untagged(schema: JsonValue, loc: tuple[int | str, ...]) -> tuple[int | str, ...]:
    return tuple(part for index, part in enumerate(loc) if tagged(walked(schema, loc[:index]), part, schema) is None)


def bounds(schema: dict[str, JsonValue], unit: str) -> list[str]:
    return [
        f"{word} {schema[key]}{unit}"
        for key, word in (
            ("minimum", "at least"),
            ("exclusiveMinimum", "above"),
            ("maximum", "at most"),
            ("exclusiveMaximum", "below"),
            ("minLength", "at least"),
            ("maxLength", "at most"),
            ("minItems", "at least"),
            ("maxItems", "at most"),
        )
        if key in schema
    ]


def described(schema: JsonValue, root: JsonValue) -> str:
    match resolve(schema, root):
        case {"anyOf": list(options)} | {"oneOf": list(options)}:
            return " or ".join(described(option, root) for option in options)
        case {"enum": list(values)}:
            return "one of " + ", ".join(shown(value) for value in values)
        case {"const": value}:
            return f"exactly {shown(value)}"
        case {"type": "string", **rest}:
            return ", ".join(
                [
                    "a string",
                    *([f"matching {rest['pattern']}"] if "pattern" in rest else []),
                    *bounds(rest, " characters"),
                ]
            )
        case {"type": "integer" | "number" as kind, **rest}:
            return ", ".join(["an integer" if kind == "integer" else "a number", *bounds(rest, "")])
        case {"type": "boolean"}:
            return "true or false"
        case {"type": "null"}:
            return "null"
        case {"type": "array", **rest}:
            return ", ".join([f"a list of {described(rest.get('items', {}), root)}", *bounds(rest, " items")])
        case {"properties": dict(properties), **rest}:
            match rest.get("required"):
                case list(needed):
                    pass
                case _:
                    needed = []
            return "an object with " + ", ".join(
                f"{key} ({'required' if key in needed else 'optional'})" for key in properties
            )
        case _:
            return "any value"


def field_names(schema: JsonValue) -> str:
    match schema:
        case {"properties": dict(properties)} if properties:
            return "only " + ", ".join(properties)
        case _:
            return "no fields"


def invalid(error: ErrorDetails, schema: JsonValue) -> Problem:
    loc = tuple(error["loc"])
    match error["type"]:
        case "missing" | "missing_argument" | "missing_keyword_only_argument" | "missing_positional_only_argument":
            sent, accepted = "nothing", described(walked(schema, loc), schema)
        case "extra_forbidden" | "unexpected_keyword_argument" | "unexpected_positional_argument":
            sent, accepted = shown(error["input"]), field_names(walked(schema, loc[:-1]))
        case _:
            sent, accepted = shown(error["input"]), described(walked(schema, loc), schema)
    return Problem(name=located(untagged(schema, loc)), sent=sent, wrong=error["msg"], accepted=accepted)


def refusal(name: str, arguments: dict[str, object], wrong: Exception, accepted: str) -> Problem:
    return Problem(
        name=name,
        sent=shown(arguments.get(name)) if name in arguments else "nothing",
        wrong=str(wrong),
        accepted=accepted,
    )


def directive(name: str, sent: str, why: BadDirective | Unmatched | Blank) -> Problem:
    match why:
        case BadDirective():
            accepted = "a text directive, text=[prefix-,]start[,end][,-suffix], with each term percent-encoded"
        case Unmatched():
            accepted = "a text directive that matches exactly one place in the range"
        case Blank():
            accepted = "a text directive whose text begins and ends with a character that is not white space"
    return Problem(name=name, sent=shown(sent), wrong=str(why), accepted=accepted)


def decision(name: str, sent: object, why: Refusal) -> Problem:
    match why:
        case UnknownItem():
            wrong, accepted = str(why), "an M id of an item of this range, as lease_range or mark gave it"
        case NoItem() | NotCommitted():
            wrong, accepted = str(why), "an M id of an item of a finished range"
        case NotFinished():
            wrong, accepted = str(why), "an M id of an item of a finished range, or this decision in a call to resolve"
        case Repeated():
            wrong, accepted = str(why), "one decision per item in a call"
        case CreatedInCall():
            wrong, accepted = (
                str(why),
                "one create for that entity in this call, then a match on the id from its reply in a later call; "
                "or a create whose label or description tells the new entity apart",
            )
        case UnknownEntity():
            wrong, accepted = (
                f"{why.args[0]} is not an entity in the database",
                "the id of an entity, such as a candidate",
            )
        case BuiltIn(entity=entity):
            wrong, accepted = str(why), f"an entity other than {entity}, which is a built-in class or property"
        case RemovedEntity(entity=entity):
            wrong, accepted = str(why), f"an entity other than {entity}, such as a candidate from a new mark or lease"
        case Duplicate(entity=entity):
            wrong, accepted = (
                str(why),
                f'a match on {entity}, {{"match":{{"item":…,"entity":"{entity}"}}}}, '
                "or a create whose label or description tells the new entity apart",
            )
    return Problem(name=name, sent=shown(sent), wrong=wrong, accepted=accepted)


def barred(name: str, sent: object, why: Barred | PathNamed) -> Problem:
    match why:
        case UnknownEntity():
            wrong, accepted = (
                f"{why.args[0]} is not an entity in the database",
                "the id of an entity, such as a result of search_entities",
            )
        case PathNamed():
            wrong, accepted = str(why), "new aliases for this entity, or the id of another entity"
        case Inventoried():
            wrong, accepted = (
                str(why),
                "the id of an entity that is not a file or directory in the inventory",
            )
        case BuiltIn() | RemovedEntity():
            wrong, accepted = str(why), "the id of an entity that is not built-in or removed"
    return Problem(name=name, sent=shown(sent), wrong=wrong, accepted=accepted)


def duplicate(arguments: dict[str, object], why: Duplicate) -> Problem:
    entity = why.entity
    terms = f"{entity} already has the label {shown(why.label)} and the description {shown(why.description)}"
    if "location" in arguments:
        return Problem(
            name="location",
            sent=shown(arguments["location"]),
            wrong=f"{terms}, which the inventory gives to that path",
            accepted=f"this location after edit_entity gives {entity} another label or description, "
            "or a location without that path",
        )
    if "entities" in arguments:
        return Problem(
            name="entities",
            sent=shown(arguments["entities"]),
            wrong=f"{terms}, which the merged entity would get",
            accepted=f"these entities after edit_entity gives {entity} another label or description",
        )
    sent = {name: arguments[name] for name in ("label", "description") if arguments.get(name) is not None}
    return Problem(
        name=" and ".join(sent),
        sent=", ".join(shown(value) for value in sent.values()),
        wrong=str(why),
        accepted=f"a label or description that tells the entity apart from {entity}, "
        f"or merge_entities with {entity} when the two are the same thing",
    )


def refused(error: Exception, arguments: dict[str, object]) -> Problem | None:
    match error:
        case BadSetting(value=value):
            return Problem(
                name="DATA_ATLAS_DATABASE",
                sent="nothing" if value is None else shown(value),
                wrong=str(error),
                accepted="the path of a Data Atlas database file, or of one that does not exist yet",
            )
        case UnknownEntity() | BuiltIn() | RemovedEntity() | PathNamed() if "entity" in arguments:
            return barred("entity", arguments["entity"], error)
        case Duplicate():
            return duplicate(arguments, error)
        case NothingToEdit():
            return Problem(
                name="arguments",
                sent=shown(arguments),
                wrong=str(error),
                accepted="at least one of label, description and aliases",
            )
        case SameEntity():
            return refusal("entities", arguments, error, "ids of two different entities")
        case UnknownEntity():
            return refusal("entities", arguments, error, "ids of entities in the database, such as Q12")
        case NoLine():
            return refusal(
                "entities",
                arguments,
                error,
                "ids of entities whose mentions all have a line",
            )
        case NoDatabase(path=path):
            return Problem(
                name="DATA_ATLAS_DATABASE",
                sent=shown(str(path)),
                wrong=str(error),
                accepted="a database that inventory_list has written",
            )
        case BadLimit(name=name, value=value, accepted=accepted):
            return Problem(name=name, sent=shown(value), wrong=str(error), accepted=accepted)
        case NoLocation():
            return refusal("location", arguments, error, "the path of an existing folder or file")
        case DatabaseLocation():
            return refusal("location", arguments, error, "a folder or file other than the database")
        case NotSurveyed():
            return refusal("location", arguments, error, "a location that inventory_list has surveyed")
        case GitRefused():
            return refusal("location", arguments, error, "a folder that git can read")
        case NothingLeft():
            return Problem(
                name="lease_range",
                sent="a call",
                wrong=str(error),
                accepted="a call while status counts a range not leased",
            )
        case UnknownRange():
            return refusal("range", arguments, error, "an R id that lease_range returned")
        case LeaseEnded():
            return refusal(
                "range", arguments, error, "the R id of a lease that has not ended; lease_range gives new work"
            )
        case FileChanged() | FileMissing():
            return refusal("range", arguments, error, "a range whose file on disk has the bytes that were read")
        case MarkClosed():
            return refusal("range", arguments, error, "a range whose mark stage is not committed")
        case MarkOpen():
            return refusal("range", arguments, error, "a range whose mark stage is committed")
        case RangeDone():
            return refusal("range", arguments, error, "a range that is not done; lease_range gives new work")
        case Undecided():
            return refusal(
                "range", arguments, error, "a commit after resolve has a decision for every item of the range"
            )
        case _:
            return None


def problems(error: Exception, arguments: dict[str, object], schema: JsonValue) -> list[Problem]:
    match error:
        case BadCall(__cause__=ValidationError() as cause):
            return [invalid(each, schema) for each in cause.errors()]
        case DecisionsRefused(failures=failures):
            sent = TypeAdapter(list[JsonValue]).validate_python(arguments.get("decisions"))
            return [decision(f"decisions[{index}]", sent[index], why) for index, why in failures.items()]
        case MergeRefused(failures=failures):
            entities = TypeAdapter(list[str]).validate_python(arguments.get("entities"))
            return [barred(f"entities[{index}]", entities[index], why) for index, why in failures.items()]
        case Refused(failures=failures):
            return [
                directive(f"directives[{index}]", sent, failures[sent])
                for index, sent in enumerate(TypeAdapter(list[str]).validate_python(arguments.get("directives")))
                if sent in failures
            ]
        case _:
            return [found] if (found := refused(error, arguments)) else []


class AtlasTool(FunctionTool):
    async def run(self, arguments: dict[str, object]) -> ToolResult:
        try:
            return await super().run(arguments)
        except Exception as error:
            match problems(error, arguments, self.parameters):
                case []:
                    raise
                case found:
                    raise ToolError(str(Problems(found))) from error


def dropped(value: JsonValue) -> bool:
    match value:
        case None | False:
            return True
        case dict() | list():
            return not value
        case _:
            return False


def lean(value: JsonValue) -> JsonValue:
    match value:
        case dict():
            return {key: kept for key, item in value.items() if not dropped(kept := lean(item))}
        case list():
            return [lean(item) for item in value]
        case _:
            return value


def leaned(result: ToolResult) -> ToolResult:
    match result.content:
        case [mt.TextContent(text=text)] if not result.is_error:
            match lean(TypeAdapter(JsonValue).validate_json(text)):
                case dict() as found:
                    data = found
                case other:
                    data = {"result": other}
            return ToolResult(
                content=json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                structured_content=data,
                meta=result.meta,
                is_error=result.is_error,
            )
        case _:
            return result


class Lean(Middleware):
    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        return leaned(await call_next(context))


def compact(schema: JsonValue) -> JsonValue:
    match schema:
        case {"anyOf": [dict() as one, {"type": "null"}]}:
            rest = {key: value for key, value in schema.items() if key not in ("anyOf", "default", "title")}
            return compact({**one, **rest})
        case dict():
            return {
                key: compact(value)
                for key, value in schema.items()
                if key != "title" and not (key == "default" and value in (None, [], False))
            }
        case list():
            return [compact(value) for value in schema]
        case _:
            return schema


def inventory_list(location: str) -> list[Row]:
    return survey(database_path(), Path(location))


def inventory_tag(location: str, tags: list[Tag]) -> Checked:
    return tag(database_path(), Path(location), tags)


def atlas_lease_range() -> Leased:
    return lease_range(database_path())


def atlas_mark(range: RangeId, directives: list[str]) -> list[Item]:
    return mark(database_path(), range, directives)


def atlas_commit(range: RangeId) -> Committed:
    return commit(database_path(), range)


def atlas_resolve(range: RangeId, decisions: list[Decision]) -> Resolved:
    return resolve_range(database_path(), range, decisions)


def atlas_revise(decisions: list[Decision]) -> list[Decided]:
    return revise(database_path(), decisions)


def atlas_status() -> Counts:
    return status(database_path())


def get_entities(entities: list[EntityId]) -> list[Found]:
    return lookup(database_path(), entities)


def search_entities(search: Text) -> list[Hit]:
    return find(database_path(), search)


def get_mentions(entities: list[EntityId]) -> list[Mentioned]:
    return mentions(database_path(), entities)


def merge_entities(entities: Annotated[list[ItemId], Field(min_length=2, max_length=2)]) -> Found:
    return merge(database_path(), entities)


def edit_entity(
    entity: ItemId, label: Text | None = None, description: Text | None = None, aliases: list[Text] | None = None
) -> Found:
    return edit(database_path(), entity, label, description, aliases)


def server() -> FastMCP:
    mcp = FastMCP("data-atlas", middleware=[Lean()])
    for name, tool in (
        ("inventory_list", inventory_list),
        ("inventory_tag", inventory_tag),
        ("lease_range", atlas_lease_range),
        ("mark", atlas_mark),
        ("resolve", atlas_resolve),
        ("commit", atlas_commit),
        ("revise", atlas_revise),
        ("status", atlas_status),
        ("get_entities", get_entities),
        ("search_entities", search_entities),
        ("get_mentions", get_mentions),
        ("merge_entities", merge_entities),
        ("edit_entity", edit_entity),
    ):
        made = AtlasTool.from_function(tool, name=name, output_schema=None)
        made.parameters = TypeAdapter(dict[str, JsonValue]).validate_python(
            compact(TypeAdapter(JsonValue).validate_python(made.parameters))
        )
        mcp.add_tool(made)
    return mcp


def main() -> None:
    server().run(transport="stdio", show_banner=False)
