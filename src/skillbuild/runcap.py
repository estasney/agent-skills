import argparse
import json
import os
import signal
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from pydantic import BaseModel, ValidationError


class Usage(BaseModel):
    input_tokens: int | None = 0
    cache_creation_input_tokens: int | None = 0
    cache_read_input_tokens: int | None = 0
    output_tokens: int | None = 0

    @property
    def size(self) -> int:
        return sum(
            count or 0
            for count in (
                self.input_tokens,
                self.cache_creation_input_tokens,
                self.cache_read_input_tokens,
                self.output_tokens,
            )
        )


class Message(BaseModel):
    id: str
    usage: Usage


class Event(BaseModel):
    type: str
    message: Message | None = None


@dataclass
class Meter:
    cap: int
    calls: dict[str, int] = field(default_factory=dict)
    last: int = 0

    @property
    def total(self) -> int:
        return sum(self.calls.values())

    def add(self, event: Event | None) -> bool:
        match event:
            case Event(type="assistant", message=Message(id=key, usage=usage)):
                self.calls[key] = max(usage.size, self.calls.get(key, 0))
                self.last = self.calls[key]
                return True
            case _:
                return False

    def spent(self) -> bool:
        return self.total + self.last >= self.cap


def parse(line: str) -> Event | None:
    try:
        return Event.model_validate_json(line)
    except ValidationError:
        return None


def stop(child: subprocess.Popen[str]) -> None:
    if child.poll() is not None:
        return
    os.killpg(child.pid, signal.SIGTERM)
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait()


def report(meter: Meter, log: IO[str], state: str) -> None:
    line = json.dumps(
        {"state": state, "cap": meter.cap, "total": meter.total, "calls": len(meter.calls), "last": meter.last}
    )
    log.write(line + "\n")
    log.flush()
    print(line, file=sys.stderr, flush=True)


def run(cap: int, command: list[str], log_path: Path, out: IO[str]) -> int:
    meter = Meter(cap)
    with (
        log_path.open("a") as log,
        subprocess.Popen(command, stdout=subprocess.PIPE, text=True, start_new_session=True) as child,
    ):
        assert child.stdout is not None
        for line in child.stdout:
            out.write(line)
            out.flush()
            if not meter.add(parse(line)):
                continue
            report(meter, log, "call")
            if meter.spent():
                stop(child)
                report(meter, log, "cut")
                return 3
        code = child.wait()
        report(meter, log, "done")
        return code


def main() -> None:
    parser = argparse.ArgumentParser(prog="runcap")
    parser.add_argument("--cap", type=int, required=True)
    parser.add_argument("--log", type=Path, default=Path("runcap.jsonl"))
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("give the run command after --")
    sys.exit(run(args.cap, command, args.log, sys.stdout))
