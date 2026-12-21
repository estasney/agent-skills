import subprocess
from pathlib import Path


def failure(text: str) -> str | None:
    """uv's error with its causes, else the last line, where Python names the exception."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    starts = [index for index, line in enumerate(lines) if line.startswith("error:")]
    return " ".join(lines[starts[-1] :] if starts else lines[-1:]) or None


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
