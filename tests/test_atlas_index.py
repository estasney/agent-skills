from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Connection, func, select
from sqlalchemy.exc import DatabaseError

from agent_skills_mcp.atlas import orm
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
    Upheld,
)
from agent_skills_mcp.atlas.datasets import RuleInScope
from agent_skills_mcp.atlas.db import time_bound
from agent_skills_mcp.atlas.index import (
    NamedDataset,
    RuleGraph,
    RuleInForce,
    SeenDocument,
    add_records,
    claim_counts,
    claims_about,
    claims_citing,
    contents_of,
    dataset_keys,
    declared_keys,
    describe_dataset,
    documents_below,
    downstream_of,
    find_things,
    index_tables,
    latest_revision,
    processes_and_rules_declared_by,
    query_read_only,
    required_rules,
    rules_in_force,
    rules_reaching,
    things_named_in,
    unverified_by_models,
    upstream_of,
)
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.render import cite, dataset_lines, describe, query_lines, schema_lines
from agent_skills_mcp.atlas.statements import Derivation, RuleStatus, Transformation
from agent_skills_mcp.atlas.submission import RuleExpression
from agent_skills_mcp.atlas.units import Reader, Window
from tests.atlas_db import Atlases, Engines, add_cited_revisions, build_test_project
from tests.atlas_payloads import (
    Payload,
    category,
    concept,
    dataset,
    field,
    glossary,
    parse,
    process,
    rule,
    rule_scope,
    system,
)
from tests.atlas_units import read_by_extractor


def recorded() -> datetime:
    return datetime(2026, 12, 1, tzinfo=UTC)


def claim(payload: Payload) -> Claim:
    return Claim.record(
        parse(payload),
        Report(kind="report", origin="test", content="stated by the test"),
        Script(kind="script", name="test"),
        recorded(),
    )


def load_job() -> Payload:
    return process(system("dw"), "jobs", "load_customers")


def rejected_input() -> Payload:
    return {
        "kind": "derivation",
        "target": field("dw", "sales", "customers", "region"),
        "source": field("erp", "main", "clients", "client_no"),
        "transformation": "transformation",
    }


def loaded_table_is_written() -> Payload:
    return {"kind": "access", "process": load_job(), "asset": dataset("dw", "sales", "customers"), "mode": "write"}


def company_statements() -> list[Payload]:
    """
    A warehouse that the organization owns, fed by a customer system and compared with a second upstream system.

    The customer system marks deleted records. One warehouse job removes them while it loads a table, and a
    second table is a raw copy. A report table reads the loaded table, and a service reads the report table.
    """
    declared_fields = [
        field("crm", "public", "customer", "customer_id"),
        field("crm", "public", "customer", "postal_code"),
        field("crm", "public", "customer", "deleted_at"),
        field("crm", "public", "country", "code"),
        field("erp", "main", "clients", "client_no"),
        field("dw", "staging", "customer_raw", "customer_id"),
        field("dw", "sales", "customers", "customer_key"),
        field("dw", "sales", "customers", "region"),
        field("dw", "sales", "customers", "total"),
        field("dw", "reports", "top_customers", "customer_key"),
    ]
    declared_datasets = [
        dataset("crm", "public", "customer"),
        dataset("crm", "public", "country"),
        dataset("erp", "main", "clients"),
        dataset("dw", "staging", "customer_raw"),
        dataset("dw", "sales", "customers"),
        dataset("dw", "reports", "top_customers"),
    ]
    revenue_report = process({"kind": "codebase", "codebase": "billing"}, "reports/revenue.py", "monthly_revenue")
    return [
        *({"kind": "system", "ref": system(name)} for name in ("crm", "erp", "dw")),
        {"kind": "codebase", "ref": {"kind": "codebase", "codebase": "billing"}},
        *({"kind": "dataset", "ref": ref} for ref in declared_datasets),
        *({"kind": "field", "ref": ref} for ref in declared_fields),
        {"kind": "process", "ref": load_job()},
        {"kind": "process", "ref": revenue_report},
        {"kind": "concept", "ref": concept("customer"), "definition": "A party that buys from the company."},
        {
            "kind": "rule",
            "ref": rule("exclude-deleted-records"),
            "description": "A deleted record stays in the table with the time of its deletion.",
            "expression": "deleted_at is null",
        },
        {"kind": "name", "subject": system("crm"), "name": "Customer Relationship Manager"},
        {"kind": "description", "subject": concept("customer"), "text": "A party that buys from the company."},
        {
            "kind": "rule_scope",
            "rule": rule("exclude-deleted-records"),
            "scope": system("crm"),
            "status": "required",
            "having_field": "deleted_at",
        },
        {
            "kind": "rule_scope",
            "rule": rule("exclude-deleted-records"),
            "scope": dataset("dw", "sales", "customers"),
            "status": "holds",
        },
        loaded_table_is_written(),
        {
            "kind": "derivation",
            "target": dataset("dw", "sales", "customers"),
            "source": field("crm", "public", "customer", "deleted_at"),
            "transformation": "filter",
            "process": load_job(),
            "expression": "deleted_at is null",
        },
        {
            "kind": "derivation",
            "target": field("dw", "sales", "customers", "customer_key"),
            "source": field("crm", "public", "customer", "customer_id"),
            "transformation": "identity",
            "process": load_job(),
        },
        {
            "kind": "derivation",
            "target": field("dw", "sales", "customers", "region"),
            "source": field("crm", "public", "customer", "postal_code"),
            "transformation": "transformation",
            "process": load_job(),
            "expression": "substr(postal_code, 1, 2)",
        },
        rejected_input(),
        {
            "kind": "gap",
            "subject": field("dw", "sales", "customers", "total"),
            "missing": "derivation",
            "cause": "decided_at_run_time",
        },
        {
            "kind": "derivation",
            "target": field("dw", "staging", "customer_raw", "customer_id"),
            "source": field("crm", "public", "customer", "customer_id"),
            "transformation": "identity",
        },
        {
            "kind": "derivation",
            "target": field("dw", "reports", "top_customers", "customer_key"),
            "source": field("dw", "sales", "customers", "customer_key"),
            "transformation": "identity",
        },
        {
            "kind": "access",
            "process": revenue_report,
            "asset": field("dw", "reports", "top_customers", "customer_key"),
            "mode": "read",
        },
        {
            "kind": "meaning",
            "asset": field("crm", "public", "customer", "customer_id"),
            "concept": concept("customer"),
            "match": "exact",
        },
        {
            "kind": "meaning",
            "asset": field("erp", "main", "clients", "client_no"),
            "concept": concept("customer"),
            "match": "narrower",
            "restriction": "region = 'EU'",
        },
    ]


@pytest.fixture
def databases() -> Iterator[Atlases]:
    with Atlases() as opened:
        yield opened


def indexed(
    databases: Atlases,
    root: Path,
    claims: Iterable[Claim],
    verdicts: Iterable[Upheld | Rejected] = (),
    readings: Iterable[Reading] = (),
) -> Engines:
    """Cited revisions stored without text."""
    database = databases.open_with_project(root)
    claims, readings = list(claims), list(readings)
    with database.writer.begin() as connection:
        add_cited_revisions(connection, claims, readings)
        add_records(connection, build_test_project().id, claims, verdicts, readings)
    return database


@pytest.fixture
def company_database(databases: Atlases, tmp_path: Path) -> Engines:
    verifier = Agent(kind="agent", name="verifier", model="top")
    verdicts = [
        Rejected(
            outcome="rejected",
            claim=claim(rejected_input()).id,
            producer=verifier,
            recorded=recorded(),
            reason=Reason.wrong_thing,
        ),
        Upheld(
            outcome="upheld",
            claim=claim(loaded_table_is_written()).id,
            producer=verifier,
            recorded=recorded(),
            method=Method.stated,
        ),
    ]
    return indexed(databases, tmp_path, [claim(payload) for payload in company_statements()], verdicts)


@pytest.fixture
def company(company_database: Engines) -> Iterator[Connection]:
    with company_database.reader.connect() as connection:
        yield connection


def derivations(found: list[Found]) -> list[Derivation]:
    statements: list[Derivation] = []
    for item in found:
        match item.claim.statement:
            case Derivation() as derivation:
                statements.append(derivation)
            case other:
                raise TypeError(f"expected a derivation, got {other.kind}")
    return statements


def test_assets_that_a_codebase_needs_include_what_its_reads_come_from(company: Connection) -> None:
    """
    Arrange: a codebase with one process that reads one column of a report table.
    Act: select what the processes of the codebase read, then follow those assets upstream.
    Assert: the column that is read comes from a warehouse column, an upstream column and the upstream field that filters them.
    """
    read = list(
        company.scalars(
            select(orm.Access.asset)
            .join(orm.Thing, orm.Thing.key == orm.Access.process)
            .where(orm.Thing.container == "codebase:billing", orm.Access.mode == "read")
        )
    )

    sources = {key_of(derivation.source) for derivation in derivations(upstream_of(company, read))}

    assert read == ["field:dw/reports/top_customers/customer_key"]
    assert sources == {
        "field:dw/sales/customers/customer_key",
        "field:crm/public/customer/customer_id",
        "field:crm/public/customer/deleted_at",
    }


def test_origin_of_a_computed_column_shows_how_it_is_computed(company: Connection) -> None:
    """
    Arrange: a column computed from part of an upstream column, and a rejected claim that names a second input.
    Act: follow the column upstream and keep the inputs that supply its value.
    Assert: one input is found with its transformation and expression, and the rejected input is absent.
    """
    upstream = derivations(upstream_of(company, ["field:dw/sales/customers/region"]))

    (direct,) = [
        derivation
        for derivation in upstream
        if isinstance(derivation.transformation, Transformation) and derivation.transformation.is_direct
    ]
    assert key_of(direct.source) == "field:crm/public/customer/postal_code"
    assert direct.transformation.value == "transformation"
    assert direct.expression == "substr(postal_code, 1, 2)"


def test_process_that_populates_a_table_is_a_plain_selection(company: Connection) -> None:
    """
    Arrange: a job that writes a table, with a verdict that upholds the claim.
    Act: select the writers of the table with the state of each claim.
    Assert: the job is the one writer and its claim is upheld.
    """
    writers = company.execute(
        select(orm.Access.process, orm.Claim.state)
        .join(orm.Claim, orm.Claim.id == orm.Access.claim)
        .where(orm.Access.asset == "dataset:dw/sales/customers", orm.Access.mode == "write")
    ).all()

    assert writers == [("process:system:dw/jobs/load_customers", State.upheld)]


def test_column_whose_inputs_are_not_known_has_a_gap(company: Connection) -> None:
    """
    Arrange: a column that a job builds at run time, so no derivation is recorded.
    Act: follow the column upstream, then select its gaps.
    Assert: no field supplies its value, and the gap says which statement is missing and why.
    """
    upstream = derivations(upstream_of(company, ["field:dw/sales/customers/total"]))
    gaps = company.execute(
        select(orm.Gap.missing, orm.Gap.cause).where(orm.Gap.subject == "field:dw/sales/customers/total")
    ).all()

    assert [
        derivation
        for derivation in upstream
        if isinstance(derivation.transformation, Transformation) and derivation.transformation.is_direct
    ] == []
    assert gaps == [("derivation", "decided_at_run_time")]


def test_upstream_systems_of_a_dataset_are_named_by_its_sources(company: Connection) -> None:
    """
    Arrange: a report table whose column comes from a loaded table, which a job loads from one upstream system.
    Act: follow the fields of the report table upstream and keep the system of each source.
    Assert: the warehouse and the one upstream system in use are found, and the second upstream system is not.
    """
    fields = list(
        company.scalars(select(orm.Thing.key).where(orm.Thing.container == "dataset:dw/reports/top_customers"))
    )

    systems = {derivation.source.system for derivation in derivations(upstream_of(company, fields))}

    assert systems == {"dw", "crm"}


def test_things_derived_from_an_upstream_column_are_found_downstream(company: Connection) -> None:
    """
    Arrange: an upstream column that the warehouse copies into a raw table and a loaded table, and from there into a report.
    Act: follow the upstream column downstream.
    Assert: all three copies are found.
    """
    downstream = derivations(downstream_of(company, ["field:crm/public/customer/customer_id"]))

    assert {key_of(derivation.target) for derivation in downstream} == {
        "field:dw/staging/customer_raw/customer_id",
        "field:dw/sales/customers/customer_key",
        "field:dw/reports/top_customers/customer_key",
    }


def test_columns_that_store_one_concept_are_grouped_with_their_limits(company: Connection) -> None:
    """
    Arrange: two columns with different names in two systems that store one concept, one of them for a subset.
    Act: select the columns by concept.
    Assert: both columns are found for the concept, and the subset condition is on the column it limits.
    """
    rows = company.execute(
        select(orm.Meaning.asset, orm.Meaning.match, orm.Meaning.restriction)
        .where(orm.Meaning.concept == "concept:customer")
        .order_by(orm.Meaning.asset)
    ).all()

    assert rows == [
        ("field:crm/public/customer/customer_id", "exact", None),
        ("field:erp/main/clients/client_no", "narrower", "region = 'EU'"),
    ]


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        pytest.param(
            "field:crm/public/customer/customer_id",
            [RuleStatus.required],
            id="a column of a dataset that has the named field",
        ),
        pytest.param("dataset:crm/public/country", [], id="a dataset of the same system without the named field"),
        pytest.param(
            "field:dw/staging/customer_raw/customer_id",
            [RuleStatus.required],
            id="a raw copy in another system",
        ),
        pytest.param(
            "field:dw/sales/customers/customer_key",
            [RuleStatus.holds],
            id="a column of the table whose load applies the rule",
        ),
        pytest.param(
            "field:dw/reports/top_customers/customer_key",
            [RuleStatus.holds],
            id="a column two steps after the table that applies the rule",
        ),
    ],
)
def test_rule_follows_the_data_until_a_dataset_satisfies_it(
    company: Connection, key: str, expected: list[RuleStatus]
) -> None:
    """
    Arrange: a rule required on each dataset of a system that has a named field, and one loaded table where it holds.
    Act: ask which rules are in force for a thing.
    Assert: the rule is required up to the table that satisfies it, holds from there on, and is absent where the field is absent.
    """
    assert [in_force.status for in_force in rules_in_force(company, key)] == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("relationship", ["system:crm"], id="a name that a claim gives"),
        pytest.param(
            "TOP_CUST", ["dataset:dw/reports/top_customers"], id="the name of the thing, in another letter case"
        ),
        pytest.param("buys from", ["concept:customer"], id="words of a description"),
    ],
)
def test_thing_is_found_by_any_of_its_names(company: Connection, text: str, expected: list[str]) -> None:
    """
    Arrange: a system with a full name beside its key, and a table known only by its own name.
    Act: find things by part of a name.
    Assert: the thing with that name is found.
    """
    assert find_things(company, text) == expected


def test_rejected_claim_keeps_its_record_and_leaves_the_statement_tables(company: Connection) -> None:
    """
    Arrange: a derivation that a verdict rejected.
    Act: select its claim, and select the derivation by its source.
    Assert: the claim is stored as rejected, and no derivation names the source.
    """
    states = list(company.scalars(select(orm.Claim.state).where(orm.Claim.id == claim(rejected_input()).id)))
    stored = company.scalar(
        select(func.count())
        .select_from(orm.Derivation)
        .where(orm.Derivation.source == "field:erp/main/clients/client_no")
    )

    assert states == [State.rejected]
    assert stored == 0


def passage(document: str, first_line: int, last_line: int, quote: str) -> Passage:
    return Passage(
        kind="passage", document=document, revision="r1", first_line=first_line, last_line=last_line, quote=quote
    )


def extracted(payload: Payload, evidence: Passage) -> Claim:
    return Claim.record(parse(payload), evidence, Agent(kind="agent", name="reader", model="small"), recorded())


def imported(payload: Payload, evidence: Passage) -> Claim:
    return Claim.record(parse(payload), evidence, Script(kind="script", name="catalog"), recorded())


def customer() -> Payload:
    return dataset("crm", "public", "customer")


def email() -> Payload:
    return field("crm", "public", "customer", "email")


def customer_claims() -> list[Claim]:
    """
    A customer table whose fields a catalog import declares, with a name from code, a description from the
    catalog, and a description that an agent read from the rendering of the table itself.
    """
    return [
        claim({"kind": "system", "ref": system("crm")}),
        claim({"kind": "dataset", "ref": customer()}),
        imported({"kind": "field", "ref": email(), "data_type": "varchar"}, passage("rows:crm.csv", 2, 2, "email")),
        imported(
            {"kind": "field", "ref": field("crm", "public", "customer", "id"), "data_type": "integer"},
            passage("rows:crm.csv", 3, 3, "id"),
        ),
        imported(
            {"kind": "description", "subject": email(), "text": "Where the\ncustomer gets mail."},
            passage("rows:crm.csv", 2, 2, "email"),
        ),
        extracted({"kind": "name", "subject": email(), "name": "E-Mail"}, passage("app/models.py", 3, 4, "E-Mail")),
        extracted(
            {"kind": "description", "subject": customer(), "text": "One row per buyer."},
            passage("app/models.py", 10, 10, "buyer"),
        ),
        extracted(
            {"kind": "description", "subject": email(), "text": "Read from the rendering."},
            passage("dataset:crm/public/customer", 2, 2, "email"),
        ),
    ]


@pytest.fixture
def customers(databases: Atlases, tmp_path: Path) -> Iterator[Connection]:
    with indexed(databases, tmp_path, customer_claims()).reader.connect() as connection:
        yield connection


def test_declared_keys_are_the_things_with_a_live_declaration(customers: Connection) -> None:
    """
    Arrange: a system, a table and two fields declared by a catalog and a script.
    Act: read the declared keys.
    Assert: each declared thing is there, with the default glossary of the project.
    """
    assert declared_keys(customers) == {
        "glossary:shop-0000",
        "system:crm",
        "dataset:crm/public/customer",
        "field:crm/public/customer/email",
        "field:crm/public/customer/id",
    }


def test_thing_stays_declared_while_another_declaration_lives(databases: Atlases, tmp_path: Path) -> None:
    """
    Arrange: a system declared by two reports, and a verdict that rejects the report stored first.
    Act: read the declared keys.
    Assert: the system is still declared.
    """
    first = claim({"kind": "system", "ref": system("crm")})
    second = Claim.record(
        parse({"kind": "system", "ref": system("crm")}),
        Report(kind="report", origin="user", content="crm is ours"),
        Script(kind="script", name="test"),
        recorded(),
    )
    verdict = Rejected(
        outcome="rejected",
        claim=first.id,
        producer=Agent(kind="agent", name="verifier", model="top"),
        recorded=recorded(),
        reason=Reason.not_stated,
    )

    database = indexed(databases, tmp_path, [first, second], [verdict])

    with database.reader.connect() as connection:
        assert declared_keys(connection) == {"glossary:shop-0000", "system:crm"}


def test_claims_about_a_thing_render_one_line_each(customers: Connection) -> None:
    """
    Arrange: a field with a declaration, a name and two descriptions.
    Act: read the claims about the field and render them.
    Assert: each claim is one line with its state and citation.
    """
    lines = [
        (found.state, describe(found.claim.statement), cite(found.claim))
        for found in claims_about(customers, "field:crm/public/customer/email")
    ]

    assert len(lines) == 4
    assert all(state is State.unverified and "\n" not in text for state, text, _ in lines)
    assert any(citation == "app/models.py@r1#L3-L4" and "'E-Mail'" in text for _, text, citation in lines)


def test_claims_citing_a_window_hold_only_its_lines(customers: Connection) -> None:
    """
    Arrange: claims that cite lines 3-4 and line 10 of one document.
    Act: read the claims that cite lines 1-5.
    Assert: only the claim on lines 3-4 is found, with its producer kind.
    """
    found = claims_citing(customers, Window(document="app/models.py", revision="r1", first_line=1, last_line=5))

    assert [(item.claim.statement.kind, item.claim.producer.kind, item.state) for item in found] == [
        ("name", "agent", State.unverified)
    ]


def test_review_skips_claims_that_a_script_produced(customers: Connection) -> None:
    """
    Arrange: unverified passage claims of an agent and of a catalog script.
    Act: read the unverified claims of models.
    Assert: only the agent's claims are listed.
    """
    assert {cite(claim).split("@")[0] for claim in unverified_by_models(customers)} == {
        "app/models.py",
        "dataset:crm/public/customer",
    }


def test_dataset_renders_one_line_per_field_without_its_own_rendering(customers: Connection) -> None:
    """
    Arrange: a table with two fields, and a description that cites the rendering of the table.
    Act: describe the table and render it.
    Assert: the table and each field have one line, and the description from the rendering is absent.
    """
    lines = dataset_lines(describe_dataset(customers, "dataset:crm/public/customer"))

    assert lines == (
        "dataset:crm/public/customer | One row per buyer.",
        "field:crm/public/customer/email type varchar named 'E-Mail' | Where the customer gets mail.",
        "field:crm/public/customer/id type integer",
    )


def test_unknown_dataset_is_refused(customers: Connection) -> None:
    """
    Arrange: an index without the named dataset.
    Act: describe it.
    Assert: the lookup fails.
    """
    with pytest.raises(LookupError):
        describe_dataset(customers, "dataset:crm/public/orders")


def test_dataset_keys_of_a_system(customers: Connection) -> None:
    """
    Arrange: a system with one table.
    Act: read the dataset keys of the system.
    Assert: the table is the one key.
    """
    assert dataset_keys(customers, "system:crm") == ["dataset:crm/public/customer"]


def test_claim_counts_hold_every_state(company: Connection) -> None:
    """
    Arrange: claims with one upheld and one rejected.
    Act: count the claims by state.
    Assert: every state is counted, and the counts add up to all claims with the default glossary of the project.
    """
    counts = claim_counts(company)

    assert list(counts) == list(State)
    assert (counts[State.upheld], counts[State.rejected], counts[State.stale]) == (1, 1, 0)
    assert sum(counts.values()) == len(company_statements()) + 1


def test_read_only_query_reads_the_index_tables_and_the_view(company: Connection) -> None:
    """
    Arrange: an index with claims, and a rule scope on a table.
    Act: join two index tables with a key as a parameter, and select from the view of rule scopes.
    Assert: both statements run and return the rows of the index.
    """
    joined = query_read_only(
        company,
        "select count(*) from claim join mention on mention.claim = claim.id where mention.key = :key",
        {"key": "system:crm"},
        10,
    )
    scopes = query_read_only(company, "select scope, status from rule_in_scope order by scope", {}, 10)

    assert joined.rows != ((0,),)
    assert ("dataset:dw/sales/customers", "holds") in scopes.rows


@pytest.mark.parametrize(
    ("sql", "parameters"),
    [
        pytest.param("delete from claim", {}, id="delete"),
        pytest.param("create table extra (x)", {}, id="create"),
        pytest.param("pragma user_version = 1", {}, id="pragma"),
        pytest.param("attach :path as extra", {"path": ":memory:"}, id="attach"),
        pytest.param("select count(*) from task", {}, id="ledger table"),
        pytest.param("delete from claim where id = :id", {"id": "x"}, id="delete with a parameter"),
    ],
)
def test_read_only_query_refuses_what_is_not_a_read_of_the_index(
    company_database: Engines, company: Connection, sql: str, parameters: dict[str, str]
) -> None:
    """
    Arrange: an index with claims.
    Act: run a write, a pragma, an attach or a read of a ledger table.
    Assert: the database refuses it, and the claims are unchanged.
    """
    with pytest.raises(DatabaseError, match="not authorized"):
        query_read_only(company, sql, parameters, 10)

    with company_database.reader.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(orm.Claim)) == len(company_statements()) + 1


def test_read_only_query_runs_one_statement_only(company: Connection) -> None:
    """
    Arrange: an index with claims.
    Act: send a select followed by a delete.
    Assert: the driver refuses the second statement, so neither runs.
    """
    with pytest.raises(DatabaseError, match="one statement at a time"):
        query_read_only(company, "select 1; delete from claim", {}, 10)


def test_read_only_query_that_does_not_end_is_stopped(company: Connection) -> None:
    """
    Arrange: an index with claims, and a time bound of a tenth of a second.
    Act: count the rows of a recursive common table expression without an end.
    Assert: the database interrupts the statement, which raises a timeout.
    """
    sql = "with recursive n (x) as (select 1 union all select x + 1 from n) select count(*) from n"

    with pytest.raises(TimeoutError), time_bound(company, timedelta(milliseconds=100)):
        query_read_only(company, sql, {}, 10)


def test_read_only_query_binds_a_key_and_a_pattern_with_colons(company: Connection) -> None:
    """
    Arrange: an index with keys that hold colons.
    Act: select a key by the key and by a pattern in which a colon follows a percent sign, both as parameters.
    Assert: the key is found.
    """
    result = query_read_only(
        company,
        "select distinct key from mention where key = :key and key like :pattern",
        {"key": "dataset:dw/sales/customers", "pattern": "%:dw/%"},
        10,
    )

    assert result.rows == (("dataset:dw/sales/customers",),)


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("x' or '1' = '1", id="quote and condition"),
        pytest.param("x'; delete from claim; --", id="quote and second statement"),
    ],
)
def test_read_only_query_reads_a_parameter_as_plain_data(
    company_database: Engines, company: Connection, value: str
) -> None:
    """
    Arrange: an index with claims.
    Act: select the claims with a key equal to a value that holds a quote and SQL, and select the value itself.
    Assert: no claim matches, the value comes back unchanged, and the claims are unchanged.
    """
    matched = query_read_only(
        company,
        "select count(*) from claim join mention on mention.claim = claim.id where mention.key = :key",
        {"key": value},
        10,
    )
    echoed = query_read_only(company, "select :value", {"value": value}, 10)

    assert matched.rows == ((0,),)
    assert echoed.rows == ((value,),)
    with company_database.reader.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(orm.Claim)) == len(company_statements()) + 1


def test_read_only_query_names_every_name_without_a_value_and_every_unused_value(company: Connection) -> None:
    """
    Arrange: an index with claims.
    Act: send a statement with two names without a value, with one parameter that the statement does not name.
    Assert: one error names both names of the statement and the unused parameter, and shows how to pass a value.
    """
    sql = "select key from mention where key = :key and claim = :claim"

    with pytest.raises(ValueError, match="Put each value in parameters") as raised:
        query_read_only(company, sql, {"kind": "dataset"}, 10)

    assert str(raised.value).splitlines() == [
        "The statement names :claim, and parameters holds no value for it.",
        "The statement names :key, and parameters holds no value for it.",
        "parameters holds 'kind', which the statement does not name as :kind. Remove it, or name it.",
        "Put each value in parameters and name it in the statement as :name, as in "
        '`select kind from thing where key = :key` with parameters {"key": "dataset:shop/crm/customer"}.',
    ]


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("select kind from mention where key = 'dataset:dw/sales/customers'", id="key literal"),
        pytest.param("select count(*) from claim where state = 'upheld'", id="literal without a colon"),
        pytest.param("select x'41'", id="blob literal"),
        pytest.param("select count(*) from claim -- the claims' count", id="apostrophe in a comment"),
    ],
)
def test_read_only_query_refuses_quoted_text(company: Connection, sql: str) -> None:
    """
    Arrange: an index with claims.
    Act: send a statement that holds a single quote: a text literal with or without a colon, a blob literal, or a
    comment with an apostrophe.
    Assert: the statement is refused with the help that names parameters.
    """
    with pytest.raises(ValueError, match="single quote") as raised:
        query_read_only(company, sql, {}, 10)

    assert str(raised.value).splitlines() == [
        "The statement holds a single quote. It holds no quoted text, not even in a comment.",
        "Put each value in parameters and name it in the statement as :name, as in "
        '`select kind from thing where key = :key` with parameters {"key": "dataset:shop/crm/customer"}.',
    ]


def test_read_only_query_reads_a_double_quoted_word_only_as_a_name(company: Connection) -> None:
    """
    Arrange: an index with claims.
    Act: select a double-quoted word that names no column, then a real column quoted in each of SQLite's three ways.
    Assert: the database refuses the unknown name instead of reading it as text, and the quoted columns are read.
    """
    with pytest.raises(DatabaseError, match="no such column"):
        query_read_only(company, 'select count(*) from claim where state = "upheld"', {}, 10)
    quoted = query_read_only(company, 'select "state", `state`, [state] from claim order by id limit 1', {}, 10)

    assert quoted.columns == ("state", "state", "state")
    assert len(set(quoted.rows[0])) == 1
    assert quoted.rows[0][0] in set(State)


def test_read_only_query_returns_at_most_the_row_limit(company: Connection) -> None:
    """
    Arrange: an index with more claims than the row limit.
    Act: select the claim states with a limit of two rows.
    Assert: two rows are rendered after the header, and a last line says that rows were left out.
    """
    result = query_read_only(company, "select kind, state from claim order by id", {}, 2)

    assert result.truncated
    assert len(query_lines(result)) == 4
    assert query_lines(result)[0] == "kind | state"


def test_schema_lists_each_table_with_its_columns() -> None:
    """
    Arrange: the tables and the view of the index.
    Act: render them.
    Assert: one line per table, with the columns of the derivation table and of the view, and comments below.
    """
    lines = schema_lines(index_tables())
    table_lines = [line for line in lines if not line.startswith(" ")]

    assert "derivation: id, claim, target, source, transformation, direct, process, expression" in table_lines
    assert "rule_in_scope: claim, rule, scope, status" in table_lines
    assert "  status: 'required' or 'holds'." in lines
    assert len(table_lines) == len(set(table_lines))


def test_contents_of_a_dataset_are_its_fields_with_types(customers: Connection) -> None:
    """
    Arrange: a table with two typed fields.
    Act: read the contents of the table and of its system.
    Assert: the fields with their types, and the table without a type.
    """
    assert [(item.key, item.data_types) for item in contents_of(customers, "dataset:crm/public/customer")] == [
        ("field:crm/public/customer/email", ("varchar",)),
        ("field:crm/public/customer/id", ("integer",)),
    ]
    assert [(item.key, item.data_types) for item in contents_of(customers, "system:crm")] == [
        ("dataset:crm/public/customer", ())
    ]


def test_gap_of_a_process_is_stored_and_rendered(databases: Atlases, tmp_path: Path) -> None:
    """
    Arrange: a job whose reads the source builds at run time, stated as a gap of the job.
    Act: index it, select the gap, and render the claims about the job.
    Assert: the gap is stored on the job and is one of its claim lines.
    """
    gap = claim({"kind": "gap", "subject": load_job(), "missing": "access", "cause": "decided_at_run_time"})
    database = indexed(databases, tmp_path, [*(claim(payload) for payload in company_statements()), gap])

    with database.reader.connect() as connection:
        stored = connection.execute(select(orm.Gap.subject, orm.Gap.missing).where(orm.Gap.claim == gap.id)).all()
        lines = [
            (found.claim.id, found.state, describe(found.claim.statement), cite(found.claim))
            for found in claims_about(connection, "process:system:dw/jobs/load_customers")
        ]

    assert stored == [("process:system:dw/jobs/load_customers", "access")]
    assert (
        gap.id,
        State.unverified,
        "process:system:dw/jobs/load_customers has no known access (decided_at_run_time)",
        "reported by test",
    ) in lines


def test_dataset_rendering_shows_its_writers_sources_and_rules(company: Connection) -> None:
    """
    Arrange: a loaded table that a job writes, filtered from an upstream table on which a rule is required.
    Act: describe the loaded table and render it.
    Assert: the lines name the job, the filter with its expression, the rule that holds, and then the fields.
    """
    lines = dataset_lines(describe_dataset(company, "dataset:dw/sales/customers"))

    assert lines == (
        "dataset:dw/sales/customers",
        "written by process:system:dw/jobs/load_customers",
        "derived from field:crm/public/customer/deleted_at (filter) [deleted_at is null]",
        "rule rule:exclude-deleted-records holds [deleted_at is null]",
        "field:dw/sales/customers/customer_key",
        "field:dw/sales/customers/region",
        "field:dw/sales/customers/total",
    )


def test_dataset_rendering_leaves_out_a_rule_scope_read_from_the_rendering(databases: Atlases, tmp_path: Path) -> None:
    """
    Arrange: a rule scope on a table that an agent read from the rendering of the table itself.
    Act: describe the table.
    Assert: the rule is absent, so the extraction does not change the text it cites.
    """
    rule_claims = [
        claim({"kind": "rule", "ref": rule("active-only"), "description": "Only active rows.", "expression": "active"}),
        extracted(
            {"kind": "rule_scope", "rule": rule("active-only"), "scope": customer(), "status": "required"},
            passage("dataset:crm/public/customer", 1, 1, "customer"),
        ),
    ]
    database = indexed(databases, tmp_path, [*customer_claims(), *rule_claims])

    with database.reader.connect() as connection:
        assert describe_dataset(connection, "dataset:crm/public/customer").rules == ()


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        pytest.param(
            "dataset:crm/public/customer",
            [RuleExpression(rule="rule:exclude-deleted-records", expression="deleted_at is null")],
            id="a dataset of the system that has the named field",
        ),
        pytest.param("dataset:dw/sales/customers", [], id="a dataset whose load applies the rule"),
    ],
)
def test_required_rules_of_a_dataset_carry_their_expression(
    company: Connection, key: str, expected: list[RuleExpression]
) -> None:
    """
    Arrange: a rule required on a source system, which holds on a table whose load applies it.
    Act: read the required rules of a dataset.
    Assert: the rule with its expression on the source, and nothing on the loaded table.
    """
    assert required_rules(company, key) == expected


def test_required_rules_leave_out_a_rule_that_only_reaches_through_sources(databases: Atlases, tmp_path: Path) -> None:
    """
    Arrange: a rule required on a source table, and a raw copy of that table with no scope of the rule.
    Act: read the rules in force and the required rules of the copy and of the source.
    Assert: the rule is required on the copy through its source, but only the source requires it by a scope of
    its own, so a derivation from the copy needs no scope of the rule.
    """
    source = dataset("crm", "public", "customer")
    copy = dataset("dw", "staging", "customer_raw")
    payloads: list[Payload] = [
        *({"kind": "system", "ref": system(name)} for name in ("crm", "dw")),
        {"kind": "dataset", "ref": source},
        {"kind": "dataset", "ref": copy},
        {"kind": "rule", "ref": rule("live"), "description": "Deleted rows stay.", "expression": "live"},
        {"kind": "rule_scope", "rule": rule("live"), "scope": source, "status": "required"},
        {"kind": "derivation", "target": copy, "source": source, "transformation": "identity"},
    ]
    database = indexed(databases, tmp_path, [claim(payload) for payload in payloads])

    with database.reader.connect() as connection:
        in_force = [
            (found.rule, found.status, found.own)
            for found in rules_in_force(connection, "dataset:dw/staging/customer_raw")
        ]
        required_on_copy = required_rules(connection, "dataset:dw/staging/customer_raw")
        required_on_source = required_rules(connection, "dataset:crm/public/customer")

    assert in_force == [("rule:live", RuleStatus.required, False)]
    assert required_on_copy == []
    assert required_on_source == [RuleExpression(rule="rule:live", expression="live")]


def upheld_scope(scope: Payload, status: str) -> Found:
    return Found(claim=claim(rule_scope("live", scope, status)), state=State.upheld)


def test_scope_on_a_container_decides_before_a_source() -> None:
    """
    Arrange: a field whose dataset has a scope where the rule holds, and a source of the dataset that requires it.
    Act: work out the rules that reach the field.
    Assert: the scope on the dataset decides, and the rule is the field's own.
    """
    holds = upheld_scope(dataset("dw", "sales", "customers"), "holds")
    required = upheld_scope(dataset("crm", "public", "customer"), "required")
    graph = RuleGraph(
        key="field:dw/sales/customers/region",
        containers={
            "field:dw/sales/customers/region": "dataset:dw/sales/customers",
            "dataset:dw/sales/customers": "system:dw",
        },
        sources={"dataset:dw/sales/customers": ["dataset:crm/public/customer"]},
        scopes={"rule:live": {"dataset:dw/sales/customers": [holds], "dataset:crm/public/customer": [required]}},
    )

    rules = rules_reaching(graph)

    assert rules == [RuleInForce(rule="rule:live", status=RuleStatus.holds, decided_by=(holds,), own=True)]


def test_nearest_scope_in_the_container_chain_decides() -> None:
    """
    Arrange: a field with a scope where the rule holds, in a dataset with a scope that requires the rule.
    Act: work out the rules that reach the field.
    Assert: the scope on the field decides.
    """
    holds = upheld_scope(field("dw", "sales", "customers", "region"), "holds")
    required = upheld_scope(dataset("dw", "sales", "customers"), "required")
    graph = RuleGraph(
        key="field:dw/sales/customers/region",
        containers={"field:dw/sales/customers/region": "dataset:dw/sales/customers"},
        sources={},
        scopes={"rule:live": {"field:dw/sales/customers/region": [holds], "dataset:dw/sales/customers": [required]}},
    )

    rules = rules_reaching(graph)

    assert rules == [RuleInForce(rule="rule:live", status=RuleStatus.holds, decided_by=(holds,), own=True)]


def test_rule_that_one_source_requires_is_required() -> None:
    """
    Arrange: a dataset with two sources and no scope of its own: the rule holds on one source and is required on
    the other.
    Act: work out the rules that reach the dataset.
    Assert: the rule is required, both scopes decide, and the rule is not the dataset's own.
    """
    holds = upheld_scope(dataset("crm", "public", "customer"), "holds")
    required = upheld_scope(dataset("erp", "main", "clients"), "required")
    graph = RuleGraph(
        key="dataset:dw/sales/customers",
        containers={},
        sources={"dataset:dw/sales/customers": ["dataset:crm/public/customer", "dataset:erp/main/clients"]},
        scopes={"rule:live": {"dataset:crm/public/customer": [holds], "dataset:erp/main/clients": [required]}},
    )

    [rule_in_force] = rules_reaching(graph)

    assert (rule_in_force.rule, rule_in_force.status, rule_in_force.own) == ("rule:live", RuleStatus.required, False)
    assert sorted(found.claim.id for found in rule_in_force.decided_by) == sorted([holds.claim.id, required.claim.id])


def test_thing_without_scopes_has_no_rules() -> None:
    """
    Arrange: a dataset with a source, and no scope of any rule.
    Act: work out the rules that reach the dataset.
    Assert: no rule.
    """
    graph = RuleGraph(
        key="dataset:dw/sales/customers",
        containers={},
        sources={"dataset:dw/sales/customers": ["dataset:crm/public/customer"]},
        scopes={},
    )

    assert rules_reaching(graph) == []


def test_text_names_datasets_with_their_fields_and_rules(company: Connection) -> None:
    """
    Arrange: an atlas with tables, fields, systems and a job.
    Act: look up the things that a query text names.
    Assert: the table, system and concept it names are listed, the table with its named fields and its rule, and
    a field whose table the text does not name is absent.
    """
    text = "-- runs in crm\nselect customer_id, Deleted_At, region from public.customer where code = 1"

    named = things_named_in(company, text, 20)

    assert named.things == ("concept:customer", "system:crm")
    assert named.datasets == (
        NamedDataset(
            key="dataset:crm/public/customer",
            fields=("field:crm/public/customer/customer_id", "field:crm/public/customer/deleted_at"),
            rules=(
                RuleInScope(
                    rule="rule:exclude-deleted-records",
                    status=RuleStatus.required,
                    expression="deleted_at is null",
                    own=True,
                ),
            ),
        ),
    )
    assert named.left_out == 0


def test_text_names_only_whole_words(databases: Atlases, tmp_path: Path) -> None:
    """
    Arrange: a table named orders and a system named erp.
    Act: look up a text that holds both names only inside longer words.
    Assert: nothing is named.
    """
    database = indexed(
        databases,
        tmp_path,
        [claim({"kind": "system", "ref": system("erp")}), claim({"kind": "dataset", "ref": dataset("erp", "orders")})],
    )

    with database.reader.connect() as connection:
        named = things_named_in(connection, "select * from preorders join erp_main", 20)

    assert (named.things, named.datasets) == ((), ())


def test_names_in_text_are_bounded(company: Connection) -> None:
    """
    Arrange: an atlas with three systems, a concept and a table named customer.
    Act: look up a text that names the systems, the concept and the table, with a limit of two keys.
    Assert: two keys are listed, and the other three are counted as left out.
    """
    named = things_named_in(company, "crm erp dw customer", 2)

    assert (named.things, named.datasets, named.left_out) == (("concept:customer", "system:crm"), (), 3)


def test_review_lists_the_processes_and_rules_that_claims_of_the_unit_declared(
    databases: Atlases, tmp_path: Path
) -> None:
    """
    Arrange: claims on lines of one file that declare a job, a rule and a table, and a rejected declaration.
    Act: read the processes and rules that the claims declare.
    Assert: the job and the rule are listed, and the table and the rejected process are not.
    """
    job = process({"kind": "codebase", "codebase": "billing"}, "jobs.py", "load")
    other = process({"kind": "codebase", "codebase": "billing"}, "jobs.py", "unload")
    declarations = [
        claim({"kind": "codebase", "ref": {"kind": "codebase", "codebase": "billing"}}),
        claim({"kind": "system", "ref": system("crm")}),
        extracted({"kind": "process", "ref": job}, passage("codebase:billing/jobs.py", 3, 3, "def load")),
        extracted(
            {"kind": "rule", "ref": rule("active-only"), "description": "Only active rows."},
            passage("codebase:billing/jobs.py", 4, 4, "active"),
        ),
        extracted({"kind": "dataset", "ref": customer()}, passage("codebase:billing/jobs.py", 5, 5, "customer")),
        extracted({"kind": "process", "ref": other}, passage("codebase:billing/jobs.py", 6, 6, "def unload")),
    ]
    rejection = Rejected(
        outcome="rejected",
        claim=declarations[-1].id,
        producer=Agent(kind="agent", name="verifier", model="top"),
        recorded=recorded(),
        reason=Reason.not_stated,
    )
    database = indexed(databases, tmp_path, declarations, [rejection])

    with database.reader.connect() as connection:
        keys = processes_and_rules_declared_by(connection, [declared.id for declared in declarations])

    assert keys == ["process:codebase:billing/jobs.py/load", "rule:active-only"]


def reading(document: str, revision: str, hour: int) -> Reading:
    return Reading(
        readers=read_by_extractor(),
        document=document,
        revision=revision,
        producer=Script(kind="script", name="add-sources"),
        recorded=datetime(2026, 12, 1, hour, tzinfo=UTC),
    )


def test_documents_below_a_home_carry_their_latest_revision(databases: Atlases, tmp_path: Path) -> None:
    """
    Arrange: readings of two files of a codebase, one of them read twice, and of a file of a codebase whose name
    starts with the same letters.
    Act: read the documents below the codebase, and the latest revision of the file read twice.
    Assert: both files of the codebase with their latest revisions, and not the file of the other codebase.
    """
    database = indexed(
        databases,
        tmp_path,
        [],
        [],
        [
            reading("codebase:billing/b.py", "r2", 10),
            reading("codebase:billing/b.py", "r1", 9),
            reading("codebase:billing/a.py", "r1", 9),
            reading("codebase:billing-old/c.py", "r1", 9),
        ],
    )

    with database.reader.connect() as connection:
        below = documents_below(connection, "codebase:billing")
        latest = latest_revision(connection, "codebase:billing/b.py")
        never_seen = latest_revision(connection, "codebase:billing/none.py")

    assert below == [
        SeenDocument(
            document="codebase:billing/a.py",
            revision="r1",
            about="codebase:billing/a.py",
            kind="code",
            reader=Reader.agent,
            readers=read_by_extractor(),
        ),
        SeenDocument(
            document="codebase:billing/b.py",
            revision="r2",
            about="codebase:billing/b.py",
            kind="code",
            reader=Reader.agent,
            readers=read_by_extractor(),
        ),
    ]
    assert latest == "r2"
    assert never_seen is None


def glossary_passage_claims() -> list[Claim]:
    """One claim of each glossary statement kind, each read in one glossary document."""
    payloads: list[Payload] = [
        {"kind": "glossary", "ref": glossary("sales"), "name": "Sales"},
        {"kind": "category", "ref": category("sales", "party"), "name": "Party"},
        {"kind": "concept", "ref": concept("customer"), "definition": "A party that buys."},
        {"kind": "concept_glossary", "concept": concept("customer"), "glossary": glossary("sales")},
        {"kind": "concept_category", "concept": concept("customer"), "category": category("sales", "party")},
        {"kind": "abbreviation", "concept": concept("customer"), "text": "CUST"},
        {"kind": "usage", "concept": concept("customer"), "text": "Count once."},
    ]
    return [
        Claim.record(
            parse(payload),
            Passage(kind="passage", document="docs/glossary.md", revision="r1", first_line=1, last_line=1, quote="q"),
            Agent(kind="agent", name="reader", model="small"),
            recorded(),
        )
        for payload in payloads
    ]


def glossary_tables() -> list[
    type[orm.Glossary | orm.Category | orm.ConceptGlossary | orm.ConceptCategory | orm.Abbreviation | orm.Usage]
]:
    return [orm.Glossary, orm.Category, orm.ConceptGlossary, orm.ConceptCategory, orm.Abbreviation, orm.Usage]


def glossary_rows(database: Engines, claims: Iterable[Claim]) -> dict[str, int]:
    """The number of rows of each glossary statement table that the claims state."""
    ids = [item.id for item in claims]
    with database.reader.connect() as connection:
        return {
            table.__tablename__: connection.scalar(select(func.count()).select_from(table).where(table.claim.in_(ids)))
            or 0
            for table in glossary_tables()
        }


def ann() -> Person:
    return Person(kind="person", name="ann")


def test_glossary_rows_leave_with_a_rejected_claim_and_return_when_a_person_upholds_it(
    databases: Atlases, tmp_path: Path
) -> None:
    """
    Arrange: one claim of each glossary statement kind.
    Act: a person rejects each claim, then upholds each.
    Assert: each glossary statement table has one row, none after the rejections, and one again after the upholds.
    """
    claims = glossary_passage_claims()
    database = indexed(databases, tmp_path, claims)
    before = glossary_rows(database, claims)

    with database.writer.begin() as connection:
        add_records(
            connection,
            build_test_project().id,
            verdicts=[
                Rejected(
                    outcome="rejected", claim=item.id, producer=ann(), recorded=recorded(), reason=Reason.not_stated
                )
                for item in claims
            ],
        )
    rejected = glossary_rows(database, claims)
    with database.writer.begin() as connection:
        add_records(
            connection,
            build_test_project().id,
            verdicts=[
                Upheld(
                    outcome="upheld",
                    claim=item.id,
                    producer=ann(),
                    recorded=recorded() + timedelta(hours=1),
                    method=Method.stated,
                )
                for item in claims
            ],
        )
    upheld = glossary_rows(database, claims)

    assert before == {table.__tablename__: 1 for table in glossary_tables()}
    assert rejected == {table.__tablename__: 0 for table in glossary_tables()}
    assert upheld == before


def test_glossary_rows_leave_with_a_stale_claim_and_return_when_the_claim_returns_to_force(
    databases: Atlases, tmp_path: Path
) -> None:
    """
    Arrange: one claim of each glossary statement kind, read in revision r1 of a document.
    Act: read revision r2, which keeps no claim, then read revision r1 again.
    Assert: each glossary statement table loses its row with r2 and has it again with r1.
    """
    claims = glossary_passage_claims()
    reader = Script(kind="script", name="add-sources")
    database = indexed(databases, tmp_path, claims)
    before = glossary_rows(database, claims)

    with database.writer.begin() as connection:
        changed = [
            Reading(
                readers=read_by_extractor(),
                document="docs/glossary.md",
                revision="r2",
                producer=reader,
                recorded=recorded(),
            )
        ]
        add_cited_revisions(connection, [], changed)
        add_records(connection, build_test_project().id, readings=changed)
    stale = glossary_rows(database, claims)
    with database.writer.begin() as connection:
        add_records(
            connection,
            build_test_project().id,
            readings=[
                Reading(
                    readers=read_by_extractor(),
                    document="docs/glossary.md",
                    revision="r1",
                    producer=reader,
                    recorded=recorded() + timedelta(hours=1),
                )
            ],
        )
    restored = glossary_rows(database, claims)

    assert before == {table.__tablename__: 1 for table in glossary_tables()}
    assert stale == {table.__tablename__: 0 for table in glossary_tables()}
    assert restored == before


def test_two_declarations_of_one_glossary_with_the_first_rejected_leave_one_thing_and_one_glossary_row(
    databases: Atlases, tmp_path: Path
) -> None:
    """
    Arrange: two declarations of one glossary key with different names.
    Act: a person rejects the first.
    Assert: one thing row and one glossary row remain, both of the second declaration.
    """
    first = claim({"kind": "glossary", "ref": glossary("sales"), "name": "Sales"})
    second = claim({"kind": "glossary", "ref": glossary("sales"), "name": "Sales team"})
    database = indexed(databases, tmp_path, [first, second])

    with database.writer.begin() as connection:
        add_records(
            connection,
            build_test_project().id,
            verdicts=[
                Rejected(
                    outcome="rejected", claim=first.id, producer=ann(), recorded=recorded(), reason=Reason.not_stated
                )
            ],
        )
    with database.reader.connect() as connection:
        things = connection.execute(
            select(orm.Thing.key, orm.Thing.claim).where(orm.Thing.key == "glossary:sales")
        ).all()
        glossaries = connection.execute(
            select(orm.Glossary.glossary, orm.Glossary.claim).where(orm.Glossary.glossary == "glossary:sales")
        ).all()

    assert [tuple(row) for row in things] == [("glossary:sales", second.id)]
    assert [tuple(row) for row in glossaries] == [("glossary:sales", second.id)]
