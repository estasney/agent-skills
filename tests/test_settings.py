from pathlib import Path

import pytest

from agent_skills_mcp.settings import ServerSettings


def test_data_dir_comes_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Arrange: AGENT_SKILLS_DATA_DIR set to a temporary directory.
    Act: read the server settings.
    Assert: the data directory follows the variable.
    """
    monkeypatch.setenv("AGENT_SKILLS_DATA_DIR", str(tmp_path))

    assert ServerSettings().data_dir == tmp_path
