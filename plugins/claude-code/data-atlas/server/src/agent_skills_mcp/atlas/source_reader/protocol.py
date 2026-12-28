from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class SourceFile:
    """A file that a source reader read. `text` is None when the bytes are not UTF-8 text."""

    path: Path
    hash: str
    text: str | None


class SourceReader(Protocol):
    def read_files(self, root_folder: Path) -> Iterator[SourceFile]: ...
