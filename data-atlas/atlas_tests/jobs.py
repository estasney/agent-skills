import json
import os
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, JsonValue

from .asks import fits, rows_of
from .replay import Read, Say, Write


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Source(Strict):
    path: str
    kind: str
    served_as: str | None = None


class Ask(Strict):
    subject: str
    view: str
    as_of: datetime | None = None
    policy: list[str] | None = None


class Side(Strict):
    part: str | None = None
    by: list[str]


class Credit(Strict):
    part: str | None = None
    who: str


class Rules(Strict):
    sourced: bool = False
    parts: list[str] = []
    unknown: list[str] = []
    sides: list[Side] = []
    credited: list[Credit] = []
    uncredited: list[Credit] = []
    rows: list[JsonValue] = []
    absent: list[JsonValue] = []
    empty: bool = False
    once: bool = False
    same_as: str | None = None
    shape: str | None = None


class Check(Strict):
    check: str
    features: list[int]
    ask: Ask | None = None
    report: str | None = None
    rules: Rules


class Reopen(Strict):
    reopen: bool


type Step = Read | Say | Write | Check | Reopen


class Job(Strict):
    sources: list[Source]
    steps: list[Step]


def jobs_root() -> Path:
    return Path(__file__).resolve().parents[1] / "jobs"


def load_jobs() -> dict[str, Job]:
    return {
        path.parent.name: Job.model_validate(json.loads(path.read_text()))
        for path in sorted(jobs_root().glob("*/job.json"))
    }


def agent_dir() -> Path | None:
    match os.environ.get("ATLAS_JOBS"):
        case str() as found if found:
            return Path(found)
        case _:
            return None


def checks(job: Job) -> list[Check]:
    return [step for step in job.steps if isinstance(step, Check)]


def part_rows(rows: list[dict[str, JsonValue]], part: str | None) -> list[dict[str, JsonValue]]:
    return [row for row in rows if part is None or row.get("part") == part]


def sources_of(row: dict[str, JsonValue]) -> list[dict[str, JsonValue]]:
    match row.get("sources"):
        case list() as found:
            return [entry for entry in found if isinstance(entry, dict)]
        case _:
            return []


def named_by(row: dict[str, JsonValue], token: str) -> bool:
    return any(
        isinstance(value, str) and token in value
        for entry in sources_of(row)
        for value in (entry.get("source"), entry.get("who"))
    )


def sourced(row: dict[str, JsonValue]) -> bool:
    return any(entry.get("source") or entry.get("who") for entry in sources_of(row))


def side_problems(rows: list[dict[str, JsonValue]], side: Side) -> list[str]:
    found = part_rows(rows, side.part)
    problems = [
        f"no {side.part or 'row'} from {token}" for token in side.by if not any(named_by(row, token) for row in found)
    ]
    problems += [
        f"{side.part or 'row'} merges {side.by}" for row in found if all(named_by(row, token) for token in side.by)
    ]
    return problems


def credit_found(rows: list[dict[str, JsonValue]], credit: Credit) -> bool:
    return any(named_by(row, credit.who) for row in part_rows(rows, credit.part))


def rule_problems(rules: Rules, dumped: dict[str, JsonValue], earlier: dict[str, dict[str, JsonValue]]) -> list[str]:
    rows = rows_of(dumped)
    missing = json.dumps(dumped.get("missing") or [], ensure_ascii=False)
    problems: list[str] = []
    problems += [f"unsourced row {row}" for row in rows if rules.sourced and not sourced(row)]
    problems += [f"no sourced {part}" for part in rules.parts if not any(sourced(row) for row in part_rows(rows, part))]
    problems += [f"{part} not named as missing" for part in rules.unknown if part not in missing]
    problems += [problem for side in rules.sides for problem in side_problems(rows, side)]
    problems += [
        f"{credit.part} not credited to {credit.who}" for credit in rules.credited if not credit_found(rows, credit)
    ]
    problems += [
        f"{credit.part} still credited to {credit.who}" for credit in rules.uncredited if credit_found(rows, credit)
    ]
    problems += [f"no row fits {row}" for row in rules.rows if not any(fits(row, found) for found in rows)]
    problems += [f"a row fits absent {row}" for row in rules.absent if any(fits(row, found) for found in rows)]
    problems += ["rows not empty"] if rules.empty and rows else []
    whats = [json.dumps(row.get("what"), ensure_ascii=False) for row in rows]
    problems += [f"repeated {what}" for index, what in enumerate(whats) if rules.once and what in whats[:index]]
    match rules.same_as:
        case None:
            pass
        case name if name not in earlier:
            problems.append(f"no earlier check {name}")
        case name:
            before = sorted(json.dumps(row, sort_keys=True) for row in rows_of(earlier[name]))
            after = sorted(json.dumps(row, sort_keys=True) for row in rows)
            problems += [] if before == after else [f"rows differ from {name}"]
    return problems
