from pathlib import Path

from agent_skills_mcp.atlas.transcripts import Attendee, Turn, parse_transcript
from tests.atlas_db import locate_project
from tests.conftest import ToolCaller


def meeting() -> str:
    return (
        "Attendees: Lena Ortiz (Sales lead), Pavel Kim (Finance controller) and Rosa Imai\n"
        "Lena: An order counts when it ships.\n"
        "Pavel Kim: Revenue is booked at the invoice.\n"
        "Rosa Imai: Agreed.\n"
    )


def test_a_labelled_line_that_lists_the_speakers_is_a_header_and_not_a_turn() -> None:
    """
    Arrange: a transcript whose first line lists its speakers after a label, two of them with a role in parentheses.
    Act: parse it.
    Assert: the header line starts no turn and its label is no speaker; each name of it is an attendee with its
    role, tied to the speaker that it names by the whole name or the first word.
    """
    parsed = parse_transcript(meeting(), frozenset())

    assert parsed.turns == (Turn(2, 2, "lena"), Turn(3, 3, "pavel kim"), Turn(4, 4, "rosa imai"))
    assert list(parsed.labels) == ["lena", "pavel kim", "rosa imai"]
    assert parsed.attendees == (
        Attendee(1, "Lena Ortiz (Sales lead)", "Lena Ortiz", "Sales lead", "lena"),
        Attendee(1, "Pavel Kim (Finance controller)", "Pavel Kim", "Finance controller", "pavel kim"),
        Attendee(1, "Rosa Imai", "Rosa Imai", None, "rosa imai"),
    )


def test_a_labelled_line_of_prose_or_of_names_that_do_not_speak_stays_a_turn() -> None:
    """
    Arrange: a transcript with a note of prose and a list of names of which none speaks.
    Act: parse it.
    Assert: both lines start turns of their labels, and no line is a header.
    """
    parsed = parse_transcript("Note: the call ran long.\nGuests: Omar, Ines\nLena: Hello.\n", frozenset())

    assert [turn.label for turn in parsed.turns] == ["note", "guests", "lena"]
    assert parsed.attendees == ()


def test_the_registration_records_each_name_of_a_header_as_a_person_with_its_role(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the transcript with a header line.
    Act: register it.
    Assert: no person is named after the label of the header; Lena Ortiz is the speaker Lena, with her role and her
    full name, each cited on the header line; Pavel Kim has his role.
    """
    path = tmp_path / "meeting.txt"
    path.write_text(meeting(), encoding="utf-8")
    project = locate_project(call_tool, tmp_path)

    registered = call_tool("atlas_track_transcript", {"project": project, "path": str(path)})
    persons = call_tool(
        "atlas_query", {"sql": "select key from thing where kind = :kind", "parameters": {"kind": "person"}}
    )
    lena = call_tool("atlas_about", {"key": "person:lena"})
    pavel = call_tool("atlas_about", {"key": "person:pavel-kim"})

    assert "person:attendees" not in registered
    assert "person:attendees" not in persons
    assert "line 1 Lena Ortiz: person:lena, role 'Sales lead'" in registered
    assert '#L1-L1 (transcript) "Lena Ortiz (Sales lead)"' in next(
        line for line in lena.splitlines() if line.startswith("person:lena has the role 'Sales lead'")
    )
    assert "#L1-L1 (transcript)" in next(
        line for line in lena.splitlines() if line.startswith("person:lena is named 'Lena Ortiz'")
    )
    assert "person:pavel-kim has the role 'Finance controller'" in pavel


def test_a_role_that_the_user_gives_wins_over_the_role_of_a_header(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the transcript with a header line that gives Lena the role Sales lead.
    Act: register it, and the user gives the label Lena the role Head of sales.
    Assert: Lena has the role that the user gave, and no role from the header.
    """
    path = tmp_path / "meeting.txt"
    path.write_text(meeting(), encoding="utf-8")
    project = locate_project(call_tool, tmp_path)

    call_tool(
        "atlas_track_transcript",
        {"project": project, "path": str(path), "speakers": {"Lena": {"role": "Head of sales"}}},
    )
    lena = call_tool("atlas_about", {"key": "person:lena"})

    assert "person:lena has the role 'Head of sales'" in lena
    assert "Sales lead'" not in lena
