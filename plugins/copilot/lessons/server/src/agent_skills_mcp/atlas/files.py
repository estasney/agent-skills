from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ValidationError

from agent_skills_mcp.atlas.claims import Claim, Verdict
from agent_skills_mcp.atlas.names import TaskId


def append_records(path: Path, records: Sequence[BaseModel]) -> Path:
    """One JSON object per line, so a diff shows one record per changed line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.writelines(record.model_dump_json() + "\n" for record in records)
    return path


def read_records[T: BaseModel](directory: Path, model: type[T]) -> list[T]:
    """Every record of every file in the directory, in file name order and then line order."""
    records: list[T] = []
    for path in sorted(directory.glob("*.jsonl")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                records.append(model.model_validate_json(line))
            except ValidationError as error:
                raise ValueError(f"{path}:{number} is not a valid {model.__name__}: {error}") from error
    return records


@dataclass(frozen=True)
class AtlasFiles:
    """Claims and verdicts in an atlas repository.

    Each task appends to files named after it, so tasks that run in parallel never write the same file.
    """

    root: Path

    @property
    def claims_dir(self) -> Path:
        return self.root / "claims"

    @property
    def verdicts_dir(self) -> Path:
        return self.root / "verdicts"

    def append_claims(self, task: TaskId, claims: Sequence[Claim]) -> Path:
        return append_records(self.claims_dir / f"{task}.jsonl", claims)

    def append_verdicts(self, task: TaskId, verdicts: Sequence[Verdict]) -> Path:
        return append_records(self.verdicts_dir / f"{task}.jsonl", verdicts)

    def read_claims(self) -> list[Claim]:
        return read_records(self.claims_dir, Claim)

    def read_verdicts(self) -> list[Verdict]:
        return read_records(self.verdicts_dir, Verdict)
