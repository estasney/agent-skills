import re
import subprocess
from itertools import takewhile
from pathlib import Path


def failure(text: str) -> str | None:
    lines = [
        line.strip() for line in takewhile(lambda line: not line.startswith("hint:"), text.splitlines()) if line.strip()
    ]
    match [index for index, line in enumerate(lines) if re.match(r"error:|[×x] ", line)]:
        case [*_, start] if lines[start].startswith("error:"):
            return " ".join(lines[start:])
        case [*_, start]:
            told = [re.sub(r"^(?:x |[×│|├╰`─▶>\s-])+", "", line) for line in (lines[start], lines[-1])]
            return ": ".join(dict.fromkeys(told))
        case _:
            return lines[-1] if lines else None


def atlas_installed(root: Path) -> bool:
    try:
        result = subprocess.run(
            [
                "uv",
                "run",
                "--offline",
                "--directory",
                str(root),
                "--frozen",
                "--no-dev",
                "--no-python-downloads",
                "python",
                "-c",
                "pass",
            ],
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def start_atlas_install(root: Path, log: Path) -> subprocess.Popen[bytes]:
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("wb") as output:
        return subprocess.Popen(
            [
                "uv",
                "sync",
                "--quiet",
                "--project",
                str(root),
                "--frozen",
                "--no-dev",
                "--no-python-downloads",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=output,
            start_new_session=True,
        )


def start_problem(command: list[str], variables: dict[str, str]) -> str | None:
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
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return str(error)
    return failure(result.stderr) if result.returncode else None
