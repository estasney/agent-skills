from dataclasses import dataclass


@dataclass(frozen=True)
class Obstacle:
    reason: str
    output: str = ""

    def format_reply(self) -> str:
        return f"{self.reason}\n\n{self.output}" if self.output else self.reason
