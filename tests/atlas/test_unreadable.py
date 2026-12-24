from collections.abc import Callable
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.tools.extraction import mark

from .files import survey_files
from .ranges import lease_next_range
from .tools import run_tool


@pytest.mark.parametrize(("name", "text", "directive"), [("a/f.txt", "see ledger\n", "text=ledger")])
@pytest.mark.parametrize("said", ["is there, but this server cannot read it"])
def test_a_mark_in_an_unreadable_file_is_refused_with_its_name(
    user_path: Path, close_path: Callable[[Path], Callable[[], None]], name: str, text: str, directive: str, said: str
) -> None:
    """
    Arrange: a leased range whose file is closed after the lease.
    Act: mark a name in the range.
    Assert: the call is refused with a line that names the file.
    """
    settings, location = survey_files(user_path, {name: text})
    leased = lease_next_range(settings).range
    close_path(location / name)

    with pytest.raises(Refusal, match=said) as refused:
        run_tool(settings, mark, leased, [directive])

    assert refused.value.wrong == f"{location / name} {said}"
