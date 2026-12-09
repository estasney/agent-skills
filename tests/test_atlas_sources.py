import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import func, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.apache.gaps import UnreadPart, gap_report
from agent_skills_mcp.atlas.apache.mapping import Chosen
from agent_skills_mcp.atlas.claims import Claim
from agent_skills_mcp.atlas.coverage import CoverageStatus, FailReason, SkipReason
from agent_skills_mcp.atlas.precedence import Step
from agent_skills_mcp.atlas.readers import ReaderVersions, due_readers
from agent_skills_mcp.atlas.service import AtlasService, MissingRowsFile, SourcesAdded, TrackedRead
from agent_skills_mcp.atlas.sources import SourceKind, Standing, Stated, StoredTurn, standings
from agent_skills_mcp.atlas.statements import AuthorityLevel
from agent_skills_mcp.atlas.transcripts import Turn, parse_transcript
from agent_skills_mcp.atlas.units import Reader, ReaderName, ReaderVersion
from agent_skills_mcp.tools.atlas_export import gap_lines
from tests.atlas_db import Atlases, locate_project
from tests.atlas_db import plan_all as plan_with_tools
from tests.atlas_payloads import Payload, dataset
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import finding
from tests.test_atlas_export import (
    causes,
    documents_of,
    entity,
    exported,
    from_user,
    held,
    read_in,
    said_by_user,
    shop,
)
from tests.test_atlas_service import now, open_service, plan_all, rows_text, service_settings, shop_row_payloads
from tests.test_atlas_track_tools import refusal, shop_rows, write_files

MEETING = (
    "The agenda is the customer tables.\n"
    "[00:00:05] Ann Smith: We keep the customer table in crm.\r\n"
    "It holds every customer.\n"
    "Bob: Ann, is the region table there too?\n"
    "  ann smith: Yes, the region table is there.\n"
    "See you at 10:30.\n"
)


def test_a_transcript_is_stored_with_its_labels_and_its_turns() -> None:
    """
    Arrange: a transcript with a line before the first label, a label with a time, a line without a label, a
    carriage return before a line feed and one label in two spellings.
    Act: parse it twice.
    Assert: the text is unchanged but for its line ends; each labelled line starts a turn that holds the lines
    after it without a label; the line before the first label is in no turn; both parses are equal.
    """
    parsed = parse_transcript(MEETING, frozenset())
    again = parse_transcript(MEETING, frozenset())

    assert parsed.text == MEETING.replace("\r\n", "\n")
    assert parsed.turns == (Turn(2, 3, "ann smith"), Turn(4, 4, "bob"), Turn(5, 6, "ann smith"))
    assert dict(parsed.labels) == {"ann smith": "Ann Smith", "bob": "Bob"}
    assert again == parsed


@pytest.mark.parametrize(
    ("line", "label"),
    [
        pytest.param("[Alice]: Hello.", "alice", id="square brackets"),
        pytest.param("Alice (PM): Hello.", "alice", id="note in parentheses"),
        pytest.param("Smith, John: Hello.", "smith, john", id="comma"),
        pytest.param("**Alice:** Hello.", "alice", id="bold with its colon"),
        pytest.param("**Alice**: Hello.", "alice", id="bold before its colon"),
        pytest.param("00:01:02 Alice: Hello.", "alice", id="time without brackets"),
        pytest.param("one two three four five six: Hello.", "one two three four five six", id="six words"),
        pytest.param("Alice:", "alice", id="alone on its line"),
    ],
)
def test_each_label_form_starts_a_turn(line: str, label: str) -> None:
    """
    Arrange: a line of one label form.
    Act: parse it.
    Assert: the line is one turn of the label, and the text is unchanged.
    """
    parsed = parse_transcript(f"{line}\n", frozenset())

    assert parsed.turns == (Turn(1, 1, label),)
    assert parsed.text == f"{line}\n"


def test_a_label_of_seven_words_is_a_label_only_when_listed() -> None:
    """
    Arrange: a line that starts with seven words and a colon.
    Act: parse it without listed labels and with the seven words listed.
    Assert: no turn without the listing, one turn with it.
    """
    text = "a b c d e f g: Spoken.\n"

    assert parse_transcript(text, frozenset()).turns == ()
    assert parse_transcript(text, frozenset({"a b c d e f g"})).turns == (Turn(1, 1, "a b c d e f g"),)


def test_a_decomposed_accent_keeps_one_label() -> None:
    """
    Arrange: one label written with a combining accent and with a composed accent.
    Act: parse it.
    Assert: the stored text is composed, and both turns have one label.
    """
    parsed = parse_transcript("Renée: First.\nRenée: Second.\n", frozenset())

    assert parsed.text == "Renée: First.\nRenée: Second.\n"
    assert {turn.label for turn in parsed.turns} == {"renée"}


def test_a_listed_label_matches_at_any_length_and_with_any_character_before_the_grammar() -> None:
    """
    Arrange: a line that starts with a listed label of a character outside the grammar, and a line that starts
    with a listed label that holds a colon, whose first word the grammar alone takes as a label.
    Act: parse it with both labels listed.
    Assert: each line is a turn of its listed label.
    """
    text = "Q&A host #1: Welcome.\nChair: Vice: Next item.\n"

    parsed = parse_transcript(text, frozenset({"q&a host #1", "chair: vice"}))

    assert parsed.turns == (Turn(1, 1, "q&a host #1"), Turn(2, 2, "chair: vice"))
    assert dict(parsed.labels) == {"q&a host #1": "Q&A host #1", "chair: vice": "Chair: Vice"}


@pytest.mark.parametrize(
    ("line", "label"),
    [
        pytest.param("AT&T: Hello.", "at&t", id="ampersand"),
        pytest.param("R/D lead: Hello.", "r/d lead", id="slash"),
        pytest.param("2nd caller: Hello.", "2nd caller", id="digit first"),
    ],
)
def test_a_label_may_hold_an_ampersand_or_a_slash_and_start_with_a_digit(line: str, label: str) -> None:
    """
    Arrange: a line after a turn of Ann, that starts with a label that is not listed.
    Act: parse it.
    Assert: the line starts a turn of its own label.
    """
    parsed = parse_transcript(f"Ann: Hi.\n{line}\n", frozenset())

    assert parsed.turns == (Turn(1, 1, "ann"), Turn(2, 2, label))


def test_a_quote_marker_before_a_label_is_part_of_the_lead() -> None:
    """
    Arrange: lines that start with quote markers and blanks before a label.
    Act: parse them.
    Assert: each line starts a turn of its label.
    """
    parsed = parse_transcript("> Ann: Hi.\n  >> Bob: Hello.\n", frozenset())

    assert parsed.turns == (Turn(1, 1, "ann"), Turn(2, 2, "bob"))


def registered(path: Path, text: str, call_tool: ToolCaller, project: str, speakers: Payload) -> str:
    """Write the transcript and register it with the listed speakers."""
    path.write_text(text, encoding="utf-8")
    return call_tool("atlas_track_transcript", {"project": project, "path": str(path), "speakers": speakers})


def test_a_label_of_any_script_gives_a_person_of_its_letters_and_two_label_keys_give_two_persons(
    tmp_path: Path, data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a transcript with labels in Chinese and Cyrillic script, and labels that differ in an accent or in a
    full stop.
    Act: register it.
    Assert: each label gives a person that keeps each of its letters and digits, and no two labels give one person.
    """
    text = "李明: 我们开始\nОльга: да\nJosé: Hola.\nJos: Hallo.\nDr. Ng: Hello.\nDr Ng: Hi.\n"

    result = registered(tmp_path / "meeting.txt", text, call_tool, locate_project(call_tool, data_dir), {})

    with Atlases() as atlases, atlases.open(data_dir).reader.connect() as connection:
        turns = connection.execute(select(orm.Turn.first_line, orm.Turn.person).order_by(orm.Turn.first_line)).all()
    assert [person for _, person in turns] == [
        "person:李明",
        "person:ольга",
        "person:josé",
        "person:jos",
        "person:dr.-ng",
        "person:dr-ng",
    ]
    assert "with 6 speakers" in result


def test_a_listed_label_that_no_line_has_keeps_its_person_role_and_authority_and_is_named(
    tmp_path: Path, data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a transcript of Ann, and the user's words on Carol, who says nothing in it.
    Act: register it.
    Assert: Carol is a declared person with the role and authority of the user, and the result names her label.
    """
    carol = {"role": "Data steward", "authority": "authoritative"}

    result = registered(
        tmp_path / "meeting.txt", "Ann: Hi.\n", call_tool, locate_project(call_tool, data_dir), {"Carol": carol}
    )

    with Atlases() as atlases, atlases.open(data_dir).reader.connect() as connection:
        names = dict(connection.execute(select(orm.Person.person, orm.Person.name)).all())
        roles = connection.execute(select(orm.PersonRole.person, orm.PersonRole.role)).all()
        authorities = connection.execute(select(orm.Authority.person, orm.Authority.authority)).all()
    assert names == {"person:ann": "Ann", "person:carol": "Carol"}
    assert [tuple(role) for role in roles] == [("person:carol", "Data steward")]
    assert [tuple(found) for found in authorities] == [("person:carol", "authoritative")]
    assert result.splitlines()[-2:] == ["Listed labels that no line has, recorded with their persons:", "  Carol"]


def test_a_label_whose_person_declaration_a_person_rejected_ends_the_turn_and_speaks_in_no_turn(
    tmp_path: Path, data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a registered transcript of Ann and Bob, and a person who rejects the declaration of Bob.
    Act: register a new revision of it, with a role for Bob.
    Assert: the new revision is stored with its reading and coverage; Ann's turn ends before Bob's label, whose
    lines belong to no turn; the result names Bob's label and the reason.
    """
    project = locate_project(call_tool, data_dir)
    path = tmp_path / "meeting.txt"
    registered(path, "Ann: Hi.\nBob: Hello.\n", call_tool, project, {})
    with Atlases() as atlases, atlases.open(data_dir).reader.connect() as connection:
        bob = connection.scalar(select(orm.Person.claim).where(orm.Person.person == "person:bob"))
    rejected = {"outcome": "rejected", "claim": bob, "reason": "wrong_thing"}
    call_tool("atlas_record_verdicts", {"project": project, "judgments": [rejected], "person": "jane-doe"})

    result = registered(path, "Ann: Hi.\nMore.\nBob: Hello.\nAgain.\n", call_tool, project, {"Bob": {"role": "Lead"}})

    with Atlases() as atlases, atlases.open(data_dir).reader.connect() as connection:
        [revision] = connection.scalars(
            select(orm.Document.revision).where(
                orm.Document.document == "transcript:meeting/meeting.txt", orm.Document.text.contains("Again.")
            )
        ).all()
        turns = connection.execute(
            select(orm.Turn.first_line, orm.Turn.last_line, orm.Turn.person).where(orm.Turn.revision == revision)
        ).all()
        roles = connection.execute(select(orm.PersonRole.person)).all()
    coverage = call_tool("atlas_coverage", {"project": project})
    assert [tuple(turn) for turn in turns] == [(1, 2, "person:ann")]
    assert roles == []
    assert "read transcript:meeting/meeting.txt" in coverage
    assert result.splitlines()[-2:] == [
        "Labels whose lines belong to no turn:",
        "  Bob: person:bob, its person is not declared: a person rejected the declaration",
    ]


def test_the_latest_role_and_authority_in_force_of_each_person_are_its_standing() -> None:
    """
    Arrange: claims of the user that give Ann a role and an authority, then another role and authority.
    Act: take the standing of each person.
    Assert: Ann has the later role and authority, each with the claim that states it, whatever the order of the
    claims.
    """
    claims = [
        said_by_user({"kind": "person_role", "subject": "person:ann", "role": "Analyst"}, 1),
        said_by_user({"kind": "authority", "subject": "person:ann", "authority": "authoritative"}, 1),
        said_by_user({"kind": "person_role", "subject": "person:ann", "role": "Data engineer"}, 2),
        said_by_user({"kind": "authority", "subject": "person:ann", "authority": "informed"}, 2),
    ]

    assert standings(reversed(claims)) == {
        "person:ann": Standing(
            None, Stated("Data engineer", claims[2].id), Stated(AuthorityLevel.informed, claims[3].id)
        )
    }


def test_a_registered_transcript_keeps_its_labels_maps_two_labels_to_one_person_and_cites_its_speaker(
    tmp_path: Path, data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a transcript file, a tracked system crm, and the user's words: the labels Ann Smith and Ann name one
    person, a data engineer with authority.
    Act: register the transcript, plan it, claim its task, submit a dataset that Ann's first turn states, and look
    up the dataset.
    Assert: the store holds the text with its labels; the turns name the persons; the persons are declared with
    the labels as names; the role and authority are the user's statements; the result lists each speaker with its
    person and turn count; the citation names the speaker with the role and authority.
    """
    path = tmp_path / "files" / "meeting.txt"
    path.parent.mkdir()
    path.write_text(MEETING + "Ann: Done.\n", encoding="utf-8")
    base = {"project": locate_project(call_tool, data_dir)}
    call_tool("atlas_track_source", {**base, "name": "crm"})
    ann = {"person": "person:ann", "role": "Data engineer", "authority": "authoritative"}

    registered = call_tool(
        "atlas_track_transcript",
        {**base, "path": str(path), "speakers": {"Ann Smith": ann, "Ann": {"person": "person:ann"}}},
    )
    plan_with_tools(call_tool, base)
    call_tool("atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "m"})
    quote = "We keep the customer table in crm."
    finding_payload = finding({"kind": "dataset", "ref": dataset("crm", "customer")}, 2, quote)
    call_tool("atlas_submit_findings", {**base, "task_id": 1, "findings": [finding_payload]})
    about = call_tool("atlas_about", {"key": "dataset:crm/customer"})

    with Atlases() as atlases, atlases.open(data_dir).reader.connect() as connection:
        [(revision, text)] = connection.execute(
            select(orm.Document.revision, orm.Document.text).where(
                orm.Document.document == "transcript:meeting/meeting.txt"
            )
        ).all()
        turns = connection.execute(select(orm.Turn.first_line, orm.Turn.last_line, orm.Turn.person)).all()
        names = dict(connection.execute(select(orm.Person.person, orm.Person.name)).all())
        roles = connection.execute(select(orm.PersonRole.person, orm.PersonRole.role)).all()
        authorities = connection.execute(select(orm.Authority.person, orm.Authority.authority)).all()
    assert text == (MEETING + "Ann: Done.\n").replace("\r\n", "\n")
    assert [tuple(turn) for turn in turns] == [
        (2, 3, "person:ann"),
        (4, 4, "person:bob"),
        (5, 6, "person:ann"),
        (7, 7, "person:ann"),
    ]
    assert names == {"person:ann": "Ann Smith", "person:bob": "Bob"}
    assert [tuple(role) for role in roles] == [("person:ann", "Data engineer")]
    assert [tuple(found) for found in authorities] == [("person:ann", "authoritative")]
    assert registered.splitlines() == [
        f"Tracked transcript:meeting and stored transcript:meeting/meeting.txt@{revision} with 3 speakers. Call "
        "atlas_map, then atlas_plan, to extract it.",
        "  Ann Smith: person:ann, 2 turns",
        "  Bob: person:bob, 1 turns",
        "  Ann: person:ann, 1 turns",
    ]
    assert "said by Ann Smith (Data engineer, authoritative)" in about


def test_an_authority_from_an_agent_is_refused_and_from_the_user_is_kept(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a declared person.
    Act: declare an authority for the person with a document as the origin, then with the user as the origin.
    Assert: the first is refused; the second is kept.
    """
    base = {"project": locate_project(call_tool, data_dir)}
    statement = {"kind": "authority", "subject": "person:ann", "authority": "informed"}
    common = {**base, "content": "Ann decides the customer model.", "agent": "Claude", "model": "opus"}
    call_tool(
        "atlas_declare",
        {**common, "statements": [{"kind": "person", "ref": "person:ann", "name": "Ann"}], "origin": "user"},
    )

    from_document = refusal(call_tool, "atlas_declare", {**common, "statements": [statement], "origin": "a wiki page"})
    call_tool("atlas_declare", {**common, "statements": [statement], "origin": "user"})

    with Atlases() as atlases, atlases.open(data_dir).reader.connect() as connection:
        kept = connection.execute(select(orm.Authority.person, orm.Authority.authority)).all()
    assert "only the user states an authority" in from_document
    assert [tuple(found) for found in kept] == [("person:ann", "informed")]


def spoken_by(person: str, minutes: int) -> Claim:
    """A description of the customer table in the first two lines of a transcript, recorded at the minute."""
    payload: Payload = {"kind": "description", "subject": dataset("crm", "public", "customer"), "text": person}
    return read_in(payload, f"transcript:sync/{person}.txt", minutes=minutes)


def test_the_authoritative_speaker_gives_the_single_value_when_the_earlier_steps_are_equal() -> None:
    """
    Arrange: two descriptions of one dataset by agents, each in a transcript passage, the earlier spoken
    by an informed person and the later by an authoritative one; both persons declared by the user.
    Act: export.
    Assert: the authoritative speaker's description is the value, the other claim is listed as a conflict decided by
    the authority step, and the evidence of the value is linked to its speaker, who is a person entity with the
    authority.
    """
    people = [
        from_user({"kind": "person", "ref": "person:ann", "name": "Ann"}),
        from_user({"kind": "person", "ref": "person:bob", "name": "Bob"}),
        from_user({"kind": "authority", "subject": "person:ann", "authority": "authoritative"}),
        from_user({"kind": "authority", "subject": "person:bob", "authority": "informed"}),
    ]
    by_bob, by_ann = spoken_by("bob", 1), spoken_by("ann", 2)
    claims = [*(held(claim) for claim in (*shop(), *people)), held(by_bob), held(by_ann)]
    documents = [replace(found, kind=SourceKind.transcript) for found in documents_of(claims)]
    turns = [
        StoredTurn(found.document, found.revision, 1, 2, f"person:{found.document.split('/')[1].removesuffix('.txt')}")
        for found in documents
    ]

    export = exported(*claims, documents=documents, turns=turns)

    assert entity(export, "dataset:crm/public/customer").attributes["description"] == "ann"
    assert causes(export) == {by_bob.id: Chosen(by_ann.id, Step.authority)}
    assert entity(export, "person:ann").type_name == "dataatlas_person"
    assert entity(export, "person:ann").attributes["authority"] == "authoritative"
    assert entity(export, "person:ann").attributes["name"] == "Ann"
    assert [
        (relationship.end1.unique_attributes["qualifiedName"], relationship.end2.unique_attributes["qualifiedName"])
        for relationship in export.relationships
        if relationship.type_name == "dataatlas_evidence_speakers"
    ] == [(by_ann.id, "person:ann")]


def test_a_document_source_outside_any_repo_is_read_into_documents_with_tasks(
    tmp_path: Path, data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a folder of notes with a markdown file, a text file in an excluded folder, and a file of a kind that
    the code does not know.
    Act: track the folder as a document source and a file of the kind wiki, read the tracked sources, map.
    Assert: each read file is a document of its source's kind below the source key, the excluded folder is not
    read, and the map lists the documents for a plan.
    """
    notes = write_files(tmp_path / "notes", {"terms.md": "# Terms\nChurn is a lost customer.\n", "build/x.md": "x\n"})
    wiki = write_files(tmp_path / "export", {"page.html": "<p>Revenue is money in.</p>\n"}) / "page.html"
    base = {"project": locate_project(call_tool, data_dir)}

    tracked = call_tool("atlas_track_documents", {**base, "path": str(notes)})
    call_tool("atlas_track_documents", {**base, "path": str(wiki), "name": "wiki", "kind": "wiki"})
    read = call_tool("atlas_read_tracked", base)
    listed = call_tool("atlas_map", base)

    with Atlases() as atlases, atlases.open(data_dir).reader.connect() as connection:
        kinds = dict(connection.execute(select(orm.Document.document, orm.Document.kind)).all())
    assert tracked == f"Tracked documents:notes of the kind document at {notes}. Nothing was read."
    assert kinds == {"documents:notes/terms.md": "document", "documents:wiki/page.html": "wiki"}
    assert "documents:notes: read 1 files" in read
    assert [line.split(" ")[0] for line in listed.splitlines()] == [
        "documents:notes/terms.md",
        "documents:wiki/page.html",
    ]


def test_a_document_source_inside_a_tracked_repo_or_of_a_kind_with_its_own_reader_is_refused(
    tmp_path: Path, data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a tracked repo with a docs folder.
    Act: track the docs folder as a document source, and another folder with the kind transcript.
    Assert: both are refused with the reason.
    """
    repo = write_files(tmp_path / "shop", {"docs/a.md": "a\n"})
    other = write_files(tmp_path / "other", {"b.md": "b\n"})
    base = {"project": locate_project(call_tool, data_dir)}
    call_tool("atlas_track_repo", {**base, "path": str(repo), "files": ["docs/a.md"]})

    inside = refusal(call_tool, "atlas_track_documents", {**base, "path": str(repo / "docs")})
    own_reader = refusal(call_tool, "atlas_track_documents", {**base, "path": str(other), "kind": "transcript"})

    assert "is inside the tracked repo codebase:shop" in inside
    assert "the kind transcript has a reader of its own" in own_reader


def test_coverage_lists_each_part_of_a_repo_with_its_status_and_the_gap_report_lists_the_unread(
    tmp_path: Path, data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a repo with a chosen SQL file, a chosen file that is not text, a file that no pattern names and an
    excluded folder; a system whose rows file is missing.
    Act: track it, read it, list its coverage and the gap report.
    Assert: the counts come first, then each part by status with its reason; the excluded folder is skipped as
    excluded; the gap report lists each part that was not read.
    """
    root = write_files(tmp_path / "etl", {"load.sql": "select 1\n", "notes.txt": "n\n", "tests/t.sql": "select 2\n"})
    (root / "blob.sql").write_bytes(b"\x00\xff")
    base = {"project": locate_project(call_tool, data_dir)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": ["load.sql", "blob.sql"]})
    call_tool("atlas_track_source", {**base, "name": "shop", "catalog_path": str(tmp_path / "shop.jsonl")})
    call_tool("atlas_read_tracked", base)

    coverage = call_tool("atlas_coverage", base)
    gaps = call_tool("atlas_export_gaps", {})

    assert coverage.splitlines() == [
        "read 1, skipped 2, failed 2",
        "codebase:etl:",
        "  read codebase:etl/load.sql",
        "  skipped codebase:etl/notes.txt (not_selected)",
        "  skipped codebase:etl/tests/ (excluded)",
        "  failed codebase:etl/blob.sql (not_text)",
        "system:shop:",
        "  failed catalog/shop/rows.jsonl (missing)",
    ]
    assert gaps.splitlines()[-5:] == [
        "source parts not read:",
        "  codebase:etl codebase:etl/blob.sql: failed not_text",
        "  codebase:etl codebase:etl/notes.txt: skipped not_selected",
        "  codebase:etl codebase:etl/tests/: skipped excluded",
        "  system:shop catalog/shop/rows.jsonl: failed missing",
    ]


def test_an_untracked_source_leaves_the_coverage_and_the_gap_report(
    tmp_path: Path, data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a read repo with a file that no pattern names, and a tracked system whose rows file is missing.
    Act: untrack the repo, then list the coverage and the gap report.
    Assert: both list the parts of the system only.
    """
    root = write_files(tmp_path / "etl", {"load.sql": "select 1\n", "notes.txt": "n\n"})
    base = {"project": locate_project(call_tool, data_dir)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": ["load.sql"]})
    call_tool("atlas_track_source", {**base, "name": "shop", "catalog_path": str(tmp_path / "shop.jsonl")})
    call_tool("atlas_read_tracked", base)

    call_tool("atlas_untrack", {**base, "key": "codebase:etl"})
    coverage = call_tool("atlas_coverage", base)
    gaps = call_tool("atlas_export_gaps", {})

    assert coverage.splitlines() == [
        "read 0, skipped 0, failed 1",
        "system:shop:",
        "  failed catalog/shop/rows.jsonl (missing)",
    ]
    assert gaps.splitlines()[-2:] == ["source parts not read:", "  system:shop catalog/shop/rows.jsonl: failed missing"]
    assert "codebase:etl" not in gaps


def test_the_gap_report_part_names_each_unread_part_with_its_reason() -> None:
    """
    Arrange: an export of the shop and two parts that the latest read did not read.
    Act: write the gap report lines.
    Assert: its last part lists both, in source and part order, each with its status and reason.
    """
    export = exported(*(held(claim) for claim in shop()))
    unread = [
        UnreadPart("codebase:etl", "codebase:etl/tests/", CoverageStatus.skipped, SkipReason.excluded),
        UnreadPart("codebase:etl", "codebase:etl/blob.sql", CoverageStatus.failed, FailReason.not_text),
    ]

    lines = gap_lines(gap_report(export, (), (), unread, ()))

    assert lines[-3:] == [
        "source parts not read:",
        "  codebase:etl codebase:etl/blob.sql: failed not_text",
        "  codebase:etl codebase:etl/tests/: skipped excluded",
    ]


def test_an_unknown_kind_is_exported_as_given_and_comes_after_code(data_dir: Path) -> None:
    """
    Arrange: two descriptions of one dataset by agents, the earlier in a document of the kind wiki, the later in a
    code file.
    Act: export.
    Assert: the source of the wiki document has the kind wiki, and the description from code wins.
    """
    subject = dataset("crm", "public", "customer")
    in_wiki = read_in({"kind": "description", "subject": subject, "text": "From the wiki."}, "documents:w/a.html")
    in_code = read_in({"kind": "description", "subject": subject, "text": "From code."}, "codebase:etl/a.py", minutes=5)
    in_wiki_too = read_in({"kind": "dataset", "ref": dataset("crm", "public", "orders")}, "documents:w/a.html")
    claims = [*(held(claim) for claim in shop()), held(in_wiki), held(in_wiki_too), held(in_code)]
    documents = [
        replace(found, kind="wiki") if found.document == "documents:w/a.html" else found
        for found in documents_of(claims)
    ]

    export = exported(*claims, documents=documents)

    assert entity(export, "dataset:crm/public/customer").attributes["description"] == "From code."
    assert entity(export, "source:documents:w/a.html").attributes["kind"] == "wiki"


def counts(service: AtlasService) -> tuple[dict[str, str | None], int]:
    """The state of each claim, and the count of readings."""
    with service.writer.connect() as connection:
        states = dict(connection.execute(select(orm.Claim.id, orm.Claim.state)).all())
        readings = connection.execute(select(func.count()).select_from(orm.Reading)).scalar_one()
    return states, readings


def read_all(service: AtlasService) -> list[TrackedRead]:
    match service.select_tracked(None):
        case list() as items:
            return service.read_tracked(items, now())
        case refused:
            raise AssertionError(refused)


def test_a_second_build_on_unchanged_sources_adds_and_removes_nothing(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a tracked repo with a SQL file and a tracked system whose rows file was imported, all planned.
    Act: read the tracked sources again with the same reader versions.
    Assert: no claim is added or removed, no state changes, no reading is written, nothing waits for a plan.
    """
    service = open_service(tmp_path, atlas_databases)
    root = write_files(tmp_path / "etl", {"load.sql": "select 1\n"})
    rows = tmp_path / "shop.jsonl"
    rows.write_text(shop_rows(), encoding="utf-8")
    service.track_repo(root, None, ["load.sql"], None, now())
    service.track_source("shop", rows, None, now())
    read_all(service)
    plan_all(service)
    before = counts(service)

    again = read_all(service)

    assert counts(service) == before
    assert again == [
        TrackedRead("codebase:etl", SourcesAdded(files=1, not_text=0, unreadable=0, gone=0), 0),
        TrackedRead("system:shop", MissingRowsFile(rows), 0),
    ]
    assert service.unplanned() == []


def test_a_new_reader_version_reads_its_parts_again_and_an_unchanged_version_does_not(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: a tracked repo with a SQL file and a tracked system whose rows file was imported, all planned.
    Act: read the tracked sources with a new extractor version, then with a new catalog import version.
    Assert: the new extractor version reads the SQL file and the view definition again, so they wait for a plan,
    and the claims keep their states; the new catalog import version imports the stored rows file again; a
    read after them with the same versions reads nothing again.
    """
    first = open_service(tmp_path, atlas_databases)
    root = write_files(tmp_path / "etl", {"load.sql": "select 1\n"})
    rows = tmp_path / "shop.jsonl"
    rows.write_text(rows_text(shop_row_payloads()), encoding="utf-8")
    first.track_repo(root, None, ["load.sql"], None, now())
    first.track_source("shop", rows, None, now())
    read_all(first)
    plan_all(first)
    states = counts(first)[0]
    current = ReaderVersions()
    newer = ReaderVersions(extractor=current.extractor + 1)
    newer_extractor = AtlasService(first.writer, service_settings(), first.project, newer)
    newer_import = AtlasService(
        first.writer,
        service_settings(),
        first.project,
        ReaderVersions(extractor=newer.extractor, catalog_import=current.catalog_import + 1),
    )

    by_extractor = read_all(newer_extractor)
    waiting = [found.document for found in newer_extractor.unplanned()]
    by_import = read_all(newer_import)
    once_more = read_all(newer_import)

    assert [(read.key, read.again) for read in by_extractor] == [("codebase:etl", 0), ("system:shop", 1)]
    assert waiting == ["catalog/shop/definitions/dataset/crm/active_customer.sql", "codebase:etl/load.sql"]
    assert counts(newer_extractor)[0] == states
    assert [(read.key, read.again) for read in by_import] == [("codebase:etl", 0), ("system:shop", 1)]
    assert [read.again for read in once_more] == [0, 0]


def test_a_reader_version_names_the_digest_of_its_files() -> None:
    """
    Arrange: the digest history of each reader, kept beside this test.
    Act: hash the files of each reader.
    Assert: the digest of the current version of each reader, the reasoner's prompt included, is the digest of its
    files, and no two versions of a reader share a digest. A change to a reader thus needs a new version and a new
    history line.
    """
    history = json.loads((Path(__file__).parent / "reader_versions.json").read_text(encoding="utf-8"))
    server = Path(__file__).parent.parent / "catalog" / "server" / "src" / "agent_skills_mcp" / "atlas"
    agents = Path(__file__).parent.parent / "catalog" / "agents"
    files = {
        ReaderName.catalog_import.value: (server / "catalog.py", server / "units.py"),
        ReaderName.extractor.value: (agents / "atlas-extractor.md.j2", server / "units.py"),
        ReaderName.transcript_parser.value: (server / "transcripts.py", server / "units.py"),
        "atlas-reasoner": (agents / "atlas-reasoner.md.j2",),
    }
    current = ReaderVersions()
    current_versions = {
        **{reader.value: current.current(reader).version for reader in ReaderName},
        "atlas-reasoner": current.reasoner,
    }

    digests = {
        reader: hashlib.sha256(b"".join(f"{path.name}\n".encode() + path.read_bytes() for path in paths)).hexdigest()
        for reader, paths in files.items()
    }
    recorded = {reader: {entry["version"]: entry["digest"] for entry in history[reader]} for reader in files}

    assert {reader: recorded[reader][current_versions[reader]] for reader in files} == digests
    assert all(len(set(versions.values())) == len(versions) for versions in recorded.values())
    assert all(sorted(versions) == list(range(1, len(versions) + 1)) for versions in recorded.values())


def test_a_reader_that_a_kind_gained_after_a_reading_is_due_and_the_parser_keeps_its_version() -> None:
    """
    Arrange: a reading of a transcript that recorded only the transcript parser, at version 1, and current
    versions with a newer parser.
    Act: take the readers of the stored text read again, and the readers due.
    Assert: the extractor joins at its current version and is due; the parser keeps version 1 and is not due.
    """
    recorded = (ReaderVersion(reader=ReaderName.transcript_parser, version=1),)
    current = ReaderVersions(extractor=1, transcript_parser=2)

    renewed = current.renewed(SourceKind.transcript, Reader.agent, recorded)

    assert renewed == (
        ReaderVersion(reader=ReaderName.transcript_parser, version=1),
        ReaderVersion(reader=ReaderName.extractor, version=1),
    )
    assert due_readers(recorded, renewed) == (ReaderName.extractor,)
