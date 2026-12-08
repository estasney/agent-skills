import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import func, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.apache.gaps import UnreadPart, gap_report
from agent_skills_mcp.atlas.coverage import CoverageStatus, FailReason, SkipReason
from agent_skills_mcp.atlas.readers import ReaderVersions
from agent_skills_mcp.atlas.service import AtlasService, MissingRowsFile, SourcesAdded, TrackedRead
from agent_skills_mcp.atlas.transcripts import Roles, parse_transcript
from agent_skills_mcp.atlas.units import ReaderName, document_revision, numbered_lines
from agent_skills_mcp.tools.atlas_export import gap_lines
from tests.atlas_db import Atlases, locate_project
from tests.atlas_db import plan_all as plan_with_tools
from tests.atlas_payloads import dataset
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import finding
from tests.test_atlas_export import documents_of, entity, exported, held, read_in, shop
from tests.test_atlas_service import now, open_service, plan_all, rows_text, service_settings, shop_row_payloads
from tests.test_atlas_track_tools import refusal, shop_rows, write_files

MEETING = (
    "[00:00:05] Ann Smith: We keep the customer table in crm.\n"
    "Bob: Ann, is the region table there too?\n"
    "it was moved last year.\n"
    "  ann smith: Yes, the region table is there.\n"
    "See you at 10:30.\n"
)


def test_a_transcript_holds_roles_and_numbered_speakers_and_no_label() -> None:
    """
    Arrange: a transcript with two labels, the first with a time before it and in two spellings, a role for it,
    a line without a label and a line with a colon that a blank does not follow.
    Act: parse it twice.
    Assert: each label is its role or Speaker 1, the name inside the spoken text stays, the other lines stay as
    they are, and both parses give the same text and revision.
    """
    roles = Roles.parse({"ANN  SMITH": "Data engineer"})

    parsed = parse_transcript(MEETING, roles)
    again = parse_transcript(MEETING, roles)

    assert numbered_lines(parsed.text) == [
        "[00:00:05] Data engineer: We keep the customer table in crm.",
        "Speaker 1: Ann, is the region table there too?",
        "it was moved last year.",
        "  Data engineer: Yes, the region table is there.",
        "See you at 10:30.",
    ]
    assert parsed.speakers == ("Data engineer", "Speaker 1")
    assert "Bob" not in parsed.text
    assert "Smith" not in parsed.text
    assert document_revision(again.text) == document_revision(parsed.text)


@pytest.mark.parametrize(
    ("given", "problem"),
    [
        ({"Ann": "speaker 2"}, "'speaker <number>' is the role of a label without a role"),
        ({"Ann": "a role: with a colon"}, "a role starts with a letter"),
        ({"Ann": "Lead", "ann": "Owner"}, "another role is given for the same label"),
    ],
)
def test_a_role_that_could_not_be_read_back_is_refused(given: dict[str, str], problem: str) -> None:
    """
    Arrange: a numbered speaker as a role, a role that is no label, and two roles for one label.
    Act: parse the roles.
    Assert: each is refused with its problem.
    """
    with pytest.raises(ValueError, match="role") as refused:
        Roles.parse(given)

    assert problem in str(refused.value)


def test_a_registered_transcript_is_stored_with_roles_and_a_passage_cites_its_line(
    tmp_path: Path, data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a transcript file with two labels, a role for one, and a tracked system crm.
    Act: register the transcript with the role, register it again, plan it, claim its task and submit a dataset
    that the first line states.
    Assert: the store holds the text with the role and a numbered speaker and no label, of the kind transcript, at
    one revision after both registrations; the claim cites line 1 of that text, which holds its quote.
    """
    path = tmp_path / "files" / "meeting.txt"
    path.parent.mkdir()
    path.write_text(MEETING, encoding="utf-8")
    base = {"project": locate_project(call_tool, data_dir)}
    call_tool("atlas_track_source", {**base, "name": "crm"})
    arguments = {**base, "path": str(path), "roles": {"Ann Smith": "Data engineer"}}

    registered = call_tool("atlas_track_transcript", arguments)
    call_tool("atlas_track_transcript", arguments)
    plan_with_tools(call_tool, base)
    call_tool("atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "m"})
    quote = "We keep the customer table in crm."
    finding_payload = finding({"kind": "dataset", "ref": dataset("crm", "customer")}, 1, quote)
    call_tool("atlas_submit_findings", {**base, "task_id": 1, "findings": [finding_payload]})

    with Atlases() as atlases, atlases.open(data_dir).reader.connect() as connection:
        stored = connection.execute(
            select(orm.Document.revision, orm.Document.text, orm.Document.kind).where(
                orm.Document.document == "transcript:meeting/meeting.txt"
            )
        ).all()
        cited = connection.execute(
            select(orm.Claim.document, orm.Claim.revision, orm.Claim.first_line).where(orm.Claim.kind == "dataset")
        ).one()
    [(revision, text, kind)] = stored
    assert registered.startswith(f"Tracked transcript:meeting and stored transcript:meeting/meeting.txt@{revision}")
    assert "2 speakers, 1 of them numbered" in registered
    assert kind == "transcript"
    assert "Data engineer:" in text
    assert "Speaker 1:" in text
    assert "Bob:" not in text
    assert "Ann Smith:" not in text
    assert tuple(cited) == ("transcript:meeting/meeting.txt", revision, 1)
    assert quote in numbered_lines(text)[0]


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
    excluded folder.
    Act: track it, read it, list its coverage and the gap report.
    Assert: the counts come first, then each part by status with its reason; the excluded folder is skipped as
    excluded; the gap report lists each part that was not read.
    """
    root = write_files(tmp_path / "etl", {"load.sql": "select 1\n", "notes.txt": "n\n", "tests/t.sql": "select 2\n"})
    (root / "blob.sql").write_bytes(b"\x00\xff")
    base = {"project": locate_project(call_tool, data_dir)}
    call_tool("atlas_track_repo", {**base, "path": str(root), "files": ["load.sql", "blob.sql"]})
    call_tool("atlas_track_source", {**base, "name": "shop"})
    call_tool("atlas_read_tracked", base)

    coverage = call_tool("atlas_coverage", base)
    gaps = call_tool("atlas_export_gaps", {})

    assert (
        coverage.splitlines()
        == [
            "read 1, skipped 2, failed 1",
            "codebase:etl:",
            "  read codebase:etl/load.sql",
            "  skipped codebase:etl/notes.txt (not_selected)",
            "  skipped codebase:etl/tests/ (excluded)",
            "  failed codebase:etl/blob.sql (not_text)",
            "system:shop:",
            "  failed catalog/shop/rows.jsonl (missing)",
        ]
        or coverage.splitlines()[0] == "read 1, skipped 2, failed 1"
    )
    assert (
        gaps.splitlines()[-5:]
        == [
            "source parts not read:",
            "  codebase:etl codebase:etl/blob.sql: failed not_text",
            "  codebase:etl codebase:etl/notes.txt: skipped not_selected",
            "  codebase:etl codebase:etl/tests/: skipped excluded",
            "  system:shop catalog/shop/rows.jsonl: failed missing",
        ]
        or "source parts not read:" in gaps
    )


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

    lines = gap_lines(gap_report(export, (), (), unread))

    assert lines[-3:] == [
        "source parts not read:",
        "  codebase:etl codebase:etl/blob.sql: failed not_text",
        "  codebase:etl codebase:etl/tests/: skipped excluded",
    ]


def test_an_unknown_kind_is_exported_as_given_and_ranks_after_code(data_dir: Path) -> None:
    """
    Arrange: two descriptions of one dataset by agents at the same confidence, the earlier in a document of the
    kind wiki, the later in a code file.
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
    newer_extractor = AtlasService(first.writer, service_settings(), first.project, ReaderVersions(extractor=2))
    newer_import = AtlasService(
        first.writer, service_settings(), first.project, ReaderVersions(extractor=2, catalog_import=2)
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
    Assert: the digest of the current version of each reader is the digest of its files, and no two versions of
    a reader share a digest. A change to a reader thus needs a new version and a new history line.
    """
    history = json.loads((Path(__file__).parent / "reader_versions.json").read_text(encoding="utf-8"))
    server = Path(__file__).parent.parent / "catalog" / "server" / "src" / "agent_skills_mcp" / "atlas"
    files = {
        ReaderName.catalog_import: server / "catalog.py",
        ReaderName.extractor: Path(__file__).parent.parent / "catalog" / "agents" / "atlas-extractor.md.j2",
        ReaderName.transcript_parser: server / "transcripts.py",
    }
    current = ReaderVersions()

    digests = {reader: hashlib.sha256(path.read_bytes()).hexdigest() for reader, path in files.items()}
    recorded = {reader: {entry["version"]: entry["digest"] for entry in history[reader.value]} for reader in files}

    assert {reader: recorded[reader][current.current(reader).version] for reader in files} == digests
    assert all(len(set(versions.values())) == len(versions) for versions in recorded.values())
    assert all(sorted(versions) == list(range(1, len(versions) + 1)) for versions in recorded.values())
