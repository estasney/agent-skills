from collections.abc import Generator
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.variables import build_atlas_variables
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings
from data_atlas.settings import RangeSettings, SearchSettings, get_variable_name


@pytest.fixture(scope="session", autouse=True)
def set_default_variables(tmp_path_factory: pytest.TempPathFactory) -> Generator[None]:
    wanted = {get_variable_name(field) for field in (*RangeSettings.model_fields, *SearchSettings.model_fields)}
    folder: Path = tmp_path_factory.mktemp("data")
    with pytest.MonkeyPatch.context() as environment:
        for name, value in build_atlas_variables(ServerSettings(data_dir=folder), UserSettings()).items():
            if name in wanted:
                environment.setenv(name, value)
        yield
