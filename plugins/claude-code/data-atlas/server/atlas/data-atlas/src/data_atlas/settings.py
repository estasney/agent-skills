import tomllib
from typing import Literal

import tomli_w
from pydantic import BaseModel, ConfigDict, JsonValue

from data_atlas.store import Workspace


class Authority(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: str
    people: list[str]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions: Literal["one per unknown", "one per sighting"] = "one per unknown"
    surfacing: Literal["grouped", "each", "on request"] = "grouped"
    policy: list[str] = ["person", "primary"]
    authority: list[Authority] = []
    proposed_topics: Literal["count", "ignore"] = "count"


def load(workspace: Workspace) -> Settings:
    path = workspace.root / "settings.toml"
    match path.is_file():
        case True:
            return Settings.model_validate(tomllib.loads(path.read_text()))
        case False:
            return Settings()


def change(workspace: Workspace, key: str, value: JsonValue) -> Settings:
    updated = Settings.model_validate({**load(workspace).model_dump(), key: value})
    (workspace.root / "settings.toml").write_text(tomli_w.dumps(updated.model_dump()))
    return updated
