import difflib
import json
from collections.abc import Callable, Iterable
from textwrap import shorten
from typing import get_args, get_origin

from fastmcp.tools import ToolResult
from fastmcp.tools.function_tool import FunctionTool
from mcp.types import TextContent
from pydantic import BaseModel, TypeAdapter, ValidationError


def row_model(return_type: object) -> type[BaseModel]:
    if get_origin(return_type) is list:
        (item,) = get_args(return_type)
        if isinstance(item, type) and issubclass(item, BaseModel):
            return item
    raise TypeError(f"table_tool requires a list[BaseModel] return annotation, got {return_type!r}")


def check_lines(return_type: object) -> None:
    if return_type != list[str]:
        raise TypeError(f"lines_tool requires a list[str] return annotation, got {return_type!r}")


def record_model(return_type: object) -> type[BaseModel]:
    if isinstance(return_type, type) and issubclass(return_type, BaseModel):
        return return_type
    raise TypeError(f"record_tool requires a BaseModel return annotation, got {return_type!r}")


def render_cell(value: object) -> str:
    match value:
        case None:
            return "-"
        case dict() | list():
            return json.dumps(value, separators=(",", ":"))
        case _:
            return str(value)


def render_table(model: type[BaseModel], rows: Iterable[BaseModel], max_width: int = 60) -> str:
    """Columns padded to their widest cell, two spaces apart, like ``docker ps``. Cells wider than max_width are cut."""
    columns = list(model.model_json_schema(mode="serialization")["properties"])
    grid = [columns]
    for row in rows:
        dumped = row.model_dump(mode="json")
        grid.append([shorten(render_cell(dumped[column]), width=max_width, placeholder=" …") for column in columns])
    widths = [max(len(line[index]) for line in grid) for index in range(len(columns))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(line, widths, strict=True)).rstrip() for line in grid
    )


def indent(text: str) -> str:
    return "\n".join(f"  {line}" if line else line for line in text.splitlines())


def render_records(records: Iterable[BaseModel]) -> str:
    return "\n\n".join(render_record(record) for record in records)


def render_record(record: BaseModel) -> str:
    """One ``field: value`` line per field. Nested models and multi-line text go indented under the field name."""
    lines: list[str] = []
    dumped = record.model_dump(mode="json")
    for field in dumped:
        match getattr(record, field):
            case [BaseModel(), *_] as models:
                lines.append(f"{field}:")
                lines.append(indent(render_records(models)))
            case BaseModel() as model:
                lines.append(f"{field}:")
                lines.append(indent(render_record(model)))
            case str() as text if "\n" in text:
                lines.append(f"{field}:")
                lines.append(indent(text))
            case _:
                lines.append(f"{field}: {render_cell(dumped[field])}")
    return "\n".join(lines)


class TextTool(FunctionTool):
    """Sends the validated result as text content only, without declaring an output schema."""

    def render(self, value: object) -> str:
        raise NotImplementedError

    def convert_result(self, raw_value: object) -> ToolResult:
        return ToolResult(content=self.render(raw_value))


class TableTool(TextTool):
    def render(self, value: object) -> str:
        return render_table(row_model(self.return_type), TypeAdapter(list[BaseModel]).validate_python(value))


class LinesTool(TextTool):
    def render(self, value: object) -> str:
        return "\n".join(TypeAdapter(list[str]).validate_python(value))


class RecordTool(TextTool):
    def render(self, value: object) -> str:
        return render_record(TypeAdapter(BaseModel).validate_python(value))


class RecordsTool(TextTool):
    def render(self, value: object) -> str:
        return "\n\n".join(render_record(record) for record in TypeAdapter(list[BaseModel]).validate_python(value))


class LenientTool(FunctionTool):
    """
    A tool of a worker. An argument that the tool does not take is not a refusal: the tool runs without it, and the
    first text of its result ends with a note for each such argument. The note names the argument that the tool
    takes in its place when one is missing and its name is close. A list or a mapping sent as a JSON string is read
    as the list or the mapping.
    """

    def parameter_types(self) -> dict[str, object]:
        """The JSON schema type of each argument that the tool takes, by name."""
        properties = TypeAdapter(dict[str, dict[str, object]]).validate_python(self.parameters.get("properties", {}))
        return {name: schema.get("type") for name, schema in properties.items()}

    def decoded(self, name: str, value: object) -> object:
        """The value, or the list or mapping that a JSON string holds where the argument takes one."""
        match self.parameter_types().get(name), value:
            case ("array" | "object") as kind, str() as text:
                adapter = TypeAdapter[object](list[object] if kind == "array" else dict[str, object])
                try:
                    return adapter.validate_json(text)
                except ValidationError:
                    return value
            case _:
                return value

    def ignored_note(self, name: str, missing: list[str]) -> str:
        """The note on an argument that the tool does not take."""
        match difflib.get_close_matches(name, missing, n=1):
            case [known]:
                return f"note: {name} is not an argument of {self.name}, so it was ignored: use {known}."
            case _:
                return f"note: {name} is not an argument of {self.name}, so it was ignored."

    async def run(self, arguments: dict[str, object]) -> ToolResult:
        taken = self.parameter_types()
        missing = [
            name
            for name in TypeAdapter(list[str]).validate_python(self.parameters.get("required", []))
            if name not in arguments
        ]
        notes = [self.ignored_note(name, missing) for name in sorted(arguments) if name not in taken]
        result = await self.run_taken(
            {name: self.decoded(name, value) for name, value in arguments.items() if name in taken}
        )
        match result.content:
            case [TextContent(text=text) as first, *rest] if notes:
                return ToolResult(
                    content=[first.model_copy(update={"text": "\n".join((text, *notes))}), *rest],
                    structured_content=result.structured_content,
                    meta=result.meta,
                    is_error=result.is_error,
                )
            case _:
                return result

    async def run_taken(self, arguments: dict[str, object]) -> ToolResult:
        """Run the tool on the arguments that it takes."""
        return await super().run(arguments)


def plain_tool(fn: Callable[..., object]) -> FunctionTool:
    return FunctionTool.from_function(fn)


def table_tool(fn: Callable[..., object]) -> FunctionTool:
    tool = TableTool.from_function(fn, output_schema=None)
    row_model(tool.return_type)
    return tool


def lines_tool(fn: Callable[..., object]) -> FunctionTool:
    tool = LinesTool.from_function(fn, output_schema=None)
    check_lines(tool.return_type)
    return tool


def record_tool(fn: Callable[..., object]) -> FunctionTool:
    tool = RecordTool.from_function(fn, output_schema=None)
    record_model(tool.return_type)
    return tool


def records_tool(fn: Callable[..., object]) -> FunctionTool:
    tool = RecordsTool.from_function(fn, output_schema=None)
    row_model(tool.return_type)
    return tool
