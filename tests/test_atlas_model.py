import random
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from agent_skills_mcp.atlas.base import BareName, WriterName
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Found,
    Method,
    Passage,
    Reason,
    Rejected,
    Report,
    Script,
    State,
    Upheld,
    Verdict,
)
from agent_skills_mcp.atlas.db import AtlasDatabases
from agent_skills_mcp.atlas.files import AtlasFiles
from agent_skills_mcp.atlas.index import claims_about
from agent_skills_mcp.atlas.refs import (
    AnyRef,
    CodebaseRef,
    ConceptRef,
    DataRef,
    DatasetRef,
    FieldRef,
    ProcessRef,
    Ref,
    RuleRef,
    SystemRef,
    container_of,
    key_of,
    parse_key,
)
from agent_skills_mcp.atlas.statements import AnyStatement, Statement, comparison_key, undeclared
from agent_skills_mcp.atlas.sync import sync_index
from tests.atlas_payloads import Payload, concept, dataset, field, parse, process, rule, system


def recorded() -> datetime:
    return datetime(2026, 12, 1, tzinfo=UTC)


def claim_of(payload: Payload) -> Claim:
    evidence = Passage(
        kind="passage",
        document="dw/jobs/load_customers.sql",
        revision="3f2c1d9",
        first_line=4,
        last_line=9,
        quote="select 1",
    )
    return Claim.record(parse(payload), evidence, Script(kind="script", name="sql-reader"), recorded())


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(
            {
                "kind": "access",
                "process": process(
                    {"kind": "codebase", "codebase": "billing"}, "reports/revenue.py", "monthly_revenue"
                ),
                "asset": field("dw", "reports", "top_customers", "customer_id"),
                "mode": "read",
            },
            id="code of a service reads a column",
        ),
        pytest.param(
            {
                "kind": "derivation",
                "target": field("dw", "sales", "customers", "region"),
                "source": field("crm", "public", "customer", "postal_code"),
                "transformation": "transformation",
                "process": process(system("dw"), "jobs", "load_customers"),
                "expression": "substr(postal_code, 1, 2)",
            },
            id="a column is computed from part of another column",
        ),
        pytest.param(
            {
                "kind": "derivation",
                "target": field("dw", "sales", "customers", "customer_key"),
                "source": field("crm", "public", "customer", "customer_id"),
                "transformation": "identity",
            },
            id="a column is a renamed copy",
        ),
        pytest.param(
            {
                "kind": "access",
                "process": process(system("dw"), "jobs", "load_customers"),
                "asset": dataset("dw", "sales", "customers"),
                "mode": "write",
            },
            id="a process populates a table",
        ),
        pytest.param(
            {
                "kind": "gap",
                "subject": field("dw", "sales", "customers", "total"),
                "missing": "derivation",
                "cause": "decided_at_run_time",
            },
            id="a trace stops where the source does not show the inputs",
        ),
        pytest.param(
            {
                "kind": "gap",
                "subject": process(system("dw"), "jobs", "load_customers"),
                "missing": "access",
                "cause": "decided_at_run_time",
            },
            id="a process builds the names of the tables it reads while it runs",
        ),
        pytest.param(
            {
                "kind": "meaning",
                "asset": field("erp", "main", "clients", "client_no"),
                "concept": concept("customer"),
                "match": "narrower",
                "restriction": "region = 'EU'",
            },
            id="a column in a second system stores a subset of the same concept under another name",
        ),
        pytest.param(
            {
                "kind": "rule_scope",
                "rule": rule("exclude-deleted-records"),
                "scope": system("crm"),
                "status": "required",
                "having_field": "deleted_at",
            },
            id="a convention applies to each dataset of a system that has a named field",
        ),
        pytest.param(
            {"kind": "name", "subject": system("crm"), "name": "Customer Relationship Manager"},
            id="a system has a name beside its key",
        ),
        pytest.param(
            {
                "kind": "relationship",
                "left": [field("dw", "sales", "orders", "customer_key")],
                "right": [field("dw", "sales", "customers", "customer_key")],
                "cardinality": "many_to_one",
            },
            id="two tables join on a column",
        ),
    ],
)
def test_use_case_fact_fits_the_domain_model(payload: Payload) -> None:
    """
    Arrange: one fact from a use case, as an agent would return it.
    Act: validate it as a statement and write it back out.
    Assert: it validates, and the text written out reads back as the same statement.
    """
    statement = parse(payload)

    assert parse(statement.model_dump(mode="json")) == statement


@pytest.mark.parametrize(
    ("payload", "problem"),
    [
        pytest.param(
            {"kind": "observation", "text": "customers are soft deleted"}, "kind", id="a kind outside the model"
        ),
        pytest.param(
            {
                "kind": "derivation",
                "target": field("dw", "sales", "customers", "region"),
                "source": field("crm", "public", "customer", "postal_code"),
                "transformation": "copied with a small change",
            },
            "transformation",
            id="free text where a closed list is required",
        ),
        pytest.param(
            {"kind": "meaning", "asset": "the customer table", "concept": concept("customer"), "match": "exact"},
            "asset",
            id="free text where a reference is required",
        ),
        pytest.param(
            {"kind": "name", "subject": system("crm"), "name": "CRM", "confidence": 0.9},
            "confidence",
            id="a field outside the model",
        ),
        pytest.param(
            {
                "kind": "meaning",
                "asset": field("erp", "main", "clients", "client_no"),
                "concept": concept("customer"),
                "match": "exact",
                "restriction": "region = 'EU'",
            },
            "restriction needs match 'narrower'",
            id="a restriction on an exact match",
        ),
        pytest.param(
            {
                "kind": "relationship",
                "left": [field("dw", "sales", "orders", "customer_key"), field("dw", "sales", "orders", "region")],
                "right": [field("dw", "sales", "customers", "customer_key")],
                "cardinality": "many_to_one",
            },
            "same number of fields",
            id="a join with unpaired fields",
        ),
        pytest.param(
            {
                "kind": "rule_scope",
                "rule": rule("exclude-deleted-records"),
                "scope": dataset("crm", "public", "customer"),
                "status": "required",
                "having_field": "deleted_at",
            },
            "having_field needs a system scope",
            id="a field condition on a scope that is one dataset",
        ),
        pytest.param(
            {
                "kind": "derivation",
                "target": field("dw", "sales", "customers", "region"),
                "source": field("dw", "sales", "customers", "region"),
                "transformation": "identity",
            },
            "target and source must differ",
            id="a column derived from itself",
        ),
        pytest.param(
            {
                "kind": "gap",
                "subject": field("dw", "sales", "customers", "total"),
                "missing": "derivation",
                "cause": "decided_at_run_time",
                "detail": "built from a parameter",
            },
            "detail",
            id="free text beside a gap",
        ),
        pytest.param(
            {"kind": "name", "subject": system("system:crm"), "name": "CRM"},
            "without a prefix such as 'system:'",
            id="a key where the bare name of a system is required",
        ),
    ],
)
def test_return_that_does_not_fit_the_domain_model_is_refused(payload: Payload, problem: str) -> None:
    """
    Arrange: an agent's return that breaks the model in one way.
    Act: validate it as a statement.
    Assert: validation fails and the error names the problem, so nothing outside the model enters the atlas.
    """
    with pytest.raises(ValidationError, match=problem):
        parse(payload)


def test_domain_model_is_one_json_schema_that_lists_each_kind() -> None:
    """
    Arrange: the statement type.
    Act: build its JSON schema, which a harness gives to an agent as the required form of its return.
    Assert: the schema lists each kind of statement by its tag.
    """
    schema = TypeAdapter[AnyStatement](Statement).json_schema()

    assert set(schema["discriminator"]["mapping"]) == {
        "system",
        "codebase",
        "dataset",
        "field",
        "process",
        "concept",
        "rule",
        "name",
        "description",
        "derivation",
        "access",
        "meaning",
        "concept_relation",
        "relationship",
        "rule_scope",
        "formula",
        "gap",
    }


def test_key_and_container_follow_from_a_reference() -> None:
    """
    Arrange: a field whose dataset name holds the separator, and a process stored in a system.
    Act: take the key and the container of each.
    Assert: the separator inside a name is encoded, a field is in its dataset, and a process is in its home.
    """
    column = FieldRef(kind="field", system=BareName("crm"), path=("exports/daily",), field="email")
    home = SystemRef(kind="system", system=BareName("dw"))
    job = ProcessRef(kind="process", home=home, path=("jobs", "load_customers"))

    assert key_of(column) == "field:crm/exports%2Fdaily/email"
    assert container_of(column) == DatasetRef(kind="dataset", system=BareName("crm"), path=("exports/daily",))
    assert key_of(job) == "process:system:dw/jobs/load_customers"
    assert container_of(job) == home
    assert container_of(home) is None


def test_statement_about_an_undeclared_thing_is_reported() -> None:
    """
    Arrange: a meaning for a field, where the atlas has declared the field's dataset and nothing else.
    Act: list what is undeclared, first for the meaning alone, then with the field and concept declared beside it.
    Assert: the field and the concept are reported first, and nothing is reported once the same return declares them.
    """
    meaning = parse(
        {
            "kind": "meaning",
            "asset": field("crm", "public", "customer", "customer_id"),
            "concept": concept("customer"),
            "match": "exact",
        }
    )
    declarations = [
        parse({"kind": "field", "ref": field("crm", "public", "customer", "customer_id")}),
        parse({"kind": "concept", "ref": concept("customer"), "definition": "A party that buys from the company."}),
    ]
    declared = {"dataset:crm/public/customer"}

    assert undeclared([meaning], declared) == ["concept:customer", "field:crm/public/customer/customer_id"]
    assert undeclared([meaning, *declarations], declared) == []


def test_declaration_needs_its_container() -> None:
    """
    Arrange: the declaration of a field in an atlas that has not declared the field's dataset.
    Act: list what is undeclared.
    Assert: the dataset is reported, so no thing enters the atlas without the things that contain it.
    """
    declaration = parse({"kind": "field", "ref": field("crm", "public", "customer", "email")})

    assert undeclared([declaration], set()) == ["dataset:crm/public/customer"]


def test_claim_id_is_the_same_when_an_optional_field_is_absent() -> None:
    """
    Arrange: a derivation written without its optional fields, and the same one with them written as empty.
    Act: record a claim for each, and for the derivation with a process added.
    Assert: the two equal statements share an id, and the statement with a process has another id.
    """
    plain: Payload = {
        "kind": "derivation",
        "target": dataset("dw", "sales", "customers"),
        "source": dataset("crm", "public", "customer"),
        "transformation": "identity",
    }

    assert claim_of(plain).id == claim_of({**plain, "process": None, "expression": None}).id
    assert claim_of(plain).id != claim_of({**plain, "process": process(system("dw"), "jobs", "load_customers")}).id


def test_claim_whose_id_does_not_match_its_content_is_rejected() -> None:
    """
    Arrange: the text of a recorded claim, with the quote of its evidence changed afterwards.
    Act: read the changed text as a claim.
    Assert: validation fails, because a claim is never edited.
    """
    edited = claim_of({"kind": "system", "ref": system("crm")}).model_dump_json().replace("select 1", "select 2")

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
    claim = claim_of({"kind": "system", "ref": system("crm")})

    with pytest.raises(ValidationError, match="cannot replace itself"):
        Rejected(
            outcome="rejected",
            claim=claim.id,
            producer=Agent(kind="agent", name="verifier", model="top"),
            recorded=recorded(),
            reason=Reason.not_stated,
            replacement=claim.id,
        )


def test_records_of_several_writers_are_read_back_together(tmp_path: Path) -> None:
    """
    Arrange: an empty atlas folder, and two writers that each hold one claim.
    Act: each writer appends its claim, one writer appends a verdict, then sync the index and read the claims.
    Assert: each writer has its own file, and the index holds the claims written, the first upheld by the verdict.
    """
    files = AtlasFiles(tmp_path)
    by_script = claim_of({"kind": "dataset", "ref": dataset("crm", "public", "customer")})
    by_person = Claim.record(
        parse({"kind": "name", "subject": system("crm"), "name": "Customer Relationship Manager"}),
        Report(kind="report", origin="data team lead", content="CRM is the Customer Relationship Manager."),
        Script(kind="script", name="notes-reader"),
        recorded(),
    )
    verdict = Upheld(
        outcome="upheld",
        claim=by_script.id,
        producer=Agent(kind="agent", name="verifier", model="top"),
        recorded=recorded(),
        method=Method.stated,
    )

    files.claims.append(WriterName("task-1"), [by_script])
    files.claims.append(WriterName("task-2"), [by_person])
    files.verdicts.append(WriterName("task-3"), [verdict])

    with AtlasDatabases() as databases, databases.open(tmp_path).writer.begin() as connection:
        sync_index(connection, tmp_path)
        about_dataset = claims_about(connection, "dataset:crm/public/customer")
        about_system = claims_about(connection, "system:crm")

    assert sorted(path.name for path in (tmp_path / "claims").iterdir()) == ["task-1.jsonl", "task-2.jsonl"]
    assert about_dataset == [Found(claim=by_script, state=State.upheld)]
    assert about_system == [Found(claim=by_person, state=State.unverified)]


def test_unreadable_record_is_reported_with_its_file_and_line(tmp_path: Path) -> None:
    """
    Arrange: a claims file whose second line is not a claim.
    Act: sync the index.
    Assert: the error names the file and line 2.
    """
    files = AtlasFiles(tmp_path)
    files.claims.append(WriterName("task-1"), [claim_of({"kind": "system", "ref": system("crm")})])
    with (tmp_path / "claims" / "task-1.jsonl").open("a") as file:
        file.write('{"id": "c-0000000000000000"}\n')

    with (
        AtlasDatabases() as databases,
        databases.open(tmp_path).writer.begin() as connection,
        pytest.raises(ValueError, match=r"task-1\.jsonl:2"),
    ):
        sync_index(connection, tmp_path)


def test_statements_that_differ_only_in_whitespace_compare_as_one() -> None:
    """
    Arrange: a description whose text spans two lines, the same description on one line, and one whose text
    differs in a word.
    Act: take the comparison key of each.
    Assert: the first two share a key and the third has another, because a required text counts.
    """

    def described(text: str) -> AnyStatement:
        return parse({"kind": "description", "subject": field("dw", "sales", "customers", "region"), "text": text})

    two_lines = described("Two-letter\n   sales area.")

    assert comparison_key(two_lines) == comparison_key(described("Two-letter sales area."))
    assert comparison_key(two_lines) != comparison_key(described("Three-letter sales area."))


@pytest.mark.parametrize(
    ("copied", "other"),
    [
        pytest.param({"expression": "substr(postal_code, 1, 2)"}, {}, id="expression left out"),
        pytest.param(
            {"expression": "substr(postal_code, 1, 2)"}, {"expression": "left(postal_code, 2)"}, id="other expression"
        ),
    ],
)
def test_derivations_that_differ_only_in_an_optional_copy_compare_as_one(copied: Payload, other: Payload) -> None:
    """
    Arrange: a derivation with an expression copied from its source, and the same derivation with another copy or
    none.
    Act: take the comparison key of each, and of a derivation with another transformation.
    Assert: the first two share a key, because an optional copy of source text does not count; the third differs.
    """

    def derivation(transformation: str, details: Payload) -> AnyStatement:
        return parse(
            {
                "kind": "derivation",
                "target": field("dw", "sales", "customers", "region"),
                "source": field("crm", "public", "customer", "postal_code"),
                "transformation": transformation,
                **details,
            }
        )

    assert comparison_key(derivation("transformation", copied)) == comparison_key(derivation("transformation", other))
    assert comparison_key(derivation("transformation", copied)) != comparison_key(derivation("identity", copied))


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(
            {"kind": "rule", "ref": rule("live"), "description": "Only live rows.", "expression": "deleted_at is null"},
            {
                "kind": "rule",
                "ref": rule("live"),
                "description": "Only live rows.",
                "expression": "deleted_at is not null",
            },
            id="rule expression",
        ),
        pytest.param(
            {
                "kind": "meaning",
                "asset": field("shop", "crm", "orders", "amount"),
                "concept": concept("revenue"),
                "match": "narrower",
                "restriction": "status = 'paid'",
            },
            {
                "kind": "meaning",
                "asset": field("shop", "crm", "orders", "amount"),
                "concept": concept("revenue"),
                "match": "narrower",
                "restriction": "status = 'refunded'",
            },
            id="meaning restriction",
        ),
    ],
)
def test_conditions_that_an_agent_writes_count_in_the_comparison(first: Payload, second: Payload) -> None:
    """
    Arrange: two rule declarations whose expressions differ, and two meanings whose restrictions differ.
    Act: take the comparison key of each.
    Assert: the keys differ, because an agent writes such a condition, and another condition is another statement.
    """
    assert comparison_key(parse(first)) != comparison_key(parse(second))


@pytest.mark.parametrize(
    ("verdict", "problem"),
    [
        pytest.param({"outcome": "upheld", "method": "Read the cited lines."}, "method", id="free text as a method"),
        pytest.param({"outcome": "rejected", "reason": "It looks wrong."}, "reason", id="free text as a reason"),
    ],
)
def test_verdict_takes_its_method_or_reason_from_a_closed_list(verdict: Payload, problem: str) -> None:
    """
    Arrange: a verdict whose method or reason is free text.
    Act: validate it.
    Assert: validation fails at that field.
    """
    payload = {
        **verdict,
        "claim": claim_of({"kind": "system", "ref": system("crm")}).id,
        "producer": {"kind": "agent", "name": "verifier", "model": "top"},
        "recorded": recorded().isoformat(),
    }

    with pytest.raises(ValidationError, match=problem):
        TypeAdapter[Upheld | Rejected](Verdict).validate_python(payload)


def ref_of(key: object) -> AnyRef:
    return TypeAdapter[AnyRef](Ref).validate_python(key)


@pytest.mark.parametrize(
    "ref",
    [
        pytest.param(SystemRef(kind="system", system=BareName("crm")), id="system"),
        pytest.param(CodebaseRef(kind="codebase", codebase=BareName("billing-etl")), id="codebase"),
        pytest.param(DatasetRef(kind="dataset", system=BareName("crm"), path=("public", "customer")), id="dataset"),
        pytest.param(
            DatasetRef(kind="dataset", system=BareName("files"), path=("exports/daily", "100% sample", "a%2Fb")),
            id="dataset whose names hold the separator, the escape sign and an escape",
        ),
        pytest.param(
            FieldRef(kind="field", system=BareName("crm"), path=("public", "customer"), field="e-mail address"),
            id="field",
        ),
        pytest.param(FieldRef(kind="field", system=BareName("crm"), path=("a/b",), field="x%y"), id="escaped field"),
        pytest.param(
            ProcessRef(kind="process", home=SystemRef(kind="system", system=BareName("dw")), path=("jobs", "load")),
            id="process in a system",
        ),
        pytest.param(
            ProcessRef(
                kind="process",
                home=CodebaseRef(kind="codebase", codebase=BareName("billing")),
                path=("reports/revenue.py", "Report.monthly"),
            ),
            id="process in code",
        ),
        pytest.param(ConceptRef(kind="concept", concept=BareName("customer")), id="concept"),
        pytest.param(RuleRef(kind="rule", rule=BareName("exclude-deleted-records")), id="rule"),
    ],
)
def test_key_reads_back_as_its_reference(ref: AnyRef) -> None:
    """
    Arrange: a reference of one type.
    Act: print its key, then read the key as that type, as any reference, and as a key alone.
    Assert: each reading gives the same reference, and its key is the printed key.
    """
    key = key_of(ref)

    assert type(ref).model_validate(key) == ref
    assert ref_of(key) == ref
    assert parse_key(key) == ref
    assert key_of(parse_key(key)) == key


def random_refs(rng: random.Random) -> list[AnyRef]:
    """One reference of each type, with names that hold the separator, the escape sign and inner spaces."""

    def slug() -> BareName:
        return BareName("-".join(rng.choice(["a", "b9", "crm", "0"]) for _ in range(rng.randint(1, 3))))

    def name() -> str:
        edge = "ab9/%25F:.-"
        middle = "".join(rng.choice(edge + " ") for _ in range(rng.randint(0, 4)))
        return rng.choice(edge) + middle + rng.choice(edge)

    def names() -> tuple[str, ...]:
        return tuple(name() for _ in range(rng.randint(1, 3)))

    home = rng.choice([SystemRef(kind="system", system=slug()), CodebaseRef(kind="codebase", codebase=slug())])
    return [
        SystemRef(kind="system", system=slug()),
        CodebaseRef(kind="codebase", codebase=slug()),
        DatasetRef(kind="dataset", system=slug(), path=names()),
        FieldRef(kind="field", system=slug(), path=names(), field=name()),
        ProcessRef(kind="process", home=home, path=names()),
        ConceptRef(kind="concept", concept=slug()),
        RuleRef(kind="rule", rule=slug()),
    ]


def test_parse_of_a_printed_key_gives_the_reference_for_generated_names() -> None:
    """
    Arrange: many generated references of each type, with names that hold '/', '%', escapes and spaces.
    Act: print the key of each and read it back as its type.
    Assert: each reads back as the same reference.
    """
    rng = random.Random(20261203)
    refs = [ref for _ in range(300) for ref in random_refs(rng)]

    assert [type(ref).model_validate(key_of(ref)) for ref in refs] == refs


def test_key_of_an_accepted_key_is_that_key_for_generated_text() -> None:
    """
    Arrange: many generated texts that start with a kind and hold names, separators, escapes and spaces.
    Act: read each as a key, and print the key of each that is accepted.
    Assert: some texts are accepted and some refused, and each accepted text is printed unchanged.
    """
    rng = random.Random(20261204)
    kinds = ["system:", "codebase:", "dataset:", "field:", "process:system:", "process:codebase:", "concept:", "rule:"]
    fragments = ["crm", "x y", "%25", "%2F", "%2f", "%", " ", "Q", "-", ""]

    def text() -> str:
        names = "".join(
            "/" + "".join(rng.choice(fragments) for _ in range(rng.randint(1, 2))) for _ in range(rng.randint(0, 3))
        )
        return rng.choice(kinds) + rng.choice(["crm", "a-b", "a--b", "Crm", ""]) + names

    texts = [text() for _ in range(2000)]
    accepted: list[str] = []
    for candidate in texts:
        try:
            ref = parse_key(candidate)
        except ValueError:
            continue
        accepted.append(candidate)
        assert key_of(ref) == candidate

    assert 100 < len(accepted) < len(texts) - 100


@pytest.mark.parametrize(
    ("read", "key", "problem"),
    [
        pytest.param(
            DatasetRef.model_validate,
            "dataset:crm",
            "must be dataset:<system>/<name>/...",
            id="a dataset without a name",
        ),
        pytest.param(
            FieldRef.model_validate,
            "field:crm/customer",
            "must be field:<system>/<dataset names>/<field>",
            id="a field without a dataset",
        ),
        pytest.param(
            SystemRef.model_validate, "system:crm/public", "must be system:<system>", id="a system with a name after it"
        ),
        pytest.param(
            SystemRef.model_validate, "system:CRM", "must be system:<system>", id="a system name that is not a slug"
        ),
        pytest.param(
            DatasetRef.model_validate, "dataset:crm/ customer", "must be dataset:", id="a name that starts with a space"
        ),
        pytest.param(DatasetRef.model_validate, "dataset:crm//customer", "must be dataset:", id="an empty name"),
        pytest.param(
            DatasetRef.model_validate, "dataset:crm/100%", "must be dataset:", id="an escape sign outside an escape"
        ),
        pytest.param(DatasetRef.model_validate, "dataset:crm/a%2fb", "must be dataset:", id="an escape in lower case"),
        pytest.param(
            ProcessRef.model_validate, "process:concept:x/load", "must be process:", id="a process at home in a concept"
        ),
        pytest.param(
            SystemRef.model_validate,
            "dataset:crm/customer",
            "must be system:<system>, not the key of a dataset",
            id="another type",
        ),
        pytest.param(
            TypeAdapter[AnyRef](Ref).validate_python,
            "table:crm/customer",
            "must be a key that starts with system:",
            id="an unknown kind",
        ),
        pytest.param(
            TypeAdapter[DatasetRef | FieldRef](DataRef).validate_python,
            "system:crm",
            "does not match any of the expected tags: 'dataset', 'field'",
            id="a kind outside a union",
        ),
        pytest.param(
            DatasetRef.model_validate,
            "crm.public.customer",
            "must be a key that starts with",
            id="a qualified table name",
        ),
    ],
)
def test_key_in_another_form_is_refused_with_the_expected_form(
    read: Callable[[str], object], key: str, problem: str
) -> None:
    """
    Arrange: a key that differs from the printed form in one way.
    Act: read it as the reference type of its place.
    Assert: validation fails, and the error states the form it expects.
    """
    with pytest.raises(ValidationError, match=re.escape(problem)):
        read(key)


def test_statement_written_with_keys_is_the_statement_written_with_objects() -> None:
    """
    Arrange: a derivation written with keys, and the same derivation written with reference objects.
    Act: parse both and record a claim of each.
    Assert: the statements are equal, the claims share an id, and the record holds the references as objects.
    """
    with_keys: Payload = {
        "kind": "derivation",
        "target": "field:dw/sales/customers/region",
        "source": "field:crm/public/customer/postal_code",
        "transformation": "transformation",
        "process": "process:system:dw/jobs/load_customers",
    }
    with_objects: Payload = {
        "kind": "derivation",
        "target": field("dw", "sales", "customers", "region"),
        "source": field("crm", "public", "customer", "postal_code"),
        "transformation": "transformation",
        "process": process(system("dw"), "jobs", "load_customers"),
    }

    claim = claim_of(with_keys)

    assert parse(with_keys) == parse(with_objects)
    assert claim.id == claim_of(with_objects).id
    assert claim.model_dump(mode="json")["statement"]["source"] == field("crm", "public", "customer", "postal_code")
