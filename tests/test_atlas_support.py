from collections.abc import Iterable, Mapping, Sequence
from datetime import timedelta
from pathlib import Path

from sqlalchemy.dialects.sqlite import insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.apache.mapping import AtlasExport
from agent_skills_mcp.atlas.apache.store import export_store
from agent_skills_mcp.atlas.apache.typedefs import AtlasRelease
from agent_skills_mcp.atlas.apache.validate import CustomAttributeLimits
from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Found,
    Method,
    Passage,
    Person,
    Reading,
    Reason,
    Rejected,
    Report,
    Script,
    State,
    StoredVerdict,
    Upheld,
)
from agent_skills_mcp.atlas.index import add_records
from agent_skills_mcp.atlas.precedence import Precedence
from agent_skills_mcp.atlas.sources import DocumentRevision, SourceKind, SourceOrder, Standing, Stated, StoredTurn
from agent_skills_mcp.atlas.statements import AuthorityLevel
from agent_skills_mcp.atlas.support import CitedPassage, CitedReport, HeldClaim, Speaker, Support, supports_of
from agent_skills_mcp.settings import AtlasSettings
from agent_skills_mcp.tools.atlas_lookup import by_precedence, facts
from tests.atlas_db import Atlases, add_cited_revisions, build_test_project, fill
from tests.atlas_payloads import Payload, dataset, field, parse, system
from tests.atlas_units import read_by_extractor
from tests.conftest import ToolCaller
from tests.test_atlas_export import entity
from tests.test_atlas_lookup_tools import call_with_settings, claims_of, lines_with, recorded, reported


def support_of(
    claim: Claim,
    state: State,
    verdicts: Sequence[StoredVerdict],
    kinds: Mapping[DocumentRevision, str],
    turns: Sequence[StoredTurn],
    standing: Mapping[str, Standing],
) -> Support:
    """The support of one claim that rests on no other claim."""
    return supports_of({claim.id: HeldClaim(claim, state, tuple(verdicts))}, kinds, turns, standing)[claim.id]


def described(text: str, minutes: int) -> Claim:
    """A description of the customer table that an agent read in the first two lines of a transcript."""
    return Claim.record(
        parse({"kind": "description", "subject": dataset("dw", "sales", "customers"), "text": text}),
        Passage(kind="passage", document="transcript:sync/a.txt", revision="r1", first_line=1, last_line=2, quote=text),
        Agent(kind="agent", name="reader", model="small"),
        recorded() + timedelta(minutes=minutes),
    )


def test_the_support_of_a_passage_lists_its_source_its_speakers_its_verdicts_and_its_state() -> None:
    """
    Arrange: a claim cited in a transcript passage that Ann and Bob speak in, a standing that gives Ann a name, a
    role and an authority and Bob nothing, and a verdict that upholds the claim and one that rejects it.
    Act: build the support of the claim.
    Assert: the support names the source, its kind, the revision, the lines and the quote, each speaker with name,
    role and authority (Bob's unknown), each verdict in order, and the state.
    """
    claim = described("The customer table.", 0)
    verdicts = [
        Upheld(
            outcome="upheld",
            claim=claim.id,
            producer=Agent(kind="agent", name="verifier", model="top"),
            recorded=recorded(),
            method=Method.reproduced,
        ),
        Rejected(
            outcome="rejected",
            claim=claim.id,
            producer=Person(kind="person", name="jane"),
            recorded=recorded(),
            reason=Reason.wrong_detail,
        ),
    ]
    turns = [
        StoredTurn("transcript:sync/a.txt", "r1", 1, 1, "person:ann"),
        StoredTurn("transcript:sync/a.txt", "r1", 2, 3, "person:bob"),
    ]
    standing = {
        "person:ann": Standing(
            Stated("Ann Smith", ClaimId("c-0000000000000001")),
            Stated("Data engineer", ClaimId("c-0000000000000002")),
            Stated(AuthorityLevel.authoritative, ClaimId("c-0000000000000003")),
        )
    }

    support = support_of(
        claim,
        State.rejected,
        verdicts,
        {DocumentRevision("transcript:sync/a.txt", "r1"): SourceKind.transcript},
        turns,
        standing,
    )

    assert support.evidence == CitedPassage(
        source="transcript:sync/a.txt",
        kind=SourceKind.transcript,
        revision="r1",
        first_line=1,
        last_line=2,
        quote="The customer table.",
        speakers=(
            Speaker("person:ann", "Ann Smith", "Data engineer", AuthorityLevel.authoritative),
            Speaker("person:bob", None, None, AuthorityLevel.unknown),
        ),
        lines_without_speaker=False,
    )
    assert support.verdicts == tuple(verdicts)
    assert (support.state, support.decided_by) == (State.rejected, "jane")


def test_the_support_of_a_report_shows_who_reported_it_and_their_words() -> None:
    """
    Arrange: a claim of a script with a report and no verdict.
    Act: build its support.
    Assert: the support holds the reporter and the words, no verdict, the state, and no person decided it.
    """
    claim = Claim.record(
        parse({"kind": "system", "ref": system("dw")}),
        Report(kind="report", origin="the data team", content="stated in a meeting"),
        Script(kind="script", name="test"),
        recorded(),
    )

    support = support_of(claim, State.unverified, [], {}, [], {})

    assert (support.evidence, support.verdicts, support.state, support.decided_by) == (
        CitedReport(origin="the data team", content="stated in a meeting"),
        (),
        State.unverified,
        None,
    )


def test_a_lookup_shows_the_selected_value_of_a_field_first_and_the_support_of_each(
    call_tool: ToolCaller, data_dir: Path
) -> None:
    """
    Arrange: a table with two descriptions from one transcript: an earlier one that no one judged, and a later one
    that a verifier upheld.
    Act: ask about the table.
    Assert: the upheld description comes first, though it is later, then the other; each shows its citation with
    the kind of its source and its quote, and the upheld one shows its verdict.
    """
    earlier, later = described("All customers.", 0), described("Active customers.", 1)
    fill(
        data_dir,
        claims=[
            reported({"kind": "system", "ref": system("dw")}),
            reported({"kind": "dataset", "ref": dataset("dw", "sales", "customers")}),
            earlier,
            later,
        ],
        verdicts=[
            Upheld(
                outcome="upheld",
                claim=later.id,
                producer=Agent(kind="agent", name="verifier", model="top"),
                recorded=recorded() + timedelta(minutes=2),
                method=Method.stated,
            )
        ],
    )

    text = call_tool("atlas_about", {"key": "dataset:dw/sales/customers"})

    assert [claims_of(line) for line in lines_with(text, "customers.")] == [
        [
            f'{later.id} upheld, transcript:sync/a.txt@r1#L1-L2 (code) "Active customers.", '
            "upheld by agent verifier (stated)"
        ],
        [f'{earlier.id} unverified by agent reader, transcript:sync/a.txt#L1-L2 (code) "All customers."'],
    ]


def test_a_lookup_shows_the_latest_role_of_a_person_first() -> None:
    """
    Arrange: two role claims in force of one person from the user, the later one second.
    Act: order the lines of a lookup by the rule of each field.
    Assert: the later role comes first, as the standing of the person.
    """
    roles = [
        Claim.record(
            parse({"kind": "person_role", "subject": "person:ann", "role": role}),
            Report(kind="report", origin="user", content=f"Ann is {role}."),
            Script(kind="script", name="track"),
            recorded() + timedelta(minutes=minutes),
        )
        for role, minutes in (("Analyst", 0), ("Data engineer", 1))
    ]
    found = [Found(claim, State.unverified) for claim in roles]
    supports = {item.claim.id: support_of(item.claim, item.state, [], {}, [], {}) for item in found}

    ordered = by_precedence(facts(("", item) for item in found), supports)

    assert [line.text for line in ordered] == [
        "person:ann has the role 'Data engineer'",
        "person:ann has the role 'Analyst'",
    ]


def read_in_source(payload: Payload, document: str, revision: str, minutes: int) -> Claim:
    """A claim that an agent read in the first two lines of a revision of a document, recorded at the minute."""
    return Claim.record(
        parse(payload),
        Passage(kind="passage", document=document, revision=revision, first_line=1, last_line=2, quote="quoted"),
        Agent(kind="agent", name="reader", model="small"),
        recorded() + timedelta(minutes=minutes),
    )


def said_by_user(payload: Payload, minutes: int) -> Claim:
    return Claim.record(
        parse(payload),
        Report(kind="report", origin="user", content="the user said so"),
        Script(kind="script", name="track"),
        recorded() + timedelta(minutes=minutes),
    )


def upheld_by_ann(claim: Claim) -> Upheld:
    return Upheld(
        outcome="upheld",
        claim=claim.id,
        producer=Person(kind="person", name="ann"),
        recorded=recorded() + timedelta(minutes=30),
        method=Method.stated,
    )


def later_revision(document: str) -> Reading:
    """A reading of a newer revision of the document: the claims that cite an older one become stale."""
    return Reading(
        readers=read_by_extractor(),
        document=document,
        revision="00000000000000ff",
        producer=Script(kind="script", name="add-sources"),
        recorded=recorded() + timedelta(hours=1),
    )


def store(
    directory: Path,
    claims: Iterable[Claim],
    verdicts: Iterable[Upheld | Rejected] = (),
    readings: Iterable[Reading] = (),
    kinds: Mapping[str, SourceKind] | None = None,
) -> None:
    """Store the records, each cited document with the kind given for it, code for any other."""
    claims, readings = list(claims), list(readings)
    with Atlases() as atlases, atlases.open_with_project(directory).writer.begin() as connection:
        if kinds:
            connection.execute(
                insert(orm.Document),
                [
                    {
                        "document": claim.evidence.document,
                        "revision": claim.evidence.revision,
                        "text": "",
                        "about": claim.evidence.document,
                        "reader": "agent",
                        "kind": kinds[claim.evidence.document],
                    }
                    for claim in claims
                    if isinstance(claim.evidence, Passage) and claim.evidence.document in kinds
                ],
            )
        add_cited_revisions(connection, claims, readings)
        add_records(connection, build_test_project().id, claims, verdicts, readings)


def export_of(directory: Path) -> AtlasExport:
    with Atlases() as atlases, atlases.open(directory).reader.connect() as connection:
        return export_store(connection, AtlasRelease(), CustomAttributeLimits()).export


def test_a_stale_role_does_not_come_before_the_role_in_force_in_lookup_or_export(
    call_tool: ToolCaller, data_dir: Path
) -> None:
    """
    Arrange: a person; the role analyst from the user, upheld by a person; a later role lead read in a transcript
    whose text then changed, so the claim of the role lead is stale.
    Act: ask about the person, and export the same store.
    Assert: the lookup shows the role analyst first and the stale role lead after it; the export gives the role
    analyst.
    """
    analyst = said_by_user({"kind": "person_role", "subject": "person:ann", "role": "analyst"}, 1)
    lead = read_in_source({"kind": "person_role", "subject": "person:ann", "role": "lead"}, "sync/a.txt", "r1", 2)
    store(
        data_dir,
        [said_by_user({"kind": "person", "ref": "person:ann", "name": "Ann"}, 0), analyst, lead],
        [upheld_by_ann(analyst)],
        [later_revision("sync/a.txt")],
    )

    text = call_tool("atlas_about", {"key": "person:ann"})

    assert [line.split(" | ")[0] for line in lines_with(text, "has the role")] == [
        "person:ann has the role 'analyst'",
        "person:ann has the role 'lead'",
    ]
    assert entity(export_of(data_dir), "person:ann").attributes["role"] == "analyst"


def test_the_selected_description_is_not_cut_from_a_lookup_and_is_the_exported_one(data_dir: Path) -> None:
    """
    Arrange: a table with a name and two descriptions: an earlier one read in code, a later one from the user; a
    server that lists two facts.
    Act: ask about the table, and export the same store.
    Assert: the user's description is listed and the earlier one is cut; the export gives the user's description.
    """
    subject = dataset("dw", "sales", "customers")
    in_code = read_in_source({"kind": "description", "subject": subject, "text": "From code."}, "etl/load.py", "r1", 1)
    by_user = said_by_user({"kind": "description", "subject": subject, "text": "From the user."}, 2)
    store(
        data_dir,
        [
            reported({"kind": "system", "ref": system("dw")}),
            reported({"kind": "dataset", "ref": subject}),
            reported({"kind": "name", "subject": subject, "name": "clients"}),
            in_code,
            by_user,
        ],
    )

    text = call_with_settings(
        data_dir, AtlasSettings(listed_facts=2), "atlas_about", {"key": "dataset:dw/sales/customers"}
    )

    assert lines_with(text, "From the user.") != []
    assert lines_with(text, "From code.") == []
    assert entity(export_of(data_dir), "dataset:dw/sales/customers").attributes["description"] == "From the user."


def test_a_list_of_data_types_shows_the_exported_one_first(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: a column whose data type is text in a transcript and, later, bigint in a catalog.
    Act: ask about its table, and export the same store.
    Assert: the contents line of the column lists bigint first, the catalog coming first in the structure order;
    the export gives bigint.
    """
    column = field("dw", "sales", "customers", "customer_key")
    store(
        data_dir,
        [
            reported({"kind": "system", "ref": system("dw")}),
            reported({"kind": "dataset", "ref": dataset("dw", "sales", "customers")}),
            read_in_source({"kind": "field", "ref": column, "data_type": "text"}, "sync/a.txt", "r1", 1),
            read_in_source({"kind": "field", "ref": column, "data_type": "bigint"}, "catalog/dw.csv", "r1", 2),
        ],
        kinds={"sync/a.txt": SourceKind.transcript, "catalog/dw.csv": SourceKind.catalog},
    )

    text = call_tool("atlas_about", {"key": "dataset:dw/sales/customers"})

    assert text.splitlines()[-1] == "  field:dw/sales/customers/customer_key type bigint, text"
    assert entity(export_of(data_dir), "field:dw/sales/customers/customer_key").attributes["data_type"] == "bigint"


def test_a_declaration_without_a_data_type_does_not_compete_with_one_that_gives_it() -> None:
    """
    Arrange: a declaration of a column with a data type from a script, then one without a data type from the user.
    Act: order the lines of a lookup by the rule of each field.
    Assert: the lines keep their order: the user's declaration gives no value, so it does not come first.
    """
    column = field("dw", "sales", "customers", "customer_key")
    typed = reported({"kind": "field", "ref": column, "data_type": "bigint"})
    untyped = said_by_user({"kind": "field", "ref": column}, 1)
    found = [Found(claim, State.unverified) for claim in (typed, untyped)]
    supports = {item.claim.id: support_of(item.claim, item.state, [], {}, [], {}) for item in found}

    ordered = by_precedence(facts(("", item) for item in found), supports)

    assert [line.stated[0].found.claim.id for line in ordered] == [typed.id, untyped.id]


def test_a_passage_with_a_line_that_no_person_speaks_has_authority_unknown() -> None:
    """
    Arrange: a description in the first two lines of a transcript, the first line before the first turn and the
    second spoken by an authoritative person.
    Act: read what the single-value choice reads of the claim.
    Assert: its authority is unknown.
    """
    claim = described("The customer table.", 0)
    standing = {"person:ann": Standing(None, None, Stated(AuthorityLevel.authoritative, ClaimId("c-0000000000000001")))}
    support = support_of(
        claim,
        State.unverified,
        [],
        {DocumentRevision("transcript:sync/a.txt", "r1"): SourceKind.transcript},
        [StoredTurn("transcript:sync/a.txt", "r1", 2, 3, "person:ann")],
        standing,
    )

    assert Precedence.of(support, SourceOrder.meaning).authority is AuthorityLevel.unknown
