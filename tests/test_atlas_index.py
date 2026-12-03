import sqlite3
from datetime import UTC, datetime

import pytest

from agent_skills_mcp.atlas.claims import Agent, Claim, Passage, Rejected, Report, Script, Upheld
from agent_skills_mcp.atlas.index import (
    Found,
    State,
    Window,
    build_index,
    cited_by_unverified,
    claim_counts,
    claims_about,
    claims_citing,
    contents_of,
    dataset_keys,
    declared_keys,
    describe_dataset,
    downstream_of,
    find_things,
    index_tables,
    query_read_only,
    rules_in_force,
    upstream_of,
)
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.render import claim_line, dataset_lines, query_lines, schema_lines
from agent_skills_mcp.atlas.statements import Derivation, RuleStatus
from tests.atlas_payloads import Payload, concept, dataset, field, parse, process, rule, system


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
def company() -> sqlite3.Connection:
    verifier = Agent(kind="agent", name="verifier", model="top")
    verdicts = [
        Rejected(
            outcome="rejected",
            claim=claim(rejected_input()).id,
            producer=verifier,
            recorded=recorded(),
            reason="The job does not read the second upstream system.",
        ),
        Upheld(
            outcome="upheld",
            claim=claim(loaded_table_is_written()).id,
            producer=verifier,
            recorded=recorded(),
            method="Read the job.",
        ),
    ]
    connection = sqlite3.connect(":memory:")
    build_index(connection, [claim(payload) for payload in company_statements()], verdicts)
    return connection


def derivations(found: list[Found]) -> list[Derivation]:
    statements: list[Derivation] = []
    for item in found:
        match item.claim.statement:
            case Derivation() as derivation:
                statements.append(derivation)
            case other:
                raise TypeError(f"expected a derivation, got {other.kind}")
    return statements


def test_assets_that_a_codebase_needs_include_what_its_reads_come_from(company: sqlite3.Connection) -> None:
    """
    Arrange: a codebase with one process that reads one column of a report table.
    Act: select what the processes of the codebase read, then follow those assets upstream.
    Assert: the column that is read comes from a warehouse column, an upstream column and the upstream field that filters them.
    """
    read = [
        asset
        for (asset,) in company.execute(
            """
            select access.asset
            from access join thing on thing.key = access.process
            where thing.container = 'codebase:billing' and access.mode = 'read'
            """
        )
    ]

    sources = {key_of(derivation.source) for derivation in derivations(upstream_of(company, read))}

    assert read == ["field:dw/reports/top_customers/customer_key"]
    assert sources == {
        "field:dw/sales/customers/customer_key",
        "field:crm/public/customer/customer_id",
        "field:crm/public/customer/deleted_at",
    }


def test_origin_of_a_computed_column_shows_how_it_is_computed(company: sqlite3.Connection) -> None:
    """
    Arrange: a column computed from part of an upstream column, and a rejected claim that names a second input.
    Act: follow the column upstream and keep the inputs that supply its value.
    Assert: one input is found with its transformation and expression, and the rejected input is absent.
    """
    upstream = derivations(upstream_of(company, ["field:dw/sales/customers/region"]))

    (direct,) = [derivation for derivation in upstream if derivation.transformation.is_direct]
    assert key_of(direct.source) == "field:crm/public/customer/postal_code"
    assert direct.transformation.value == "transformation"
    assert direct.expression == "substr(postal_code, 1, 2)"


def test_process_that_populates_a_table_is_a_plain_selection(company: sqlite3.Connection) -> None:
    """
    Arrange: a job that writes a table, with a verdict that upholds the claim.
    Act: select the writers of the table with the state of each claim.
    Assert: the job is the one writer and its claim is upheld.
    """
    writers = company.execute(
        """
        select access.process, claim.state
        from access join claim on claim.id = access.claim
        where access.asset = 'dataset:dw/sales/customers' and access.mode = 'write'
        """
    ).fetchall()

    assert writers == [("process:system:dw/jobs/load_customers", State.upheld)]


def test_column_whose_inputs_are_not_known_has_a_gap(company: sqlite3.Connection) -> None:
    """
    Arrange: a column that a job builds at run time, so no derivation is recorded.
    Act: follow the column upstream, then select its gaps.
    Assert: no field supplies its value, and the gap says which statement is missing and why.
    """
    upstream = derivations(upstream_of(company, ["field:dw/sales/customers/total"]))
    gaps = company.execute("select missing, cause from gap where subject = 'field:dw/sales/customers/total'").fetchall()

    assert [derivation for derivation in upstream if derivation.transformation.is_direct] == []
    assert gaps == [("derivation", "decided_at_run_time")]


def test_upstream_systems_of_a_dataset_are_named_by_its_sources(company: sqlite3.Connection) -> None:
    """
    Arrange: a report table whose column comes from a loaded table, which a job loads from one upstream system.
    Act: follow the fields of the report table upstream and keep the system of each source.
    Assert: the warehouse and the one upstream system in use are found, and the second upstream system is not.
    """
    fields = [
        key for (key,) in company.execute("select key from thing where container = 'dataset:dw/reports/top_customers'")
    ]

    systems = {derivation.source.system for derivation in derivations(upstream_of(company, fields))}

    assert systems == {"dw", "crm"}


def test_things_derived_from_an_upstream_column_are_found_downstream(company: sqlite3.Connection) -> None:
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


def test_columns_that_store_one_concept_are_grouped_with_their_limits(company: sqlite3.Connection) -> None:
    """
    Arrange: two columns with different names in two systems that store one concept, one of them for a subset.
    Act: select the columns by concept.
    Assert: both columns are found for the concept, and the subset condition is on the column it limits.
    """
    rows = company.execute(
        "select asset, match, restriction from meaning where concept = 'concept:customer' order by asset"
    ).fetchall()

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
    company: sqlite3.Connection, key: str, expected: list[RuleStatus]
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
def test_thing_is_found_by_any_of_its_names(company: sqlite3.Connection, text: str, expected: list[str]) -> None:
    """
    Arrange: a system with a full name beside its key, and a table known only by its own name.
    Act: find things by part of a name.
    Assert: the thing with that name is found.
    """
    assert find_things(company, text) == expected


def test_rejected_claim_keeps_its_record_and_leaves_the_statement_tables(company: sqlite3.Connection) -> None:
    """
    Arrange: a derivation that a verdict rejected.
    Act: select its claim, and select the derivation by its source.
    Assert: the claim is stored as rejected, and no derivation names the source.
    """
    states = company.execute("select state from claim where id = ?", (claim(rejected_input()).id,)).fetchall()
    stored = company.execute(
        "select count(*) from derivation where source = 'field:erp/main/clients/client_no'"
    ).fetchall()

    assert states == [(State.rejected,)]
    assert stored == [(0,)]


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
def customers() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    build_index(connection, customer_claims(), [])
    return connection


def test_declared_keys_are_the_things_with_a_live_declaration(customers: sqlite3.Connection) -> None:
    """
    Arrange: a system, a table and two fields declared by a catalog and a script.
    Act: read the declared keys.
    Assert: each declared thing is there.
    """
    assert declared_keys(customers) == {
        "system:crm",
        "dataset:crm/public/customer",
        "field:crm/public/customer/email",
        "field:crm/public/customer/id",
    }


def test_thing_stays_declared_while_another_declaration_lives() -> None:
    """
    Arrange: a system declared by two reports, and a verdict that rejects the report stored first.
    Act: read the declared keys.
    Assert: the system is still declared.
    """
    first = claim({"kind": "system", "ref": system("crm")})
    second = Claim.record(
        parse({"kind": "system", "ref": system("crm")}),
        Report(kind="report", origin="owner", content="crm is ours"),
        Script(kind="script", name="test"),
        recorded(),
    )
    verdict = Rejected(
        outcome="rejected",
        claim=first.id,
        producer=Agent(kind="agent", name="verifier", model="top"),
        recorded=recorded(),
        reason="The test did not say it.",
    )
    connection = sqlite3.connect(":memory:")

    build_index(connection, [first, second], [verdict])

    assert declared_keys(connection) == {"system:crm"}


def test_claims_about_a_thing_render_one_line_each(customers: sqlite3.Connection) -> None:
    """
    Arrange: a field with a declaration, a name and two descriptions.
    Act: read the claims about the field and render them.
    Assert: each claim is one line with its state and citation.
    """
    lines = [
        claim_line(found.claim, found.state) for found in claims_about(customers, "field:crm/public/customer/email")
    ]

    assert len(lines) == 4
    assert all(line.count("\n") == 0 and " unverified: " in line for line in lines)
    assert any(line.endswith("| app/models.py@r1#L3-L4") and "'E-Mail'" in line for line in lines)


def test_claims_citing_a_window_hold_only_its_lines(customers: sqlite3.Connection) -> None:
    """
    Arrange: claims that cite lines 3-4 and line 10 of one document.
    Act: read the claims that cite lines 1-5.
    Assert: only the claim on lines 3-4 is found, with its producer kind.
    """
    found = claims_citing(customers, Window(document="app/models.py", revision="r1", first_line=1, last_line=5))

    assert [(item.claim.statement.kind, item.claim.producer.kind, item.state) for item in found] == [
        ("name", "agent", State.unverified)
    ]


def test_review_skips_claims_that_a_script_produced(customers: sqlite3.Connection) -> None:
    """
    Arrange: unverified passage claims of an agent and of a catalog script.
    Act: read the lines that unverified claims cite.
    Assert: only the agent's citations are listed.
    """
    assert {window.document for window in cited_by_unverified(customers)} == {
        "app/models.py",
        "dataset:crm/public/customer",
    }


def test_dataset_renders_one_line_per_field_without_its_own_rendering(customers: sqlite3.Connection) -> None:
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


def test_unknown_dataset_is_refused(customers: sqlite3.Connection) -> None:
    """
    Arrange: an index without the named dataset.
    Act: describe it.
    Assert: the lookup fails.
    """
    with pytest.raises(LookupError):
        describe_dataset(customers, "dataset:crm/public/orders")


def test_dataset_keys_of_a_system(customers: sqlite3.Connection) -> None:
    """
    Arrange: a system with one table.
    Act: read the dataset keys of the system.
    Assert: the table is the one key.
    """
    assert dataset_keys(customers, "system:crm") == ["dataset:crm/public/customer"]


def test_claim_counts_hold_every_state(company: sqlite3.Connection) -> None:
    """
    Arrange: claims with one upheld and one rejected.
    Act: count the claims by state.
    Assert: every state is counted, and the counts add up to all claims.
    """
    counts = claim_counts(company)

    assert list(counts) == list(State)
    assert (counts[State.upheld], counts[State.rejected], counts[State.stale]) == (1, 1, 0)
    assert sum(counts.values()) == len(company_statements())


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("delete from claim", id="delete"),
        pytest.param("create table extra (x)", id="create"),
        pytest.param("attach ':memory:' as extra", id="attach"),
        pytest.param("pragma user_version = 1", id="pragma"),
    ],
)
def test_read_only_query_refuses_a_write(company: sqlite3.Connection, sql: str) -> None:
    """
    Arrange: an index with claims.
    Act: run a statement that writes.
    Assert: the database refuses it, and the claims are unchanged.
    """
    with pytest.raises(sqlite3.DatabaseError):
        query_read_only(company, sql, 10)

    assert company.execute("select count(*) from claim").fetchone() == (len(company_statements()),)


def test_read_only_query_returns_at_most_the_row_limit(company: sqlite3.Connection) -> None:
    """
    Arrange: an index with more claims than the row limit.
    Act: select the claim states with a limit of two rows.
    Assert: two rows are rendered after the header, and a last line says that rows were left out.
    """
    result = query_read_only(company, "select kind, state from claim order by id", 2)

    assert result.truncated
    assert len(query_lines(result)) == 4
    assert query_lines(result)[0] == "kind | state"


def test_schema_lists_each_table_with_its_columns(company: sqlite3.Connection) -> None:
    """
    Arrange: an index.
    Act: read and render its tables.
    Assert: one line per table, with the columns of the derivation table.
    """
    lines = schema_lines(index_tables(company))

    assert "derivation: claim, target, source, transformation, direct, process, expression" in lines
    assert len(lines) == len(set(lines))


def test_contents_of_a_dataset_are_its_fields_with_types(customers: sqlite3.Connection) -> None:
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
