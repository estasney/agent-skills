import difflib
import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from textwrap import shorten
from typing import get_args, get_origin

from fastmcp.exceptions import ValidationError
from fastmcp.tools import ToolResult
from fastmcp.tools.function_tool import FunctionTool
from mcp.types import TextContent
from pydantic import BaseModel, TypeAdapter
from pydantic import ValidationError as PydanticValidationError

from agent_skills_mcp.atlas.boundary import validation_problems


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


@dataclass(frozen=True)
class Ignored:
    """The arguments of a call that the tool does not take, and a note on each."""

    arguments: dict[str, object]
    """Each value decoded as a taken value is (`LenientTool.decoded`)."""
    notes: tuple[str, ...]

    @property
    def hold_content(self) -> bool:
        """An argument holds a list or an object that is not empty."""
        for value in self.arguments.values():
            match value:
                case list() | dict() if value:
                    return True
                case _:
                    continue
        return False


class LenientTool(FunctionTool):
    """
    A tool of a worker. An argument that the tool does not take is not a refusal: the tool runs without it, and
    its result starts with a note for each such argument. The note names the argument that the tool takes in its
    place when one is missing and its name is close. A list or a mapping sent as a JSON string is read as the list or
    the mapping. Arguments that do not parse get a refusal in words, with the notes.
    """

    def parameter_types(self) -> dict[str, object]:
        """The JSON schema type of each argument that the tool takes, by name."""
        properties = TypeAdapter(dict[str, dict[str, object]]).validate_python(self.parameters.get("properties", {}))
        return {name: schema.get("type") for name, schema in properties.items()}

    def decoded(self, name: str, value: object) -> object:
        """
        The value, or the list or mapping that a JSON string holds where the argument takes one. An argument that
        the tool does not take takes either.
        """
        match self.parameter_types().get(name), value:
            case "array", str() as text:
                adapter = TypeAdapter[object](list[object])
            case "object", str() as text:
                adapter = TypeAdapter[object](dict[str, object])
            case None, str() as text:
                adapter = TypeAdapter[object](list[object] | dict[str, object])
            case _:
                return value
        try:
            return adapter.validate_json(text)
        except PydanticValidationError:
            return value

    def taken(self, arguments: dict[str, object]) -> dict[str, object]:
        """The arguments that the tool takes, each decoded."""
        taken = self.parameter_types()
        return {name: self.decoded(name, value) for name, value in arguments.items() if name in taken}

    def ignored(self, arguments: dict[str, object]) -> Ignored:
        """The arguments that the tool does not take, with the note on each."""
        taken = self.parameter_types()

        def note(name: str) -> str:
            match difflib.get_close_matches(name, list(taken), n=1):
                case [known]:
                    return f"note: {name} is not an argument of {self.name}, so it was ignored: use {known}."
                case _:
                    return f"note: {name} is not an argument of {self.name}, so it was ignored."

        ignored = {name: self.decoded(name, value) for name, value in sorted(arguments.items()) if name not in taken}
        return Ignored(ignored, tuple(note(name) for name in ignored))

    async def run(self, arguments: dict[str, object]) -> ToolResult:
        ignored = self.ignored(arguments)
        try:
            result = await self.run_taken(self.taken(arguments))
        except ValidationError as error:
            match error.__cause__:
                case PydanticValidationError() as cause:
                    problems = validation_problems(cause)
                case _:
                    raise
            lines = (f"- {problem}" for problem in problems)
            return ToolResult(content="\n".join((*ignored.notes, "Refused:", *lines)), is_error=True)
        return noted(result, ignored.notes)

    async def run_taken(self, arguments: dict[str, object]) -> ToolResult:
        """Run the tool on the arguments that it takes."""
        return await super().run(arguments)


def noted(result: ToolResult, notes: Sequence[str]) -> ToolResult:
    """The result with the notes before its first text."""
    match result.content:
        case [TextContent(text=text) as first, *rest] if notes:
            return ToolResult(
                content=[first.model_copy(update={"text": "\n".join((*notes, text))}), *rest],
                structured_content=result.structured_content,
                meta=result.meta,
                is_error=result.is_error,
            )
        case _:
            return result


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
