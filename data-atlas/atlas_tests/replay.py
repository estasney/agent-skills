import json
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .corpus import Loaded


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


type State = Literal["new", "unchanged", "changed", "moved", "missing"]


class Read(Strict):
    read: str
    kind: str | None = None
    state: State | None = None


class Say(Strict):
    say: str
    who: str
    when: datetime


class Write(Strict):
    write: str
    outcome: Literal["stored", "refused"] = "stored"


class Move(Strict):
    move: str
    to: str


class Remove(Strict):
    remove: str


type Step = Read | Say | Write | Move | Remove


class Replay(Strict):
    steps: list[Step]


def replay_path(loaded: Loaded) -> Path:
    return loaded.root / "replay.json"


def load_replay(loaded: Loaded) -> Replay | None:
    match replay_path(loaded):
        case path if path.is_file():
            return Replay.model_validate(json.loads(path.read_text()))
        case _:
            return None
