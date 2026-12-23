from collections.abc import Sequence
from pathlib import Path


def list_locked_options() -> list[str]:
    return ["--frozen", "--no-dev", "--no-python-downloads"]


def list_offline_options(*, offline: bool) -> list[str]:
    return ["--offline"] if offline else []


def build_empty_program() -> list[str]:
    return ["python", "-c", "pass"]


def build_sync_command() -> list[str]:
    return ["uv", "sync", "--quiet", *list_locked_options(), "--project"]


def build_uv_sync(root: Path) -> list[str]:
    return [*build_sync_command(), str(root)]


def build_uv_run(root: Path, program: Sequence[str], *, offline: bool) -> list[str]:
    return [
        "uv",
        "run",
        *list_offline_options(offline=offline),
        *list_locked_options(),
        "--directory",
        str(root),
        *program,
    ]


def build_uvx(requirement: str, program: Sequence[str], *, offline: bool) -> list[str]:
    return ["uvx", *list_offline_options(offline=offline), "--from", requirement, *program]
