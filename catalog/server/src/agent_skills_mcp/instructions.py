from collections.abc import Iterator

from agent_skills_mcp.settings import ToolGroup


def instruction_parts(
    tool_groups: frozenset[ToolGroup], *, vexicon_mounted: bool, settings_from_harness: bool
) -> Iterator[str]:
    yield "agent-skills tools. `get_settings` returns the user's settings and the data directory. Skills read their defaults from it."
    if ToolGroup.vexicon in tool_groups:
        if settings_from_harness:
            yield "The user changes these settings in the harness's plugin configuration."
        else:
            yield "Change a setting with `update_settings`, only when the user asks. A change to `vexicon` takes effect after a restart."
    if ToolGroup.handoffs in tool_groups:
        yield (
            "A handoff note carries the state of one session to a later session. Give `project_dir` as the absolute "
            "path of the project's working directory. Save a note only when the user or a skill asks for one. "
            "To resume, find the note with `list_handoffs`, then read it with `read_handoff`."
        )
    if vexicon_mounted:
        yield (
            "The `vexicon_` tools reach the vexicon knowledge store. The learn skill stores what a session taught as "
            "lessons, in the space that `get_settings` names as `lessons_space`. Add a lesson only through the learn "
            "skill, after the user approves it."
        )


def build_instructions(tool_groups: frozenset[ToolGroup], *, vexicon_mounted: bool, settings_from_harness: bool) -> str:
    """The server instructions for the tools that this copy of the server serves."""
    return "\n\n".join(
        instruction_parts(tool_groups, vexicon_mounted=vexicon_mounted, settings_from_harness=settings_from_harness)
    )
