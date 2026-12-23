import re
import tomllib
from collections.abc import Collection, Iterable
from pathlib import Path
from typing import Annotated

from pydantic import Field

from skillbuild.models import Strict

type Text = Annotated[str, Field(min_length=1)]


class RegisteredTool(Strict):
    description: Text
    parameters: dict[str, Text] = Field(default_factory=dict)


class Registry(Strict):
    parameters: dict[str, Text] = Field(default_factory=dict)
    tools: dict[str, RegisteredTool] = Field(min_length=1)


def read_tool_names(registry: Path) -> list[str]:
    return list(Registry.model_validate(tomllib.loads(registry.read_text(encoding="utf-8"))).tools)


def find_unknown_tools(
    text: str, tool_prefix: str, group: str, names: Collection[str], settings: Collection[str]
) -> list[str]:
    served = {f"{group}_{name}" for name in names}
    listed = set(re.findall(rf"{re.escape(tool_prefix)}({re.escape(group)}_\w+)", text))
    mentioned = set(re.findall(rf"`({re.escape(group)}_\w+)", text))
    return sorted((listed - served) | (mentioned - served - set(settings)))


def check_tool_names(
    files: Iterable[Path], tool_prefix: str, group: str, names: Collection[str], settings: Collection[str]
) -> None:
    if wrong := [
        f"{path} names {tool}, which is not a tool of the {group} group"
        for path in files
        for tool in find_unknown_tools(path.read_text(encoding="utf-8"), tool_prefix, group, names, settings)
    ]:
        raise ValueError("\n".join(wrong))
