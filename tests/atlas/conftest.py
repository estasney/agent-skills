from collections.abc import Generator

import pytest

from agent_skills_mcp.atlas.settings import RangeSettings, SearchSettings, get_variable_name
from agent_skills_mcp.models.settings import UserSettings


@pytest.fixture(scope="package", autouse=True)
def set_default_variables() -> Generator[None]:
    defaults = UserSettings().model_dump()
    with pytest.MonkeyPatch.context() as environment:
        for field in {*RangeSettings.model_fields, *SearchSettings.model_fields}:
            if (name := f"atlas_{field}") in defaults:
                environment.setenv(get_variable_name(field), str(defaults[name]))
        yield
