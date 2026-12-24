from pathlib import Path


class BadSettings(ValueError):
    def __init__(self, path: Path, problems: list[str]) -> None:
        super().__init__("\n".join([f"The settings file {path} is wrong.", *problems]))
