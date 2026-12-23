import asyncio

from fastmcp import Client
from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.atlas.tools import read_tool_texts

from .commands import build_environment_server


def list_properties(schema: JsonValue) -> list[tuple[str, JsonValue]]:
    match schema:
        case dict():
            match schema.get("properties"):
                case dict(properties):
                    own = list(properties.items())
                    rest = [*properties.values(), *(each for key, each in schema.items() if key != "properties")]
                case _:
                    own, rest = [], list(schema.values())
            return [*own, *(found for each in rest for found in list_properties(each))]
        case list():
            return [found for each in schema for found in list_properties(each)]
        case _:
            return []


def read_description(schema: JsonValue) -> JsonValue:
    match schema:
        case {"description": text}:
            return text
        case _:
            return None


def list_served_tools() -> dict[str, tuple[str | None, list[tuple[str, JsonValue]]]]:
    async def list_tools() -> dict[str, tuple[str | None, list[tuple[str, JsonValue]]]]:
        async with Client(build_environment_server()) as client:
            return {
                tool.name: (
                    tool.description,
                    list_properties(TypeAdapter(JsonValue).validate_python(tool.input_schema)),
                )
                for tool in await client.list_tools()
            }

    return asyncio.run(list_tools())


def test_every_tool_is_served_with_its_text() -> None:
    """
    Arrange: the texts of the tool registry.
    Act: list the tools of the server.
    Assert: the server and the registry have the same tools, and each one is served with its description.
    """
    texts = read_tool_texts()

    served = list_served_tools()

    assert {name: description for name, (description, _) in served.items()} == {
        name: text.description for name, text in texts.tools.items()
    }


def test_every_parameter_is_served_with_its_text() -> None:
    """
    Arrange: the texts of the tool registry.
    Act: list the parameters of every tool, at every depth of the schema.
    Assert: each one is served with the text of its tool or else the shared text, and no text is left unused.
    """
    texts = read_tool_texts()

    served = list_served_tools()

    assert [
        (tool, name)
        for tool, (_, properties) in served.items()
        for name, schema in properties
        if read_description(schema) is None or read_description(schema) != texts.find_tool(tool).parameters.get(name)
    ] == []
    used = {tool: {name for name, _ in properties} for tool, (_, properties) in served.items()}
    assert [
        (tool, name) for tool, text in texts.tools.items() for name in text.parameters if name not in used[tool]
    ] == []
    assert {
        name
        for tool, names in used.items()
        for name in names
        if name in texts.parameters and name not in texts.tools[tool].parameters
    } == set(texts.parameters)
