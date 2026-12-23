from collections.abc import Sequence


def build_empty_program() -> list[str]:
    return ["python", "-c", "pass"]


def build_sync_command() -> list[str]:
    return ["uv", "sync", "--quiet", "--frozen", "--no-dev", "--no-python-downloads", "--project"]


def build_uvx(requirement: str, program: Sequence[str], *, offline: bool) -> list[str]:
    return ["uvx", *(["--offline"] if offline else []), "--from", requirement, *program]
