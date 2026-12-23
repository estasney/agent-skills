import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import BinaryIO


@dataclass(frozen=True)
class Ended:
    program: str
    code: int
    output: str


@dataclass(frozen=True)
class NotStarted:
    program: str
    error: OSError


@dataclass(frozen=True)
class TimedOut:
    program: str
    seconds: float


type Outcome = Ended | NotStarted | TimedOut


def run_command(command: Sequence[str], seconds: float, variables: Mapping[str, str] | None = None) -> Outcome:
    try:
        result = subprocess.run(
            command,
            check=False,
            env=variables,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=seconds,
        )
    except OSError as error:
        return NotStarted(command[0], error)
    except subprocess.TimeoutExpired:
        return TimedOut(command[0], seconds)
    return Ended(command[0], result.returncode, result.stderr)


def start_command(
    command: Sequence[str], variables: Mapping[str, str] | None = None, log: BinaryIO | None = None
) -> subprocess.Popen[bytes]:
    """Runs apart from any request, so a client that cancels a slow `tools/list` does not stop the program."""
    return subprocess.Popen(
        command,
        env=variables,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL if log is None else log,
        start_new_session=True,
    )


def describe_failure(outcome: Outcome) -> str | None:
    match outcome:
        case Ended(code=0):
            return None
        case Ended(program=program, code=code):
            return f"{program} ended with exit code {code}"
        case NotStarted(program=program, error=FileNotFoundError()):
            return f"{program} is not installed or not on the PATH"
        case NotStarted(program=program, error=error):
            return f"{program} did not start. {error}"
        case TimedOut(program=program, seconds=seconds):
            return f"{program} did not end within {seconds:g} seconds"


def get_output(outcome: Outcome) -> str:
    match outcome:
        case Ended(output=output):
            return output
        case _:
            return ""
