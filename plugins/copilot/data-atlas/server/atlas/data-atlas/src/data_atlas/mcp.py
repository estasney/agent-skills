import json
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import mcp.types as mt
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.exceptions import ValidationError as BadCall
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import Field, JsonValue, TypeAdapter, ValidationError

from data_atlas.directives import Refused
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
from data_atlas.problems import Problem, Problems, compact, described, invalid, shown, walked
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
from data_atlas.settings import (
    BadSettings,
    DatabaseSettings,
    RangeSearchSettings,
    StoredRangeSettings,
    StoredSearchSettings,
    get_variable_name,
    load_settings,
)
from data_atlas.store import (
    BuiltIn,
    Duplicate,
    EntityId,
    ForeignDatabase,
    Hit,
    Inventoried,
    ItemId,
    NoDatabase,
    PathNamed,
    RemovedEntity,
    Text,
    UnknownEntity,
)
from data_atlas.tools import ToolText, describe_parameters, read_first_sentence, read_tool_texts


def read_accepted(loc: tuple[int | str, ...], schema: JsonValue) -> str:
    match walked(schema, loc):
        case {"description": str(text)}:
            return read_first_sentence(text)
        case other:
            return described(other, schema)


def read_choice(decision: JsonValue) -> str:
    match decision:
        case {"match": _}:
            return "match"
        case _:
            return "create"


def build_refusal(name: str, arguments: dict[str, object], wrong: Exception, accepted: str) -> Problem:
    return Problem(
        name=name,
        sent=shown(arguments.get(name)) if name in arguments else "nothing",
        wrong=str(wrong),
        accepted=accepted,
    )


def explain_decision(index: int, sent: JsonValue, why: Refusal, schema: JsonValue) -> Problem:
    match why:
        case UnknownItem() | NoItem() | NotCommitted():
            wrong, accepted = str(why), read_accepted(("decisions", index, read_choice(sent), "item"), schema)
        case Repeated():
            wrong, accepted = str(why), read_accepted(("decisions",), schema)
        case NotFinished():
            wrong, accepted = str(why), "this decision in a call to resolve"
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
    return Problem(name=f"decisions[{index}]", sent=shown(sent), wrong=wrong, accepted=accepted)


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


def explain_error(error: Exception, arguments: dict[str, object], schema: JsonValue) -> Problem | None:
    match error:
        case ForeignDatabase(path=path):
            return Problem(
                name=get_variable_name("database"),
                sent=shown(str(path)),
                wrong=str(error),
                accepted=DatabaseSettings.model_fields["database"].description or "",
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
                sent=shown(str(path)),
                wrong=str(error),
                accepted="a database that inventory_list has written",
            )
        case NoLocation():
            return build_refusal("location", arguments, error, read_accepted(("location",), schema))
        case DatabaseLocation():
            return build_refusal("location", arguments, error, "a folder or file other than the database")
        case NotSurveyed():
            return build_refusal("location", arguments, error, read_accepted(("location",), schema))
        case GitRefused():
            return build_refusal("location", arguments, error, "a folder that git can read")
        case NothingLeft():
            return Problem(
                name="lease_range",
                sent="a call",
                wrong=str(error),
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
            return [invalid(each, schema) for each in cause.errors()]
        case BadSettings(problems=found):
            return found
        case DecisionsRefused(failures=failures):
            sent = TypeAdapter(list[JsonValue]).validate_python(arguments.get("decisions"))
            return [explain_decision(index, sent[index], why, schema) for index, why in failures.items()]
        case MergeRefused(failures=failures):
            entities = TypeAdapter(list[str]).validate_python(arguments.get("entities"))
            return [barred(f"entities[{index}]", entities[index], why) for index, why in failures.items()]
        case Refused(failures=failures):
            accepted = read_accepted(("directives",), schema)
            return [
                Problem(name=f"directives[{index}]", sent=shown(sent), wrong=str(failures[sent]), accepted=accepted)
                for index, sent in enumerate(TypeAdapter(list[str]).validate_python(arguments.get("directives")))
                if sent in failures
            ]
        case _:
            return [found] if (found := explain_error(error, arguments, schema)) else []


class AtlasTool(FunctionTool):
    async def run(self, arguments: dict[str, object]) -> ToolResult:
        try:
            return await super().run(arguments)
        except Exception as error:
            match list_problems(error, arguments, self.parameters):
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


def inventory_list(location: str) -> list[Row]:
    return survey(load_settings(DatabaseSettings), Path(location))


def inventory_tag(location: str, tags: list[Tag]) -> Checked:
    return tag(load_settings(DatabaseSettings), Path(location), tags)


def atlas_lease_range() -> Leased:
    return lease_range(load_settings(RangeSearchSettings))


def atlas_mark(range: RangeId, directives: list[str]) -> list[Item]:
    return mark(load_settings(RangeSearchSettings), range, directives)


def atlas_commit(range: RangeId) -> Committed:
    return commit(load_settings(StoredRangeSettings), range)


def atlas_resolve(range: RangeId, decisions: list[Decision]) -> Resolved:
    return resolve_range(load_settings(StoredRangeSettings), range, decisions)


def atlas_revise(decisions: list[Decision]) -> list[Decided]:
    return revise(load_settings(DatabaseSettings), decisions)


def atlas_status() -> Counts:
    return status(load_settings(StoredRangeSettings))


def get_entities(entities: list[EntityId]) -> list[Found]:
    return lookup(load_settings(DatabaseSettings), entities)


def search_entities(search: Text) -> list[Hit]:
    return find(load_settings(StoredSearchSettings), search)


def get_mentions(entities: list[EntityId]) -> list[Mentioned]:
    return mentions(load_settings(DatabaseSettings), entities)


def merge_entities(entities: Annotated[list[ItemId], Field(min_length=2, max_length=2)]) -> Found:
    return merge(load_settings(DatabaseSettings), entities)


def edit_entity(
    entity: ItemId, label: Text | None = None, description: Text | None = None, aliases: list[Text] | None = None
) -> Found:
    return edit(load_settings(DatabaseSettings), entity, label, description, aliases)


def build_tool(name: str, function: Callable[..., object], text: ToolText) -> FunctionTool:
    made = AtlasTool.from_function(function, name=name, description=text.description, output_schema=None)
    schema = compact(TypeAdapter(JsonValue).validate_python(made.parameters))
    return made.model_copy(update={"parameters": describe_parameters(schema, text.parameters)})


def build_server() -> FastMCP:
    mcp = FastMCP("data-atlas", middleware=[Lean()])
    texts = read_tool_texts()
    for name, function in (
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
        mcp.add_tool(build_tool(name, function, texts.find_tool(name)))
    return mcp


def main() -> None:
    build_server().run(transport="stdio", show_banner=False)
