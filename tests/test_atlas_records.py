from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from agent_skills_mcp.atlas.files import AtlasFiles
from agent_skills_mcp.atlas.names import ParsedThingKey, TermName, WriterName, container_of, thing_key
from agent_skills_mcp.atlas.records import (
    Agent,
    Claim,
    Passage,
    Predicate,
    Qualifier,
    Rejected,
    Report,
    Script,
    Statement,
    TextValue,
    ThingValue,
    Upheld,
)
from agent_skills_mcp.atlas.vocabulary import Vocabulary, seed_terms


def recorded() -> datetime:
    return datetime(2026, 12, 1, tzinfo=UTC)


def passage(quote: str) -> Passage:
    return Passage(
        kind="passage", document="billing/src/load.sql", revision="3f2c1d9", first_line=4, last_line=9, quote=quote
    )


def claim_of(statement: Statement) -> Claim:
    return Claim.record(statement, passage("select 1"), Script(kind="script", name="sql-reader"), recorded())


def test_thing_key_shows_the_container_of_a_thing() -> None:
    """
    Arrange: the names of a system and of a dataset whose own name holds the separator.
    Act: join them into a key, then ask for the container of each key.
    Assert: the separator inside the name is encoded, so the container of the dataset is the system and the system has none.
    """
    dataset = thing_key("crm", "exports/daily")

    assert dataset == "crm/exports%2Fdaily"
    assert container_of(dataset) == "crm"
    assert container_of(thing_key("crm")) is None


@pytest.mark.parametrize("key", ["", "crm//customer", "crm/ customer", "crm/"])
def test_thing_key_with_an_empty_or_padded_name_is_rejected(key: str) -> None:
    """
    Arrange: a key with a name that is empty or has a space at one end.
    Act: validate it as a thing key.
    Assert: validation fails, so two spellings of one key cannot both enter the atlas.
    """
    with pytest.raises(ValidationError):
        TypeAdapter(ParsedThingKey).validate_python(key)


def test_claim_id_is_the_same_when_an_optional_field_is_absent() -> None:
    """
    Arrange: one statement built with its qualifiers left out, and the same statement read from text that omits them.
    Act: record a claim for each, and for the statement with a qualifier added.
    Assert: the two equal statements share an id, and the qualified statement has another id.
    """
    built = Statement(
        subject=thing_key("dw", "sales", "orders"),
        predicate=TermName("derived_from"),
        value=ThingValue(thing=thing_key("crm", "public", "orders")),
    )
    read = Statement.model_validate_json(
        '{"subject": "dw/sales/orders", "predicate": "derived_from", "value": {"thing": "crm/public/orders"}}'
    )
    qualified = built.model_copy(
        update={"qualifiers": (Qualifier(name=TermName("how"), value=TextValue(text="copied unchanged")),)}
    )

    assert claim_of(built).id == claim_of(read).id
    assert claim_of(qualified).id != claim_of(built).id


def test_claim_whose_id_does_not_match_its_content_is_rejected() -> None:
    """
    Arrange: the text of a recorded claim, with the quote of its evidence changed afterwards.
    Act: read the changed text as a claim.
    Assert: validation fails, because a claim is never edited.
    """
    statement = Statement(
        subject=thing_key("crm", "public", "customer"), predicate=TermName("kind"), value=TextValue(text="table")
    )
    edited = claim_of(statement).model_dump_json().replace("select 1", "select 2")

    with pytest.raises(ValidationError, match="hash of the statement and evidence"):
        Claim.model_validate_json(edited)


def test_passage_that_ends_before_it_starts_is_rejected() -> None:
    """
    Arrange: a passage whose last line is before its first line.
    Act: validate it.
    Assert: validation fails, so every stored passage names lines that a verifier can open.
    """
    with pytest.raises(ValidationError, match="last_line must not be before first_line"):
        Passage(kind="passage", document="notes/kickoff.md", revision="a1", first_line=9, last_line=4, quote="x")


def test_rejection_cannot_name_the_rejected_claim_as_its_replacement() -> None:
    """
    Arrange: a claim and a reviewing agent.
    Act: reject the claim with itself as the replacement.
    Assert: validation fails.
    """
    claim = claim_of(Statement(subject=thing_key("crm"), predicate=TermName("kind"), value=TextValue(text="system")))

    with pytest.raises(ValidationError, match="cannot replace itself"):
        Rejected(
            outcome="rejected",
            claim=claim.id,
            producer=Agent(kind="agent", name="verifier", model="top"),
            recorded=recorded(),
            reason="The cited lines do not mention the system.",
            replacement=claim.id,
        )


def test_records_of_several_writers_are_read_back_together(tmp_path: Path) -> None:
    """
    Arrange: an empty atlas folder, and two writers that each hold one claim.
    Act: each writer appends its claim, one writer appends a verdict, then read all claims and verdicts.
    Assert: each writer has its own file, and the records read back equal the records written.
    """
    files = AtlasFiles(tmp_path)
    by_script = claim_of(
        Statement(
            subject=thing_key("crm", "public", "customer"), predicate=TermName("kind"), value=TextValue(text="table")
        )
    )
    by_person = Claim.record(
        Statement(
            subject=thing_key("crm"), predicate=TermName("name"), value=TextValue(text="Customer Relationship Manager")
        ),
        Report(kind="report", origin="data team lead", content="CRM is the Customer Relationship Manager."),
        Script(kind="script", name="notes-reader"),
        recorded(),
    )
    verdict = Upheld(
        outcome="upheld",
        claim=by_script.id,
        producer=Agent(kind="agent", name="verifier", model="top"),
        recorded=recorded(),
        method="Read the cited lines.",
    )

    files.claims.append(WriterName("task-1"), [by_script])
    files.claims.append(WriterName("task-2"), [by_person])
    files.verdicts.append(WriterName("task-3"), [verdict])

    assert sorted(path.name for path in (tmp_path / "claims").iterdir()) == ["task-1.jsonl", "task-2.jsonl"]
    assert files.claims.read_all() == [by_script, by_person]
    assert files.verdicts.read_all() == [verdict]


def test_unreadable_record_is_reported_with_its_file_and_line(tmp_path: Path) -> None:
    """
    Arrange: a claims file whose second line is not a claim.
    Act: read all claims.
    Assert: the error names the file and line 2.
    """
    files = AtlasFiles(tmp_path)
    files.claims.append(
        WriterName("task-1"),
        [claim_of(Statement(subject=thing_key("crm"), predicate=TermName("kind"), value=TextValue(text="system")))],
    )
    with (tmp_path / "claims" / "task-1.jsonl").open("a") as file:
        file.write('{"id": "c-0000000000000000"}\n')

    with pytest.raises(ValueError, match=r"task-1\.jsonl:2"):
        files.claims.read_all()


def test_seed_vocabulary_is_consistent() -> None:
    """
    Arrange: the terms that a new atlas starts with.
    Act: build the vocabulary and list its problems.
    Assert: there are none: each name has one definition and each broader kind is defined.
    """
    assert Vocabulary.from_terms(seed_terms()).term_problems() == []


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param(
            {
                "subject": "billing-repo/reports/revenue.py",
                "predicate": "reads",
                "value": {"thing": "dw/sales/orders/amount"},
            },
            id="a service's code reads a column",
        ),
        pytest.param(
            {
                "subject": "dw/sales/orders/region",
                "predicate": "derived_from",
                "value": {"thing": "crm/public/customer/postal_code"},
                "qualifiers": [
                    {"name": "how", "value": {"text": "computed from part of the input"}},
                    {"name": "expression", "value": {"text": "substr(postal_code, 1, 2)"}},
                    {"name": "by", "value": {"thing": "dw/jobs/load_orders"}},
                ],
            },
            id="a column is computed from part of another column",
        ),
        pytest.param(
            {"subject": "dw/jobs/load_orders", "predicate": "writes", "value": {"thing": "dw/sales/orders"}},
            id="a process populates a table",
        ),
        pytest.param(
            {
                "subject": "dw/sales/orders/total",
                "predicate": "unknown",
                "value": {"text": "Its inputs: the procedure builds the statement at run time."},
            },
            id="a trace stops where the source is not known",
        ),
        pytest.param(
            {
                "subject": "erp/main/clients/client_no",
                "predicate": "represents",
                "value": {"thing": "glossary/customer identifier"},
                "qualifiers": [{"name": "subset", "value": {"text": "region = 'EU'"}}],
            },
            id="a column stores a subset of a concept that another system stores under another name",
        ),
        pytest.param(
            {"subject": "crm", "predicate": "subject_to", "value": {"thing": "glossary/exclude deleted records"}},
            id="a convention applies to every dataset of a system",
        ),
        pytest.param(
            {"subject": "crm", "predicate": "name", "value": {"text": "Customer Relationship Manager"}},
            id="a system has a name beside its key",
        ),
    ],
)
def test_seed_vocabulary_can_state_each_use_case(statement: dict[str, object]) -> None:
    """
    Arrange: one fact from a use case, written with seed terms only.
    Act: check it against the seed vocabulary.
    Assert: it has no problems, so the use case needs no term beyond the seed and no type of its own.
    """
    vocabulary = Vocabulary.from_terms(seed_terms())

    assert vocabulary.statement_problems(Statement.model_validate(statement)) == []


def test_statement_with_undefined_terms_lists_each_one() -> None:
    """
    Arrange: a statement of a kind that is not defined, qualified by a predicate that is not defined.
    Act: check it against the seed vocabulary.
    Assert: each undefined term is named, so an agent can fix the statement or propose the terms.
    """
    statement = Statement(
        subject=thing_key("lake", "events"),
        predicate=TermName("kind"),
        value=TextValue(text="topic"),
        qualifiers=(Qualifier(name=TermName("seen_on"), value=TextValue(text="2026-11-30")),),
    )

    problems = Vocabulary.from_terms(seed_terms()).statement_problems(statement)

    assert problems == ["predicate 'seen_on' is not defined", "kind 'topic' is not defined"]


def test_term_proposed_in_an_atlas_makes_its_statement_acceptable(tmp_path: Path) -> None:
    """
    Arrange: a fact about how long records are kept, for which the seed has no predicate.
    Act: check the statement, then let a writer add the predicate to the atlas and check it again.
    Assert: the statement is refused before and accepted after, with no change to the code.
    """
    files = AtlasFiles(tmp_path)
    files.terms.append(WriterName("seed"), seed_terms())
    statement = Statement(
        subject=thing_key("crm", "public", "audit_log"),
        predicate=TermName("retention"),
        value=TextValue(text="90 days"),
    )
    before = Vocabulary.from_terms(files.terms.read_all()).statement_problems(statement)

    files.terms.append(
        WriterName("task-7"),
        [
            Predicate(
                term="predicate",
                name=TermName("retention"),
                definition="The value says how long records of the subject are kept.",
            )
        ],
    )
    after = Vocabulary.from_terms(files.terms.read_all()).statement_problems(statement)

    assert before == ["predicate 'retention' is not defined"]
    assert after == []


def test_name_with_two_definitions_is_reported() -> None:
    """
    Arrange: the seed terms, and a second definition of a seed predicate from another writer.
    Act: list the problems of the vocabulary.
    Assert: the name is reported, so a person or an agent merges the two definitions.
    """
    second = Predicate(
        term="predicate", name=TermName("grain"), definition="The value is the smallest unit of time in the subject."
    )

    problems = Vocabulary.from_terms([*seed_terms(), second]).term_problems()

    assert problems == ["predicate 'grain' has 2 different definitions"]
