import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from pydantic import BaseModel, TypeAdapter, ValidationError

from agent_skills_mcp.atlas.base import WriterName
from agent_skills_mcp.atlas.claims import Claim, Reading, Rejected, Upheld, Verdict
from agent_skills_mcp.atlas.units import numbered_lines


def cut_partial_line(file: BinaryIO) -> None:
    """
    A writer that stopped in the middle of a line left bytes after the last line feed. They are cut off, so that
    the next record starts on its own line. The file is read backwards in blocks, so a long file is not read whole.
    """
    end = file.seek(0, os.SEEK_END)
    kept = end
    while kept > 0:
        start = max(0, kept - 4096)
        file.seek(start)
        newline = file.read(kept - start).rfind(b"\n")
        if newline >= 0:
            kept = start + newline + 1
            break
        kept = start
    if kept < end:
        file.truncate(kept)


def append_records(path: Path, records: Iterable[BaseModel]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as file:
        cut_partial_line(file)
        file.writelines((record.model_dump_json(exclude_defaults=True) + "\n").encode() for record in records)


def parse_lines[R](path: Path, lines: Iterable[str], first_number: int, adapter: TypeAdapter[R]) -> list[R]:
    """`first_number` is the line number of the first line in the file, for the error message."""
    records: list[R] = []
    for number, line in enumerate(lines, start=first_number):
        try:
            records.append(adapter.validate_json(line))
        except ValidationError as error:
            raise ValueError(f"{path}:{number}: {error}") from error
    return records


def read_records[R](path: Path, adapter: TypeAdapter[R]) -> list[R]:
    # Decoded from bytes, because a file opened as text would also end lines at a carriage return.
    return parse_lines(path, numbered_lines(path.read_bytes().decode("utf-8")), 1, adapter)


def work_directory(root: Path) -> Path:
    """The local state of an atlas: derived or private to this machine, so git ignores it."""
    work = root / ".work"
    work.mkdir(parents=True, exist_ok=True)
    ignore = work / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    return work


@dataclass(frozen=True)
class RecordFolder[R: BaseModel]:
    """One kind of record. Each writer appends to its own file, so writers that run together never share a file."""

    directory: Path
    adapter: TypeAdapter[R]

    def append(self, writer: WriterName, records: Iterable[R]) -> None:
        append_records(self.directory / f"{writer}.jsonl", records)

    def replace(self, writer: WriterName, records: Iterable[R]) -> None:
        """For a writer that states everything again on each run, such as a catalog import."""
        path = self.directory / f"{writer}.jsonl"
        path.unlink(missing_ok=True)
        append_records(path, records)

    def paths(self) -> list[Path]:
        return sorted(self.directory.glob("*.jsonl"))

    def read_all(self) -> list[R]:
        return [record for path in self.paths() for record in read_records(path, self.adapter)]


class AtlasFiles:
    """The committed files of one atlas."""

    def __init__(self, root: Path) -> None:
        self.claims = RecordFolder(root / "claims", TypeAdapter(Claim))
        self.verdicts = RecordFolder(root / "verdicts", TypeAdapter[Upheld | Rejected](Verdict))
        self.readings = RecordFolder(root / "readings", TypeAdapter(Reading))
