import io
import os
import unicodedata
from collections.abc import Callable
from pathlib import Path

import pytest


def fold_name(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def find_written_path(top: Path, path: Path, list_names: Callable[[Path], list[str]]) -> Path:
    """Follow a path below the top as a disk that ignores letter case and Unicode forms does."""
    found = top
    for part in path.relative_to(top).parts:
        names = list_names(found) if found.is_dir() else []
        found /= part if part in names else next((each for each in names if fold_name(each) == fold_name(part)), part)
    return found


def fold_disk(top: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make Python open the paths below a folder as on a disk that ignores letter case and Unicode forms."""
    list_names = os.listdir
    busy: list[Path] = []

    def follow(path: object) -> object:
        match path:
            case str() | Path() if not busy and (asked := Path(path)).is_absolute() and asked.is_relative_to(top):
                busy.append(asked)
                try:
                    return str(find_written_path(top, asked, list_names))
                finally:
                    busy.pop()
            case _:
                return path

    def fold(function: Callable[..., object]) -> Callable[..., object]:
        def call(path: object, *args: object, **kwargs: object) -> object:
            return function(follow(path), *args, **kwargs)

        return call

    for module, name in ((os, "stat"), (os, "lstat"), (os, "listdir"), (io, "open")):
        monkeypatch.setattr(module, name, fold(getattr(module, name)))
