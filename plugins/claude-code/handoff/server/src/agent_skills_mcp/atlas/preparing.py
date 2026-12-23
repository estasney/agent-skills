import os
from collections.abc import Callable, Mapping, Sequence

from agent_skills_mcp.atlas.install import AtlasInstaller
from agent_skills_mcp.atlas.obstacle import Obstacle
from agent_skills_mcp.atlas.root import find_missing_files
from agent_skills_mcp.processes import describe_failure, get_output, run_command
from agent_skills_mcp.user_settings.errors import BadSettings


def prepare_start(read_variables: Callable[[], dict[str, str]], installer: AtlasInstaller) -> dict[str, str] | Obstacle:
    if (missing := find_missing_files(installer.root)) is not None:
        return missing
    try:
        variables = read_variables()
    except (OSError, BadSettings) as error:
        return Obstacle(
            f"Data Atlas has no settings to run with. {error}\nCorrect the file with update_settings, then call again."
        )
    return installer.find_install_problem() or variables


def explain_failed_start(
    command: Sequence[str], variables: Mapping[str, str], seconds: float, error: Exception
) -> Obstacle:
    outcome = run_command(command, seconds, {**os.environ, **variables})
    why = describe_failure(outcome) or error
    return Obstacle(f"Data Atlas did not start. {why}. The next call tries again.", get_output(outcome))
