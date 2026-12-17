import json
from datetime import datetime
from pathlib import Path

import mcp.types as mt
from fastmcp import FastMCP
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import Tool, ToolResult
from pydantic import Field, JsonValue, TypeAdapter

from data_atlas import forms as forms_
from data_atlas.answer import Answer, topic_questions, unmatched
from data_atlas.answer import answer as answered
from data_atlas.asking import Asked, described
from data_atlas.find import Found
from data_atlas.find import find as found_things
from data_atlas.highlight import Next, decide, next_form
from data_atlas.inventory import Checked, Row, Tag, survey, tag
from data_atlas.questions import surface
from data_atlas.report import Report
from data_atlas.report import report as reported
from data_atlas.settings import Settings, change, load
from data_atlas.sources import Added, add_source, add_words, refuse_pattern
from data_atlas.sources import offer_sources as offered
from data_atlas.store import Workspace, export_document
from data_atlas.write import Written


def opened(workspace: str) -> Workspace:
    return Workspace(Path(workspace).expanduser())


def resolved(workspace: Workspace, file: Path) -> Path:
    match file.is_absolute(), workspace.root.resolve().parent / file:
        case False, Path() as near if near.is_file() or not file.is_file():
            return near
        case _:
            return file


def read_source(
    workspace: str, path: str, kind: str, identifier: str | None = None, when: datetime | None = None
) -> Added:
    """Read a file into the workspace. A relative path is read from the folder that holds the workspace. Set identifier to the path as the person names it. Set when to the file's own date, if it gives one. Returns its version id (`source`), state and text."""
    file = Path(path).expanduser()
    refuse_pattern(file)
    found = opened(workspace)
    return add_source(found, resolved(found, file), kind, identifier or path, when)


def read_words(
    workspace: str, words: str, who: str, when: datetime, name: str | None = None, kind: str = "user"
) -> Added:
    """Keep a person's words as a source, with who said them and when."""
    return add_words(opened(workspace), words, who, when, name, kind)


def offer_sources(workspace: str, identifiers: list[str], reason: str | None = None) -> list[str]:
    """Register sources the person offers or lists that you do not read now, with the reason if known. The read report lists them as skipped until they are read."""
    return offered(opened(workspace), identifiers, reason)


def record_meaning(workspace: str, forms: list[forms_.Meaning]) -> Written:
    """A term's definition, note, or code in a code list."""
    return forms_.recorded(opened(workspace), list(forms))


def record_thing(workspace: str, forms: list[forms_.Thing]) -> Written:
    """A catalog, dataset, service, table or field, and what holds it."""
    return forms_.recorded(opened(workspace), list(forms))


def record_link(workspace: str, forms: list[forms_.Link]) -> Written:
    """How things connect: derived, read_by, made_by, same, close, about."""
    return forms_.recorded(opened(workspace), list(forms))


def comment(workspace: str, forms: list[forms_.Comment]) -> Written:
    """A question, a person's dispute, reply, or withdrawal of a statement."""
    return forms_.recorded(opened(workspace), list(forms))


def ask(
    workspace: str, subject: str, view: str, as_of: datetime | None = None, policy: list[str] | None = None
) -> Answer:
    """Answer a question about a subject through one view, with each value's sources and what is missing."""
    return answered(opened(workspace), subject, view, as_of=as_of, policy=policy)


def find(workspace: str, name: str) -> Found:
    """Find stored things by name or table.field, with their ids and the current statements about each, with statement ids and quotes. Use it to refer to a stored thing or to withdraw a statement."""
    return found_things(opened(workspace), name)


def report(workspace: str, view: str, as_of: datetime | None = None) -> Report:
    """Report on the whole workspace through one view, such as missing, failures or withdrawn."""
    return reported(opened(workspace), view, as_of=as_of)


def questions(workspace: str) -> list[Asked]:
    """List the open questions, grouped by what they are about, with each question's kind, ask and competing values."""
    found = opened(workspace)
    topic_questions(found)
    return described(found, surface(found, asked=True))


class Shown(Settings):
    unmatched_people: list[str] = Field(default_factory=list)
    unmatched_topics: list[str] = Field(default_factory=list)


def settings(workspace: str, key: str | None = None, value: JsonValue = None) -> Shown:
    """Read the workspace settings, or change one setting when key is given. Authority people and topics that match nothing in the atlas are listed as unmatched."""
    found = opened(workspace)
    current = load(found) if key is None else change(found, key, value)
    people, topics = unmatched(found, current.authority)
    return Shown(**current.model_dump(), unmatched_people=people, unmatched_topics=topics)


def export(workspace: str) -> dict[str, JsonValue]:
    """Export the whole workspace as one JSON-LD document. Keys with no value are left out."""
    return export_document(opened(workspace)).model_dump(mode="json", by_alias=True, exclude_none=True)


def lean(value: JsonValue) -> JsonValue:
    match value:
        case dict():
            return {key: kept for key, item in value.items() if (kept := lean(item)) not in (None, [], {}, False)}
        case list():
            return [lean(item) for item in value]
        case _:
            return value


def brief(group: JsonValue, view: JsonValue) -> list[JsonValue]:
    match group, view:
        case _, "derivation" | "impact":
            return []
        case dict(), _:
            return [{key: item for key, item in group.items() if key != "text"}]
        case _:
            return [group]


def joined(rows: list[JsonValue]) -> list[JsonValue]:
    plain = [row for row in rows if isinstance(row, dict) and row.keys() <= {"state", "what", "why"}]
    keys = [(row.get("state"), row.get("why")) for row in plain]
    shared = {key for key in keys if keys.count(key) > 1}
    seen: set[tuple[JsonValue, JsonValue]] = set()
    found: list[JsonValue] = []
    for row in rows:
        match row:
            case dict() if row in plain and (key := (row.get("state"), row.get("why"))) in shared:
                if key not in seen:
                    seen.add(key)
                    found.append(
                        lean(
                            {
                                "state": key[0],
                                "why": key[1],
                                "what": [
                                    other.get("what")
                                    for other in plain
                                    if (other.get("state"), other.get("why")) == key
                                ],
                            }
                        )
                    )
            case _:
                found.append(row)
    return found


def shaped(name: str, data: JsonValue) -> JsonValue:
    match name, data:
        case "ask", {"groups": list() as groups, **rest}:
            return lean({**rest, "groups": [kept for group in groups for kept in brief(group, rest.get("view"))]})
        case "report", {"rows": list() as rows, **rest}:
            return {key: item for key, item in {**rest, "rows": joined(rows)}.items() if key != "text"}
        case _:
            return data


def leaned(name: str, result: ToolResult) -> ToolResult:
    match result.content:
        case [mt.TextContent(text=text)] if not result.is_error:
            match shaped(name, lean(TypeAdapter(JsonValue).validate_json(text))):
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
        return leaned(context.message.name, await call_next(context))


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


def inventory_list(workspace: str, location: str) -> list[Row]:
    return survey(Path(workspace).expanduser(), Path(location))


def inventory_tag(workspace: str, location: str, tags: list[Tag]) -> Checked:
    return tag(Path(workspace).expanduser(), Path(location), tags)


def highlight_next(workspace: str, location: str) -> Next:
    return next_form(Path(workspace).expanduser(), Path(location))


def highlight_kind(workspace: str, location: str, entry: str, kind: str) -> Next:
    return decide(Path(workspace).expanduser(), Path(location), entry, kind)


def server() -> FastMCP:
    mcp = FastMCP("data-atlas", middleware=[Lean()])
    for tool in (
        read_source,
        read_words,
        offer_sources,
        record_meaning,
        record_thing,
        record_link,
        comment,
        ask,
        find,
        report,
        questions,
        settings,
        export,
        inventory_list,
        inventory_tag,
        highlight_next,
        highlight_kind,
    ):
        made = Tool.from_function(tool, output_schema=None)
        made.parameters = TypeAdapter(dict[str, JsonValue]).validate_python(
            compact(TypeAdapter(JsonValue).validate_python(made.parameters))
        )
        mcp.add_tool(made)
    return mcp


def main() -> None:
    server().run(transport="stdio", show_banner=False)
