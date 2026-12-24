import re
from collections.abc import Collection
from pathlib import Path

import pytest

from agent_skills_mcp.models.settings import UserSettings
from skillbuild.build import build, load_harnesses

from .atlas.tools import list_served_tools


def find_unknown_tools(text: str, served: Collection[str]) -> list[str]:
    listed = set(re.findall(r"[_/](atlas_\w+)", text))
    mentioned = set(re.findall(r"`(atlas_\w+)", text))
    return sorted((listed | mentioned - UserSettings.model_fields.keys()) - set(served))


def test_skills_and_subagents_name_only_tools_of_the_server(pytestconfig: pytest.Config, tmp_path: Path) -> None:
    """
    Arrange: the skills and the subagents that the build writes for each harness, and the tools of the server.
    Act: collect the Data Atlas tools that each file names, in its list of tools and in its text.
    Assert: the server has every one.
    """
    build(pytestconfig.rootpath, tmp_path)
    served = [f"atlas_{name}" for name in list_served_tools()]
    prose = {
        path: path.read_text(encoding="utf-8")
        for harness in load_harnesses(pytestconfig.rootpath / "catalog")
        for folder in ("skills", harness.agents.directory)
        for path in (tmp_path / harness.plugins_dir / "data-atlas" / folder).rglob("*.md")
    }

    unknown = {
        str(path.relative_to(tmp_path)): found
        for path, text in prose.items()
        if (found := find_unknown_tools(text, served))
    }

    assert prose
    assert unknown == {}
