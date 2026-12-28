import hashlib
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

from agent_skills_mcp.atlas.source_reader.protocol import SourceFile


def list_unignored_files(root_folder: Path) -> list[Path]:
    """The files below a folder that git does not ignore. A folder outside a repository has only its own ignore files."""
    others = ("ls-files", "-z", "--others", "--exclude-standard")
    listed = subprocess.run(["git", "-C", root_folder, *others, "--cached"], capture_output=True, check=False)
    if listed.returncode != 0:
        with tempfile.TemporaryDirectory() as scratch:
            subprocess.run(["git", "init", "--quiet", "--bare", scratch], capture_output=True, check=True)
            listed = subprocess.run(
                ["git", "-C", root_folder, f"--git-dir={scratch}", f"--work-tree={root_folder}", *others],
                capture_output=True,
                check=True,
            )
    return [root_folder / name for name in listed.stdout.decode().split("\0")[:-1]]


class GitSourceReader:
    """Reads each file below a root folder that git does not ignore. It skips a file that it cannot read."""

    def read_files(self, root_folder: Path) -> Iterator[SourceFile]:
        for path in list_unignored_files(root_folder):
            try:
                data = path.read_bytes()
            except OSError:
                continue
            try:
                text = None if b"\0" in data else data.decode()
            except UnicodeDecodeError:
                text = None
            yield SourceFile(path=path, hash=hashlib.sha256(data).hexdigest(), text=text)
