from pathlib import Path

from agent_skills_mcp.problems import end_sentence


class BadSettings(ValueError):
    def __init__(self, path: Path, problems: list[str]) -> None:
        super().__init__("\n".join([f"The settings file {path} is wrong.", *problems]))


class BrokenFile(BadSettings):
    pass


class BadRemoval(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__(
            "\n".join(["These keys cannot be removed.", *(end_sentence(f"- {each}") for each in problems)])
        )
