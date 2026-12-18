import json
from pathlib import Path

import mcp.types as mt
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.exceptions import ValidationError as BadCall
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter, ValidationError
from pydantic_core import ErrorDetails

from data_atlas.annotate import (
    BadFragment,
    FileChanged,
    FileMissing,
    Marked,
    NoDatabase,
    NothingLeft,
    NotJudged,
    NotListed,
    NotText,
    Pending,
    Refused,
    StaleVersion,
    Text,
    UnknownRange,
    Unmatched,
    Version,
    files,
    mark,
    read,
)
from data_atlas.entities import Found, lookup
from data_atlas.inventory import (
    AlreadySurveyed,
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
from data_atlas.store import BadSetting, EntityId, UnknownEntity, database_path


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


def child(branch: JsonValue, part: int | str) -> JsonValue:
    match branch, part:
        case {"items": items}, int():
            return items
        case {"properties": dict(properties)}, str() if part in properties:
            return properties[part]
        case _:
            return None


def step(schema: JsonValue, part: int | str, root: JsonValue) -> JsonValue:
    found = [each for branch in branches(schema, root) if (each := child(branch, part)) is not None]
    return found[0] if found else schema


def walked(schema: JsonValue, loc: tuple[int | str, ...]) -> JsonValue:
    here = schema
    for part in loc:
        here = step(here, part, schema)
    return resolve(here, schema)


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
        case {"properties": dict(properties)}:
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
    return Problem(name=located(loc), sent=sent, wrong=error["msg"], accepted=accepted)


def refusal(name: str, arguments: dict[str, object], wrong: Exception, accepted: str) -> Problem:
    return Problem(
        name=name,
        sent=shown(arguments.get(name)) if name in arguments else "nothing",
        wrong=str(wrong),
        accepted=accepted,
    )


def directive(name: str, fragment: str, why: BadFragment | Unmatched) -> Problem:
    match why:
        case BadFragment():
            accepted = "a text directive, text=[prefix-,]start[,end][,-suffix], with each term percent-encoded"
        case Unmatched():
            accepted = "a text directive that matches exactly one place in the range"
    return Problem(name=name, sent=shown(fragment), wrong=str(why), accepted=accepted)


def refused(error: Exception, arguments: dict[str, object]) -> Problem | None:
    match error:
        case BadSetting(value=value):
            return Problem(
                name="DATA_ATLAS_DATABASE",
                sent="nothing" if value is None else shown(value),
                wrong=str(error),
                accepted="the path of a Data Atlas database file, or of one that does not exist yet",
            )
        case UnknownEntity():
            return refusal("entities", arguments, error, "ids of entities in the database, such as Q12")
        case NoDatabase():
            return refusal("location", arguments, error, "a location that inventory_list has surveyed")
        case NoLocation():
            return refusal("location", arguments, error, "the path of an existing folder or file")
        case DatabaseLocation():
            return refusal("location", arguments, error, "a folder or file other than the database")
        case AlreadySurveyed():
            return refusal("location", arguments, error, "a location that is not surveyed yet")
        case NotSurveyed():
            return refusal("location", arguments, error, "a location that inventory_list has surveyed")
        case GitRefused():
            return refusal("location", arguments, error, "a folder that git can read")
        case NotListed():
            return refusal("path", arguments, error, "a path that annotate_files lists for this location")
        case NotText() | NotJudged():
            return refusal("path", arguments, error, "a path that annotate_files lists as ready")
        case FileChanged() | FileMissing():
            return refusal("path", arguments, error, "a file whose bytes on disk match the listing")
        case NothingLeft():
            return refusal("path", arguments, error, "a path with text that is neither marked nor held")
        case StaleVersion():
            return refusal("version", arguments, error, "the version that annotate_read returned for this path")
        case UnknownRange():
            return Problem(
                name="start, end",
                sent=shown([arguments.get("start"), arguments.get("end")]),
                wrong=str(error),
                accepted="the start and end of a range that annotate_read returned for this version",
            )
        case _:
            return None


def problems(error: Exception, arguments: dict[str, object], schema: JsonValue) -> list[Problem]:
    match error:
        case BadCall(__cause__=ValidationError() as cause):
            return [invalid(each, schema) for each in cause.errors()]
        case Refused(failures=failures):
            return [
                directive(f"fragments[{index}]", fragment, failures[fragment])
                for index, fragment in enumerate(TypeAdapter(list[str]).validate_python(arguments.get("fragments")))
                if fragment in failures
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


def lean(value: JsonValue) -> JsonValue:
    match value:
        case dict():
            return {key: kept for key, item in value.items() if (kept := lean(item)) not in (None, [], {}, False)}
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


def annotate_files(location: str) -> list[Pending]:
    return files(database_path(), Path(location))


def annotate_read(location: str, path: str) -> Text:
    return read(database_path(), Path(location), path)


def annotate_mark(location: str, path: str, version: Version, start: int, end: int, fragments: list[str]) -> Marked:
    return mark(database_path(), Path(location), path, version, start, end, fragments)


def get_entities(entities: list[EntityId]) -> list[Found]:
    return lookup(database_path(), entities)


def server() -> FastMCP:
    mcp = FastMCP("data-atlas", middleware=[Lean()])
    for tool in (inventory_list, inventory_tag, annotate_files, annotate_read, annotate_mark, get_entities):
        made = AtlasTool.from_function(tool, output_schema=None)
        made.parameters = TypeAdapter(dict[str, JsonValue]).validate_python(
            compact(TypeAdapter(JsonValue).validate_python(made.parameters))
        )
        mcp.add_tool(made)
    return mcp


def main() -> None:
    server().run(transport="stdio", show_banner=False)
