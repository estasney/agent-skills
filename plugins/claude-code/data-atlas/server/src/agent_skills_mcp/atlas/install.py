import subprocess
from pathlib import Path

from agent_skills_mcp.atlas.standin import Obstacle
from agent_skills_mcp.processes import (
    Ended,
    NotStarted,
    Outcome,
    describe_failure,
    get_output,
    run_command,
    start_command,
)
from agent_skills_mcp.uv_commands import build_empty_program, build_uv_run, build_uv_sync


class AtlasInstaller:
    def __init__(self, root: Path, log: Path, check_seconds: float) -> None:
        self.root = root
        self.log = log
        self.check_seconds = check_seconds
        self.check_command = build_uv_run(root, build_empty_program(), offline=True)
        self.sync_command = build_uv_sync(root)
        self.process: subprocess.Popen[bytes] | None = None

    def find_missing_files(self) -> Obstacle | None:
        if (self.root / "pyproject.toml").is_file():
            return None
        return Obstacle(f"Data Atlas cannot start. Its files are missing from {self.root}. Install the plugin again.")

    def find_install_problem(self) -> Obstacle | None:
        return self.read_progress() or self.check_install()

    def read_progress(self) -> Obstacle | None:
        match self.process and (self.process, self.process.poll()):
            case (_, None):
                return Obstacle("Data Atlas is being installed. Call the tool again in a minute.")
            case (_, int(code)) if code != 0:
                self.process = None
                ended = Ended(self.sync_command[0], code, self.log.read_text(encoding="utf-8", errors="replace"))
                return Obstacle(
                    f"Data Atlas could not be installed. {describe_failure(ended)}. "
                    f"The full output is in {self.log}. The next call tries the install again.",
                    ended.output,
                )
            case _:
                return None

    def check_install(self) -> Obstacle | None:
        match run_command(self.check_command, self.check_seconds):
            case Ended(code=0):
                return None
            case NotStarted() as outcome:
                return Obstacle(f"Data Atlas could not be installed. {describe_failure(outcome)}.")
            case outcome:
                return self.start_install(outcome)

    def start_install(self, checked: Outcome) -> Obstacle:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self.log.open("wb") as log:
                self.process = start_command(self.sync_command, log=log)
        except OSError as error:
            return Obstacle(f"Data Atlas could not be installed. {error}.")
        return Obstacle(
            f"Data Atlas is not installed yet. In the install check, {describe_failure(checked)}. "
            "The install has started. Call the tool again in a minute.",
            get_output(checked),
        )
