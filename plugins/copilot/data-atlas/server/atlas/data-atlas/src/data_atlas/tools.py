import tomllib
from collections.abc import Mapping
from importlib.resources import files

from pydantic import BaseModel, JsonValue


class ToolText(BaseModel):
    description: str | None = None
    parameters: dict[str, str] = {}


class ToolTexts(BaseModel):
    parameters: dict[str, str]
    tools: dict[str, ToolText]

    def find_tool(self, name: str) -> ToolText:
        own = self.tools.get(name, ToolText())
        return ToolText(description=own.description, parameters={**self.parameters, **own.parameters})


def read_tool_texts() -> ToolTexts:
    text = files(__package__).joinpath("tools.toml").read_text(encoding="utf-8")
    return ToolTexts.model_validate(tomllib.loads(text))


def describe_parameters(schema: JsonValue, texts: Mapping[str, str]) -> JsonValue:
    match schema:
        case {"properties": dict(properties), **rest}:
            return {
                **{key: describe_parameters(value, texts) for key, value in rest.items()},
                "properties": {
                    name: add_text(describe_parameters(each, texts), texts.get(name))
                    for name, each in properties.items()
                },
            }
        case dict():
            return {key: describe_parameters(value, texts) for key, value in schema.items()}
        case list():
            return [describe_parameters(each, texts) for each in schema]
        case _:
            return schema


def add_text(schema: JsonValue, text: str | None) -> JsonValue:
    match schema, text:
        case dict(), str():
            return {**schema, "description": text}
        case _:
            return schema


def read_first_sentence(text: str) -> str:
    return text.partition("\n")[0].removesuffix(".")
