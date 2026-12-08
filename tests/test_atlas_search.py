import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastmcp import Client
from mcp.types import TextContent

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import Claim, Passage, Reading, Reason, Rejected, Report, Script
from agent_skills_mcp.atlas.evaluate import (
    Outcome,
    Question,
    Share,
    compute_shares,
    is_in_top,
    list_candidates,
    list_key_words,
    list_refusals,
)
from agent_skills_mcp.atlas.index import add_records
from agent_skills_mcp.atlas.projects import Project, default_glossary
from agent_skills_mcp.atlas.refs import key_of, parse_key
from agent_skills_mcp.atlas.search import (
    SearchEntry,
    ThingIndex,
    build_paused_stamp,
    build_query_texts,
    read_database_stamp,
    read_snapshot,
    split_name_words,
    write_entry_text,
)
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import AtlasSettings, ServerSettings
from agent_skills_mcp.vexicon_search import parse_metadata_lines
from tests.atlas_db import Atlases, add_cited_revisions, build_test_project, fill, records_by
from tests.atlas_payloads import Payload, concept, dataset, field, parse, rule, system
from tests.atlas_search import FakeThingSearch
from tests.atlas_units import read_by_extractor


def build_recorded_time() -> datetime:
    return datetime(2026, 12, 1, tzinfo=UTC)


def build_reported_claim(payload: Payload) -> Claim:
    return Claim.record(
        parse(payload),
        Report(kind="report", origin="the billing team", content="stated in a meeting"),
        Script(kind="script", name="test"),
        build_recorded_time(),
    )


def read_in_notes(payload: Payload, quote: str) -> Claim:
    return Claim.record(
        parse(payload),
        Passage(
            kind="passage", document="crm:notes.md", revision="00000000000000aa", first_line=1, last_line=1, quote=quote
        ),
        Script(kind="script", name="test"),
        build_recorded_time(),
    )


def build_ended_at() -> Payload:
    return field("crm", "billing", "subscription", "ended_at")


def build_plan_code() -> Payload:
    return field("crm", "billing", "subscription", "plan_code")


def build_contact_email() -> Payload:
    return field("crm", "billing", "subscription", "contactEmail")


def build_churn_meaning() -> Claim:
    return build_reported_claim(
        {"kind": "meaning", "asset": build_ended_at(), "concept": concept("churn"), "match": "exact"}
    )


def build_rejected_description() -> Claim:
    return build_reported_claim(
        {"kind": "description", "subject": build_plan_code(), "text": "The tariff that the customer pays."}
    )


def build_stale_name() -> Claim:
    return read_in_notes({"kind": "name", "subject": build_plan_code(), "name": "price tier"}, "price tier")


def build_billing_claims() -> list[Claim]:
    return [
        build_reported_claim({"kind": "system", "ref": system("crm")}),
        build_reported_claim({"kind": "dataset", "ref": dataset("crm", "billing", "subscription")}),
        build_reported_claim({"kind": "field", "ref": build_ended_at(), "data_type": "timestamp"}),
        build_reported_claim({"kind": "field", "ref": build_plan_code()}),
        build_reported_claim({"kind": "field", "ref": build_contact_email()}),
        build_reported_claim(
            {"kind": "concept", "ref": concept("churn"), "definition": "A customer who ends their subscription."}
        ),
        build_reported_claim(
            {
                "kind": "rule",
                "ref": rule("live-rows"),
                "description": "Deleted rows stay in the table.",
                "expression": "deleted_at is null",
            }
        ),
        build_reported_claim({"kind": "name", "subject": build_contact_email(), "name": "e-mail address"}),
        build_reported_claim(
            {"kind": "description", "subject": build_ended_at(), "text": "When the customer cancelled."}
        ),
        build_churn_meaning(),
        build_rejected_description(),
        build_stale_name(),
    ]


@pytest.fixture
def build_billing_atlas(data_dir: Path) -> Path:
    """An atlas with a rejected description and a stale name of plan_code."""
    claims = build_billing_claims()
    rejection = Rejected(
        outcome="rejected",
        claim=build_rejected_description().id,
        producer=Script(kind="script", name="test"),
        recorded=build_recorded_time(),
        reason=Reason.wrong_thing,
    )
    later = Reading(
        readers=read_by_extractor(),
        document="crm:notes.md",
        revision="00000000000000ff",
        producer=Script(kind="script", name="add-sources"),
        recorded=build_recorded_time() + timedelta(hours=1),
    )
    with Atlases() as atlases, atlases.open_with_project(data_dir).writer.begin() as connection:
        add_cited_revisions(connection, claims, [later])
        add_records(connection, build_test_project().id, claims, [rejection], [later])
    return data_dir


def read_entries(directory: Path) -> dict[str, SearchEntry]:
    with Atlases() as atlases, atlases.open(directory).reader.begin() as connection:
        return {entry.key: entry for entry in read_snapshot(connection, None).entries}


def call_with(
    data_dir: Path,
    search: FakeThingSearch | None,
    name: str,
    arguments: Mapping[str, object],
    settings: AtlasSettings | None = None,
) -> str:
    """Call one tool on a server whose search index is `search`, and return its text."""
    server = ServerSettings(
        data_dir=data_dir, vexicon_requirement="vexicon[mcp]==0.0.0", atlas=settings or AtlasSettings()
    )

    async def call() -> str:
        async with Client(build_server(server, search)) as client:
            result = await client.call_tool(name, dict(arguments))
        match result.content:
            case [TextContent(text=text)]:
                return text
            case other:
                pytest.fail(f"expected one text, got {other}")

    return asyncio.run(call())


def parse_keys_and_reasons(text: str) -> list[tuple[str, str]]:
    return [(key, reason) for key, _, reason in (line.partition(" | ") for line in text.splitlines()) if reason]


def test_name_is_split_at_separators_and_camel_case() -> None:
    """
    Arrange: a name with an underscore, a hyphen, a slash and camel case.
    Act: split it.
    Assert: the words are lower case, in order.
    """
    assert split_name_words("contactEmail_v2-raw/HTTPServer") == ["contact", "email", "v2", "raw", "http", "server"]


def test_entry_text_holds_the_claims_in_force(build_billing_atlas: Path) -> None:
    """
    Arrange: a field with a data type, a description and a meaning; a field with a name; a concept and a rule.
    Act: read the entries.
    Assert: each entry holds its kind, the words of its names and what its claims in force say.
    """
    entries = read_entries(build_billing_atlas)

    assert entries["field:crm/billing/subscription/ended_at"].text == (
        "field. billing subscription ended at. When the customer cancelled. timestamp. churn. "
        "A customer who ends their subscription"
    )
    assert entries["field:crm/billing/subscription/contactEmail"].text == (
        "field. billing subscription contact email. e-mail address"
    )
    assert entries["concept:churn"].text == "concept. churn. A customer who ends their subscription"
    assert entries["rule:live-rows"].text == "rule. live rows. Deleted rows stay in the table. deleted_at is null"
    assert entries["dataset:crm/billing/subscription"].system == "crm"


def test_rejected_and_stale_claims_add_no_text(build_billing_atlas: Path) -> None:
    """
    Arrange: a field with a rejected description and a stale name.
    Act: read its entry.
    Assert: the entry holds neither.
    """
    entries = read_entries(build_billing_atlas)

    assert entries["field:crm/billing/subscription/plan_code"].text == "field. billing subscription plan code"


def test_entry_of_a_dataset_names_the_concepts_it_stores() -> None:
    """
    Arrange: a dataset that stores a concept.
    Act: build its text.
    Assert: the text holds the concept's name and not its definition.
    """
    ref = parse_key("dataset:crm/billing/subscription")
    meaning = parse(
        {
            "kind": "meaning",
            "asset": dataset("crm", "billing", "subscription"),
            "concept": concept("churn-rate"),
            "match": "related",
        }
    )

    text = write_entry_text(ref, [meaning], {"concept:churn-rate": "Share of customers who leave."})

    assert text == "dataset. billing subscription. churn rate"


def test_new_claim_adds_an_entry(data_dir: Path, tmp_path: Path) -> None:
    """
    Arrange: an empty atlas and a search index.
    Act: declare a concept.
    Assert: the index holds an entry for the concept and the default glossary of the project, and the stamp of the
    database.
    """
    search = FakeThingSearch()
    project = call_with(data_dir, search, "atlas_locate", {"working_dir": str(tmp_path)})

    call_with(
        data_dir,
        search,
        "atlas_declare",
        build_declaration(
            project, [{"kind": "concept", "ref": concept("churn"), "definition": "A customer who leaves."}]
        ),
    )

    assert sorted(search.entries) == ["concept:churn", key_of(default_glossary(Project(id=project, origin="")).ref)]
    with Atlases() as atlases, atlases.open(data_dir).reader.begin() as connection:
        assert search.stamp == read_database_stamp(connection).text


def build_declaration(project: str, statements: list[Payload]) -> dict[str, object]:
    return {
        "project": project,
        "statements": statements,
        "origin": "the user",
        "content": "said so",
        "agent": "claude",
        "model": "opus",
    }


def test_rejecting_the_only_claim_of_a_thing_removes_its_entry(data_dir: Path, tmp_path: Path) -> None:
    """
    Arrange: a declared concept in the index.
    Act: a person rejects its declaration.
    Assert: the index holds no entry for it: only the default glossary of the project is left.
    """
    search = FakeThingSearch()
    project = call_with(data_dir, search, "atlas_locate", {"working_dir": str(tmp_path)})
    call_with(
        data_dir,
        search,
        "atlas_declare",
        build_declaration(
            project, [{"kind": "concept", "ref": concept("churn"), "definition": "A customer who leaves."}]
        ),
    )
    claim_id = Claim.model_validate_json(records_by(data_dir, orm.Claim, "claude")[0]).id

    call_with(
        data_dir,
        search,
        "atlas_record_verdicts",
        {
            "project": project,
            "judgments": [{"outcome": "rejected", "claim": claim_id, "reason": "not_stated"}],
            "person": "jane-doe",
        },
    )

    assert sorted(search.entries) == [key_of(default_glossary(Project(id=project, origin="")).ref)]


def test_full_rebuild_equals_incremental_updates(build_billing_atlas: Path) -> None:
    """
    Arrange: an index built from an atlas, then new claims: a new definition of a stored concept, a name, and the
    rejection of a meaning.
    Act: update the index with the keys that the new records touched.
    Assert: the index holds the same entries as a full rebuild.
    """
    search = FakeThingSearch()
    redefined = build_reported_claim({"kind": "concept", "ref": concept("churn"), "definition": "Leaving the service."})
    named = build_reported_claim({"kind": "name", "subject": build_plan_code(), "name": "tariff"})
    rejection = Rejected(
        outcome="rejected",
        claim=build_churn_meaning().id,
        producer=Script(kind="script", name="test"),
        recorded=build_recorded_time() + timedelta(hours=2),
        reason=Reason.wrong_detail,
    )

    async def run() -> list[bool]:
        equal: list[bool] = []
        with Atlases() as atlases:
            engines = atlases.open(build_billing_atlas)
            index = ThingIndex(search, engines.reader, timedelta(seconds=5))
            await index.search(["churn"], [], 10)
            for claims, verdicts in [([redefined, named], []), ([], [rejection])]:
                with engines.writer.begin() as connection:
                    before = read_database_stamp(connection)
                    touched = add_records(connection, build_test_project().id, claims, verdicts)
                await index.update(before, touched)
                equal.append(search.entries == read_entries(build_billing_atlas))
        return equal

    assert asyncio.run(run()) == [True, True]
    assert "Leaving the service." not in search.entries["field:crm/billing/subscription/ended_at"].text


def test_failing_index_does_not_fail_a_build_tool(data_dir: Path, tmp_path: Path) -> None:
    """
    Arrange: a search index whose every call fails.
    Act: declare a concept.
    Assert: the declaration is recorded.
    """
    search = FakeThingSearch(fail=True)
    project = call_with(data_dir, search, "atlas_locate", {"working_dir": str(tmp_path)})

    text = call_with(
        data_dir,
        search,
        "atlas_declare",
        build_declaration(
            project, [{"kind": "concept", "ref": concept("churn"), "definition": "A customer who leaves."}]
        ),
    )

    assert text == "Recorded 1 claims."


def test_find_lists_substring_matches_first_then_matches_by_meaning_with_concepts_first(
    build_billing_atlas: Path,
) -> None:
    """
    Arrange: an index that ranks a field that the substring search also finds, then a field, then a concept.
    Act: find by a word.
    Assert: the substring match comes first, then the concept, then the other field, each key once.
    """
    search = FakeThingSearch(
        ranked=[
            "field:crm/billing/subscription/ended_at",
            "field:crm/billing/subscription/contactEmail",
            "concept:churn",
        ]
    )

    text = call_with(build_billing_atlas, search, "atlas_find", {"text": "cancelled"})

    assert parse_keys_and_reasons(text) == [
        ("field:crm/billing/subscription/ended_at", "When the customer cancelled."),
        ("concept:churn", "A customer who ends their subscription."),
        ("field:crm/billing/subscription/contactEmail", "name"),
    ]


def test_find_gives_a_reason_from_the_atlas(build_billing_atlas: Path) -> None:
    """
    Arrange: an index that ranks a field with a name that shares a word, and a field that stores a concept.
    Act: find by words of a question.
    Assert: each line gives the name or the concept that it stores.
    """
    search = FakeThingSearch(
        ranked=["field:crm/billing/subscription/contactEmail", "field:crm/billing/subscription/ended_at"]
    )

    text = call_with(build_billing_atlas, search, "atlas_find", {"text": "churn by mail address"})

    assert parse_keys_and_reasons(text) == [
        ("field:crm/billing/subscription/contactEmail", "also named e-mail address"),
        ("field:crm/billing/subscription/ended_at", "stores concept:churn (exact)"),
    ]


def test_find_searches_the_whole_text_and_each_word(build_billing_atlas: Path) -> None:
    """
    Arrange: an index.
    Act: find by a phrase.
    Assert: the queries are the phrase, then each distinct word of 3 or more letters.
    """
    search = FakeThingSearch()

    call_with(build_billing_atlas, search, "atlas_find", {"text": "Customers who left us, customers"})

    assert search.queries == [["Customers who left us, customers", "customers", "who", "left"]]


def test_find_keeps_only_the_kind(build_billing_atlas: Path) -> None:
    """
    Arrange: an index that ranks a field and a concept.
    Act: find concepts by a word that a field's description also holds.
    Assert: only the concept is listed.
    """
    search = FakeThingSearch(ranked=["field:crm/billing/subscription/ended_at", "concept:churn"])

    text = call_with(build_billing_atlas, search, "atlas_find", {"text": "customer", "kind": "concept"})

    assert parse_keys_and_reasons(text) == [("concept:churn", "A customer who ends their subscription.")]


@pytest.mark.parametrize(
    ("search", "settings"),
    [
        pytest.param(FakeThingSearch(fail=True), AtlasSettings(), id="raises"),
        pytest.param(
            FakeThingSearch(delay=5.0), AtlasSettings(search_time=timedelta(milliseconds=50)), id="does not answer"
        ),
        pytest.param(None, AtlasSettings(), id="absent"),
    ],
)
def test_find_without_search_by_meaning_gives_substring_matches_and_says_so(
    build_billing_atlas: Path, search: FakeThingSearch | None, settings: AtlasSettings
) -> None:
    """
    Arrange: an index that raises, that does not answer in time, or none.
    Act: find by a word.
    Assert: the substring matches, then a line that says search by meaning was not available.
    """
    text = call_with(build_billing_atlas, search, "atlas_find", {"text": "cancelled"}, settings)

    assert text.splitlines()[0] == "field:crm/billing/subscription/ended_at | When the customer cancelled."
    assert text.splitlines()[1].startswith("Search by meaning was not available")
    assert len(text.splitlines()) == 2


def test_find_without_any_match_keeps_the_old_answer(build_billing_atlas: Path) -> None:
    """
    Arrange: no search by meaning.
    Act: find by a word that no name holds.
    Assert: the answer says that no thing has such a name, and that search by meaning was not available.
    """
    text = call_with(build_billing_atlas, None, "atlas_find", {"text": "invoice"})

    assert text.splitlines()[0] == "No thing has a name that holds 'invoice'. Try a shorter part or another name."
    assert text.splitlines()[1].startswith("Search by meaning was not available")


def test_candidates_are_the_claims_with_a_known_answer() -> None:
    """
    Arrange: a meaning, a required rule scope, a rule scope that holds, and a name.
    Act: list the candidates.
    Assert: the meaning gives its asset and the required scope its rule; the others give none.
    """
    scope = {"kind": "rule_scope", "rule": rule("live-rows"), "scope": dataset("crm", "billing", "subscription")}
    claims = [
        build_churn_meaning(),
        build_reported_claim({**scope, "status": "required"}),
        build_reported_claim({**scope, "status": "holds"}),
        build_reported_claim({"kind": "name", "subject": build_plan_code(), "name": "tier"}),
    ]

    found = list_candidates(claims)

    assert [(item.kind, item.expected) for item in found] == [
        ("meaning", "field:crm/billing/subscription/ended_at"),
        ("rule_scope", "rule:live-rows"),
    ]
    assert found[0].statement == "field:crm/billing/subscription/ended_at stores concept:churn (exact)"


def test_question_with_a_word_of_its_key_or_names_is_refused() -> None:
    """
    Arrange: a question that holds a word of the expected field's path, one that holds a word of its other name,
    and one in other words.
    Act: check the questions.
    Assert: the first two are refused, each with its line and word.
    """
    expected = "field:crm/billing/subscription/contactEmail"
    questions = [
        Question(question="Where is the email of a subscriber?", expected=expected, kind="meaning"),
        Question(question="How do I write to the address?", expected=expected, kind="meaning"),
        Question(question="How do I reach a customer?", expected=expected, kind="meaning"),
    ]

    problems = list_refusals(questions, {expected: ["e-mail address"]})

    assert [problem.split(":")[0] for problem in problems] == ["line 1", "line 2"]
    assert "holds email," in problems[0]
    assert "holds address," in problems[1]
    assert list_key_words(expected, []) == {"crm", "billing", "subscription", "contact", "email"}


def test_scores_are_shares_in_the_top_overall_and_per_kind() -> None:
    """
    Arrange: three questions of two kinds, found by the new search twice and by the old once.
    Act: score them.
    Assert: the shares are overall first, then per kind.
    """
    outcomes = [
        Outcome(kind="meaning", old=True, new=True),
        Outcome(kind="meaning", old=False, new=True),
        Outcome(kind="formula", old=False, new=False),
    ]

    assert compute_shares(outcomes) == [
        Share(kind="all", questions=3, old=1 / 3, new=2 / 3),
        Share(kind="formula", questions=1, old=0.0, new=0.0),
        Share(kind="meaning", questions=2, old=0.5, new=1.0),
    ]
    assert is_in_top(["a", "b", "c"], "c", 3)
    assert not is_in_top(["a", "b", "c"], "c", 2)


def test_query_texts_keep_one_copy_of_each_word() -> None:
    """
    Arrange: a text with a repeated word and short words.
    Act: build the queries.
    Assert: the whole text, then each distinct word of 3 or more letters.
    """
    assert build_query_texts("Top 10 orders by order date, orders") == [
        "Top 10 orders by order date, orders",
        "top",
        "orders",
        "order",
        "date",
    ]


def test_system_entry_names_its_system(data_dir: Path) -> None:
    """
    Arrange: an atlas with one system.
    Act: read the entries.
    Assert: the system has an entry with its own name as system.
    """
    fill(data_dir, claims=[build_reported_claim({"kind": "system", "ref": system("crm")})])

    assert read_entries(data_dir)["system:crm"].system == "crm"


def test_vexicon_records_give_the_metadata_of_each_record() -> None:
    """
    Arrange: a vexicon result of two records, the second with a text of two lines, and a space with a sample.
    Act: read the metadata.
    Assert: each record's metadata, and not the indented metadata of a sample entry.
    """
    found = (
        'id: t-1\ntext: field. email\ncreated: 2026-12-01T00:00:00Z\nmetadata: {"key":"field:crm/a/email","kind":"field"}'
        '\n\nid: t-2\ntext:\n  concept\n  churn\nmetadata: {"key":"concept:churn","kind":"concept"}'
    )
    described = 'name: atlas-things\nsample:\n  id: t-1\n  metadata: {"key":"x"}\nmetadata: {"atlas_stamp":"1 claims"}'

    assert parse_metadata_lines(found) == [
        {"key": "field:crm/a/email", "kind": "field"},
        {"key": "concept:churn", "kind": "concept"},
    ]
    assert parse_metadata_lines(described) == [{"atlas_stamp": "1 claims"}]


def test_find_during_a_build_searches_the_index_as_it_is_and_says_so(build_billing_atlas: Path) -> None:
    """
    Arrange: an index that a build paused, which holds no entry.
    Act: find by a word.
    Assert: the index is not rebuilt, and the last line says that it is behind while a build runs.
    """
    search = FakeThingSearch(ranked=["concept:churn"])
    search.stamp = build_paused_stamp()

    text = call_with(build_billing_atlas, search, "atlas_find", {"text": "cancelled"})

    assert search.entries == {}
    assert search.stamp == build_paused_stamp()
    assert text.splitlines()[-1] == (
        "The search index is behind while a build runs: meaning matches can miss what the build added."
    )
    assert "concept:churn | A customer who ends their subscription." in text.splitlines()
