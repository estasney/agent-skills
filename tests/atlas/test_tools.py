from pydantic import JsonValue, TypeAdapter

from .tools import list_served_tools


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


def has_text(description: JsonValue) -> bool:
    match description:
        case str() if description.strip():
            return True
        case _:
            return False


def test_every_tool_has_a_text() -> None:
    """
    Arrange: the server.
    Act: list its tools.
    Assert: each one has a description that is not blank.
    """
    served = list_served_tools()

    assert served
    assert [name for name, tool in served.items() if not has_text(tool.description)] == []


def test_every_parameter_has_a_text() -> None:
    """
    Arrange: the server.
    Act: list the parameters of every tool, at every depth of the schema.
    Assert: each one has a description that is not blank.
    """
    served = {
        name: list_properties(TypeAdapter(JsonValue).validate_python(tool.input_schema))
        for name, tool in list_served_tools().items()
    }

    assert any(served.values())
    assert [
        (tool, name)
        for tool, properties in served.items()
        for name, schema in properties
        if not has_text(read_description(schema))
    ] == []
