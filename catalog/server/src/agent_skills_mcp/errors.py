class AgentSkillsError(Exception):
    """Base error. Tools report its message to the client as the tool error."""


class HandoffNotFoundError(AgentSkillsError):
    def __init__(self, name: str, directory: str) -> None:
        super().__init__(f"No handoff named {name!r} in {directory}")
