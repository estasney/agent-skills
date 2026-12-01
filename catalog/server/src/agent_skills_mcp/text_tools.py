import json
from collections.abc import Callable, Iterable
from textwrap import shorten
from typing import Any, get_args, get_origin

from fastmcp.exceptions import ToolError
from fastmcp.tools import ToolResult
from fastmcp.tools.function_tool import FunctionTool
from pydantic import BaseModel

from agent_skills_mcp.errors import AgentSkillsError


def row_model(return_type: object) -> type[BaseModel]:
    if get_origin(return_type) is list:
        (item,) = get_args(return_type)
        if isinstance(item, type) and issubclass(item, BaseModel):
            return item
    raise TypeError(
        f"table_tool requires a list[BaseModel] return annotation, got {return_type!r}"
    )


def check_lines(return_type: object) -> None:
    if return_type != list[str]:
        raise TypeError(
            f"lines_tool requires a list[str] return annotation, got {return_type!r}"
        )


def record_model(return_type: object) -> type[BaseModel]:
    if isinstance(return_type, type) and issubclass(return_type, BaseModel):
        return return_type
    raise TypeError(
        f"record_tool requires a BaseModel return annotation, got {return_type!r}"
    )


def render_cell(value: object) -> str:
    match value:
        case None:
            return "-"
        case dict() | list():
            return json.dumps(value, separators=(",", ":"))
        case _:
            return str(value)


def render_table(
    model: type[BaseModel], rows: Iterable[BaseModel], max_width: int = 60
) -> str:
    """Columns padded to their widest cell, two spaces apart, like ``docker ps``. Cells wider than max_width are cut."""
    columns = list(model.model_json_schema(mode="serialization")["properties"])
    grid = [columns]
    for row in rows:
        dumped = row.model_dump(mode="json")
        grid.append(
            [
                shorten(render_cell(dumped[column]), width=max_width, placeholder=" …")
                for column in columns
            ]
        )
    widths = [max(len(line[index]) for line in grid) for index in range(len(columns))]
    return "\n".join(
        "  ".join(
            cell.ljust(width) for cell, width in zip(line, widths, strict=True)
        ).rstrip()
        for line in grid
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


class AgentSkillsTool(FunctionTool):
    """Reports an AgentSkillsError raised by the body as the tool error message."""

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        try:
            return await super().run(arguments)
        except AgentSkillsError as error:
            raise ToolError(str(error)) from error


class TextTool(AgentSkillsTool):
    """Sends the validated result as text content only, without declaring an output schema."""

    def render(self, value: Any) -> str:
        raise NotImplementedError

    def convert_result(self, raw_value: Any) -> ToolResult:
        return ToolResult(content=self.render(raw_value))


class TableTool(TextTool):
    def render(self, value: Any) -> str:
        return render_table(row_model(self.return_type), value)


class LinesTool(TextTool):
    def render(self, value: Any) -> str:
        return "\n".join(value)


class RecordTool(TextTool):
    def render(self, value: Any) -> str:
        return render_record(value)


class RecordsTool(TextTool):
    def render(self, value: Any) -> str:
        return "\n\n".join(render_record(record) for record in value)


def plain_tool(fn: Callable[..., Any]) -> FunctionTool:
    return AgentSkillsTool.from_function(fn)


def table_tool(fn: Callable[..., Any]) -> FunctionTool:
    tool = TableTool.from_function(fn, output_schema=None)
    row_model(tool.return_type)
    return tool


def lines_tool(fn: Callable[..., Any]) -> FunctionTool:
    tool = LinesTool.from_function(fn, output_schema=None)
    check_lines(tool.return_type)
    return tool


def record_tool(fn: Callable[..., Any]) -> FunctionTool:
    tool = RecordTool.from_function(fn, output_schema=None)
    record_model(tool.return_type)
    return tool


def records_tool(fn: Callable[..., Any]) -> FunctionTool:
    tool = RecordsTool.from_function(fn, output_schema=None)
    row_model(tool.return_type)
    return tool
