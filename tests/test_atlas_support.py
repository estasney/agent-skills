from datetime import timedelta
from pathlib import Path

from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Found,
    Method,
    Passage,
    Person,
    Reason,
    Rejected,
    Report,
    Script,
    State,
    Upheld,
)
from agent_skills_mcp.atlas.sources import DocumentRevision, SourceKind, Standing, Stated, StoredTurn
from agent_skills_mcp.atlas.statements import AuthorityLevel
from agent_skills_mcp.atlas.support import CitedPassage, CitedReport, Speaker, support_of
from agent_skills_mcp.tools.atlas_lookup import by_precedence, facts
from tests.atlas_db import fill
from tests.atlas_payloads import dataset, parse, system
from tests.conftest import ToolCaller
from tests.test_atlas_lookup_tools import claims_of, lines_with, recorded, reported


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
