"""System kinds, owners, keys, indexes and classifications: their boundaries, index tables, export and tools."""

import io
import json
import zipfile
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import func, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.apache.archive import archive_bytes
from agent_skills_mcp.atlas.apache.custom import CustomEntity, CustomRelation, RdbmsEntity, RdbmsRelation
from agent_skills_mcp.atlas.apache.gaps import gap_report
from agent_skills_mcp.atlas.apache.instances import EntityWithExtInfo
from agent_skills_mcp.atlas.apache.mapping import AtlasExport, NotExportedReason
from agent_skills_mcp.atlas.apache.typedefs import AtlasRelease, TypeRegistry
from agent_skills_mcp.atlas.apache.validate import CustomAttributeLimits, FailureKind, validate
from agent_skills_mcp.atlas.boundary import Accepted, Refused
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Method,
    Passage,
    Reading,
    Reason,
    Rejected,
    Script,
    State,
    Upheld,
)
from agent_skills_mcp.atlas.declaration import ControlledStatement
from agent_skills_mcp.atlas.index import add_records
from tests.atlas_db import Atlases, Engines, add_cited_revisions, build_test_project, fill
from tests.atlas_payloads import Payload, concept, dataset, field, parse, system
from tests.atlas_units import read_by_extractor
from tests.conftest import ToolCaller
from tests.test_atlas_catalog import first_of_december as catalog_day
from tests.test_atlas_catalog import imported, problems_of, rows_file, run
from tests.test_atlas_declaration import declare
from tests.test_atlas_export import (
    ends,
    entity,
    exported,
    from_script,
    from_user,
    held,
    reasons,
    relationships,
    shop,
)
from tests.test_atlas_index import ann, indexed, recorded
from tests.test_atlas_lookup_tools import list_facts_under
from tests.test_atlas_submission import glossary_grounding, on_line_one, submit


def classification(name: str) -> Payload:
    return {"kind": "classification", "classification": name}


def namespace(name: str, *path: str) -> Payload:
    return {"kind": "namespace", "system": name, "path": list(path)}


def kind_of(name: str, system_kind: str, product: str | None = None) -> Payload:
    stated: Payload = {"kind": "system_kind", "subject": system(name), "system_kind": system_kind}
    return stated if product is None else {**stated, "product": product}


def pii() -> Payload:
    return {"kind": "classification", "ref": classification("pii"), "name": "PII", "description": "Personal data."}


def warehouse_fields() -> list[Payload]:
    """Fields that the submission tests declare: two of a warehouse table and two of a source table."""
    return [
        field("dw", "sales", "customers", "customer_key"),
        field("dw", "sales", "customers", "region"),
        field("crm", "public", "customer", "customer_id"),
        field("crm", "public", "customer", "postal_code"),
    ]


# Boundaries


def test_an_agent_states_a_system_kind_an_owner_keys_an_index_and_a_classification_assignment() -> None:
    """
    Arrange: an atlas that declares two tables with their fields and a concept.
    Act: submit a system kind, an owner, a primary key, a foreign key, an index and a classification assignment.
    Assert: each finding becomes a claim, and the assignment does not propagate unless stated.
    """
    key, region, customer_id, postal_code = warehouse_fields()
    findings = [
        on_line_one(kind_of("dw", "relational_database")),
        on_line_one({"kind": "owner", "subject": dataset("dw", "sales", "customers"), "text": "sales team"}),
        on_line_one({"kind": "primary_key", "fields": [key]}),
        on_line_one({"kind": "foreign_key", "fields": [key, region], "references": [customer_id, postal_code]}),
        on_line_one({"kind": "index", "fields": [region, key], "name": "ix_region", "unique": False}),
        on_line_one({"kind": "classification_assignment", "classification": classification("pii"), "target": region}),
    ]
    grounding = glossary_grounding()

    result = submit(findings, replace(grounding, declared={*grounding.declared, "classification:pii"}))

    assert result.problems == ()
    assert len(result.claims) == len(findings)
    assert result.claims[-1].statement == parse(
        {
            "kind": "classification_assignment",
            "classification": classification("pii"),
            "target": region,
            "propagate": False,
        }
    )


def test_an_agent_cannot_declare_a_classification() -> None:
    """
    Arrange: a classification declaration as a finding.
    Act: parse it.
    Assert: parsing fails, so only a person declares a classification.
    """
    with pytest.raises(ValidationError, match="does not match any of the expected tags"):
        submit([on_line_one(pii())])


def test_a_person_declares_a_classification_and_puts_it_on_a_field() -> None:
    """
    Arrange: a declared field.
    Act: a person declares a classification and assigns it to the field with propagation.
    Assert: both become claims.
    """
    result = declare(
        [
            pii(),
            {
                "kind": "classification_assignment",
                "classification": classification("pii"),
                "target": field("crm", "public", "customer", "email"),
                "propagate": True,
            },
        ],
        {"system:crm", "dataset:crm/public/customer", "field:crm/public/customer/email"},
    )

    match result:
        case Accepted(claims=claims):
            assert [claim.statement.kind for claim in claims] == ["classification", "classification_assignment"]
        case Refused(problems=problems):
            pytest.fail(f"expected accepted claims, got {problems}")


def test_an_assignment_of_an_undeclared_classification_is_refused() -> None:
    """
    Arrange: a declared field and no classification.
    Act: a person assigns the classification pii to the field.
    Assert: it is refused and the problem names the classification.
    """
    result = declare(
        [
            {
                "kind": "classification_assignment",
                "classification": classification("pii"),
                "target": field("crm", "public", "customer", "email"),
            }
        ],
        {"system:crm", "dataset:crm/public/customer", "field:crm/public/customer/email"},
    )

    match result:
        case Refused(problems=problems):
            assert any("classification:pii is not declared" in problem for problem in problems), problems
        case Accepted():
            pytest.fail("expected a refusal")


@pytest.mark.parametrize(
    ("statement", "problem"),
    [
        pytest.param(
            {"kind": "primary_key", "fields": [field("dw", "a", "id"), field("dw", "b", "id")]},
            "the fields of one list must belong to one dataset",
            id="a primary key on two datasets",
        ),
        pytest.param(
            {"kind": "index", "fields": [field("dw", "a", "id"), field("dw", "b", "id")], "name": "ix", "unique": True},
            "the fields of one list must belong to one dataset",
            id="an index on two datasets",
        ),
        pytest.param(
            {
                "kind": "foreign_key",
                "fields": [field("dw", "a", "id"), field("dw", "a", "no")],
                "references": [field("dw", "b", "id"), field("dw", "c", "id")],
            },
            "the fields of one list must belong to one dataset",
            id="a foreign key that refers to two datasets",
        ),
        pytest.param(
            {
                "kind": "foreign_key",
                "fields": [field("dw", "a", "id")],
                "references": [field("dw", "b", "id"), field("dw", "b", "no")],
            },
            "fields and references must hold the same number of fields",
            id="a foreign key whose lists differ in length",
        ),
        pytest.param(
            {"kind": "primary_key", "fields": [field("dw", "a", "id"), field("dw", "a", "id")]},
            "a field must not repeat in one list",
            id="a primary key that repeats a field",
        ),
        pytest.param(
            {"kind": "primary_key", "fields": []},
            "Tuple should have at least 1 item",
            id="a primary key without fields",
        ),
        pytest.param(
            {"kind": "system_kind", "subject": system("dw"), "system_kind": "Data Warehouse"},
            "must be a known name, or another name of lowercase words",
            id="a system kind that is neither a known name nor another name in its form",
        ),
        pytest.param(
            {"kind": "name", "subject": classification("pii"), "name": "Personal"},
            "classification",
            id="a name of a classification",
        ),
    ],
)
def test_a_statement_that_breaks_a_key_rule_does_not_parse(statement: Payload, problem: str) -> None:
    """
    Arrange: a key, an index or a foreign key whose lists break a rule, a system kind that is neither a known name
    nor another name in its form, or a name of a classification.
    Act: parse it.
    Assert: parsing fails with the rule, so every boundary refuses it.
    """
    with pytest.raises(ValidationError, match=problem.replace("(", r"\(").replace(")", r"\)")):
        parse(statement)


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param({"kind": "primary_key", "fields": [field("dw", "sales", "customers", "unknown")]}, id="a key"),
        pytest.param(
            {
                "kind": "foreign_key",
                "fields": [field("dw", "sales", "customers", "region")],
                "references": [field("crm", "public", "customer", "unknown")],
            },
            id="a foreign key",
        ),
        pytest.param(
            {"kind": "index", "fields": [field("dw", "sales", "customers", "unknown")], "name": "ix", "unique": False},
            id="an index",
        ),
    ],
)
def test_a_key_on_an_undeclared_field_is_refused(statement: Payload) -> None:
    """
    Arrange: a key, a foreign key or an index that names a field that the atlas does not declare.
    Act: submit it as a finding.
    Assert: it is refused, and the problem names the field.
    """
    result = submit([on_line_one(statement)])

    assert any("/unknown" in problem and "not declared" in problem for problem in result.problems), result.problems


def test_controlled_statements_hold_the_classification_declaration() -> None:
    """
    Arrange: a classification declaration.
    Act: parse it as a controlled statement.
    Assert: it parses, so a person can declare a classification with atlas_declare.
    """
    parsed = TypeAdapter(ControlledStatement).validate_python(pii())

    assert parsed.kind == "classification"


# Catalog import


def keyed_rows() -> list[Payload]:
    """A relational catalog with an owner, a primary key, a named foreign key and a unique index."""
    return [
        {
            "kind": "system",
            "system": "shop",
            "system_kind": "relational_database",
            "product": "PostgreSQL",
            "owner": "platform team",
        },
        {"kind": "dataset", "system": "shop", "path": ["crm", "store"], "owner": "store team"},
        {"kind": "field", "system": "shop", "path": ["crm", "store"], "field": "region"},
        {"kind": "field", "system": "shop", "path": ["crm", "store"], "field": "store_no"},
        {"kind": "dataset", "system": "shop", "path": ["sales", "orders"]},
        {"kind": "field", "system": "shop", "path": ["sales", "orders"], "field": "region"},
        {"kind": "field", "system": "shop", "path": ["sales", "orders"], "field": "store_no"},
        {"kind": "primary_key", "system": "shop", "path": ["crm", "store"], "fields": ["store_no", "region"]},
        {
            "kind": "foreign_key",
            "system": "shop",
            "path": ["sales", "orders"],
            "fields": ["store_no", "region"],
            "target_path": ["crm", "store"],
            "target_fields": ["store_no", "region"],
            "name": "fk_orders_store",
        },
        {
            "kind": "index",
            "system": "shop",
            "path": ["sales", "orders"],
            "name": "ix_orders_region",
            "fields": ["region", "store_no"],
            "unique": True,
        },
    ]


def test_a_catalog_states_the_system_kind_owners_keys_and_indexes() -> None:
    """
    Arrange: a catalog with a system row with a product, an owned table, a primary key, a named foreign key and an
    index.
    Act: import it.
    Assert: each row gives its statement, with the fields in the order of the row, and the kind carries the product.
    """
    orders, store = ("shop", "sales", "orders"), ("shop", "crm", "store")

    statements = [claim.statement for claim in imported(run(rows_file(*keyed_rows()), catalog_day())).claims]

    expected = [
        parse(kind_of("shop", "relational_database", "PostgreSQL")),
        parse({"kind": "owner", "subject": system("shop"), "text": "platform team"}),
        parse({"kind": "owner", "subject": dataset(*store), "text": "store team"}),
        parse({"kind": "primary_key", "fields": [field(*store, "store_no"), field(*store, "region")]}),
        parse(
            {
                "kind": "foreign_key",
                "fields": [field(*orders, "store_no"), field(*orders, "region")],
                "references": [field(*store, "store_no"), field(*store, "region")],
                "name": "fk_orders_store",
            }
        ),
        parse(
            {
                "kind": "index",
                "fields": [field(*orders, "region"), field(*orders, "store_no")],
                "name": "ix_orders_region",
                "unique": True,
            }
        ),
    ]
    assert [statement for statement in statements if statement in expected] == expected


@pytest.mark.parametrize(
    ("bad", "problem"),
    [
        pytest.param(
            {"kind": "primary_key", "system": "shop", "path": ["crm", "store"], "fields": ["region"]},
            "line 4: the primary key of dataset:shop/crm/store is also on line 3",
            id="a second primary key of one table",
        ),
        pytest.param(
            {
                "kind": "index",
                "system": "shop",
                "path": ["crm", "store"],
                "name": "ix",
                "fields": ["region", "region"],
                "unique": False,
            },
            "line 4: index: Value error, a field must not repeat in one list",
            id="an index that repeats a column",
        ),
        pytest.param(
            {
                "kind": "index",
                "system": "shop",
                "path": ["crm", "store"],
                "name": "ix",
                "fields": ["city"],
                "unique": False,
            },
            "line 4: field:shop/crm/store/city is not declared",
            id="an index on a column that no row declares",
        ),
        pytest.param(
            {"kind": "system", "system": "shop"},
            "line 4: system: Value error, a system row needs system_kind or owner",
            id="a system row without a kind or an owner",
        ),
        pytest.param(
            {"kind": "system", "system": "shop", "product": "PostgreSQL", "owner": "platform team"},
            "line 4: system: Value error, a system row with product needs system_kind",
            id="a system row with a product and no kind",
        ),
    ],
)
def test_a_bad_key_row_refuses_the_catalog(bad: Payload, problem: str) -> None:
    """
    Arrange: a table with a column and a primary key, and a bad row on line 4.
    Act: import it.
    Assert: the file is refused and the problem names line 4.
    """
    content = rows_file(
        {"kind": "dataset", "system": "shop", "path": ["crm", "store"]},
        {"kind": "field", "system": "shop", "path": ["crm", "store"], "field": "region"},
        {"kind": "primary_key", "system": "shop", "path": ["crm", "store"], "fields": ["region"]},
        bad,
    )

    problems = problems_of(run(content, catalog_day()))

    assert any(problem in found for found in problems), problems


# Index tables


def key_claims() -> list[Claim]:
    """One claim of each new statement kind, read in one document, with the things that they name."""
    customer, orders = ("crm", "public", "customer"), ("crm", "public", "orders")
    payloads: list[Payload] = [
        {"kind": "system", "ref": system("crm")},
        {"kind": "dataset", "ref": dataset(*customer)},
        {"kind": "field", "ref": field(*customer, "id")},
        {"kind": "dataset", "ref": dataset(*orders)},
        {"kind": "field", "ref": field(*orders, "customer_id")},
        pii(),
        kind_of("crm", "relational_database"),
        {"kind": "owner", "subject": dataset(*customer), "text": "sales team"},
        {"kind": "primary_key", "fields": [field(*customer, "id")]},
        {"kind": "foreign_key", "fields": [field(*orders, "customer_id")], "references": [field(*customer, "id")]},
        {"kind": "index", "fields": [field(*orders, "customer_id")], "name": "ix_customer", "unique": False},
        {
            "kind": "classification_assignment",
            "classification": classification("pii"),
            "target": field(*customer, "id"),
        },
    ]
    return [
        Claim.record(
            parse(payload),
            Passage(kind="passage", document="docs/model.md", revision="r1", first_line=1, last_line=1, quote="q"),
            Agent(kind="agent", name="reader", model="small"),
            recorded(),
        )
        for payload in payloads
    ]


def key_tables() -> list[type[orm.Readable]]:
    return [
        orm.SystemKind,
        orm.Owner,
        orm.PrimaryKey,
        orm.ForeignKeyPair,
        orm.DatasetIndex,
        orm.Classification,
        orm.ClassificationAssignment,
    ]


def key_rows(database: Engines) -> dict[str, int]:
    """The number of rows of each new statement table."""
    with database.reader.connect() as connection:
        return {
            table.__tablename__: connection.scalar(select(func.count()).select_from(table)) or 0
            for table in key_tables()
        }


def test_key_rows_leave_with_a_rejected_claim_and_return_when_a_person_upholds_it(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: one claim of each new statement kind.
    Act: a person rejects each claim of a new kind, then upholds each.
    Assert: each new table has its rows, none after the rejections, and the same rows after the upholds.
    """
    claims = key_claims()
    stated = [claim for claim in claims if claim.statement.kind not in {"system", "dataset", "field"}]
    database = indexed(atlas_databases, tmp_path, claims)
    before = key_rows(database)

    with database.writer.begin() as connection:
        add_records(
            connection,
            build_test_project().id,
            verdicts=[
                Rejected(
                    outcome="rejected", claim=item.id, producer=ann(), recorded=recorded(), reason=Reason.not_stated
                )
                for item in stated
            ],
        )
    rejected = key_rows(database)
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
                for item in stated
            ],
        )
    upheld = key_rows(database)

    assert before == {
        "system_kind": 1,
        "owner": 1,
        "primary_key": 1,
        "foreign_key": 1,
        "dataset_index": 1,
        "classification": 1,
        "classification_assignment": 1,
    }
    assert rejected == dict.fromkeys(before, 0)
    assert upheld == before


def test_key_rows_leave_with_a_stale_claim_and_return_when_the_claim_returns_to_force(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: one claim of each new statement kind, read in revision r1 of a document.
    Act: read revision r2, which keeps no claim, then read revision r1 again.
    Assert: each new table loses its rows with r2 and has them again with r1.
    """
    reader = Script(kind="script", name="add-sources")
    database = indexed(atlas_databases, tmp_path, key_claims())
    before = key_rows(database)

    with database.writer.begin() as connection:
        changed = [
            Reading(
                readers=read_by_extractor(),
                document="docs/model.md",
                revision="r2",
                producer=reader,
                recorded=recorded(),
            )
        ]
        add_cited_revisions(connection, [], changed)
        add_records(connection, build_test_project().id, readings=changed)
    stale = key_rows(database)
    with database.writer.begin() as connection:
        again = Reading(
            readers=read_by_extractor(),
            document="docs/model.md",
            revision="r1",
            producer=reader,
            recorded=recorded() + timedelta(hours=1),
        )
        add_records(connection, build_test_project().id, readings=[again])
    restored = key_rows(database)

    assert set(before.values()) == {1}
    assert stale == dict.fromkeys(before, 0)
    assert restored == before


def test_key_tables_keep_the_field_order_from_one(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a primary key on two fields in the order b, a.
    Act: index it.
    Assert: the primary key table holds b at position 1 and a at position 2.
    """
    table = ("crm", "public", "pair")
    payloads: list[Payload] = [
        {"kind": "system", "ref": system("crm")},
        {"kind": "dataset", "ref": dataset(*table)},
        {"kind": "field", "ref": field(*table, "a")},
        {"kind": "field", "ref": field(*table, "b")},
        {"kind": "primary_key", "fields": [field(*table, "b"), field(*table, "a")]},
    ]
    claims = [
        Claim.record(
            parse(payload),
            Passage(kind="passage", document="docs/model.md", revision="r1", first_line=1, last_line=1, quote="q"),
            Agent(kind="agent", name="reader", model="small"),
            recorded(),
        )
        for payload in payloads
    ]
    database = indexed(atlas_databases, tmp_path, claims)

    with database.reader.connect() as connection:
        rows = connection.execute(
            select(orm.PrimaryKey.dataset, orm.PrimaryKey.position, orm.PrimaryKey.field).order_by(
                orm.PrimaryKey.position
            )
        ).all()

    assert [tuple(row) for row in rows] == [
        ("dataset:crm/public/pair", 1, "field:crm/public/pair/b"),
        ("dataset:crm/public/pair", 2, "field:crm/public/pair/a"),
    ]


# Export


def relational_shop() -> list[Claim]:
    """
    The shop of the export tests as a relational database, with a schema below its database `public`, a table
    without a namespace, owners, keys, an index and a classification; and a file store `lake` with a keyed dataset
    whose foreign key refers to the relational system.
    """
    customer, copy = ("crm", "public", "customer"), ("crm", "public", "customer_copy")
    archived, loose, raw = ("crm", "public", "archive", "old_customer"), ("crm", "loose"), ("lake", "raw", "events")
    return [
        *shop(),
        from_script(kind_of("crm", "relational_database")),
        from_script({"kind": "owner", "subject": system("crm"), "text": "platform team"}),
        from_script({"kind": "owner", "subject": dataset(*customer), "text": "sales team"}),
        from_script({"kind": "field", "ref": field(*customer, "email")}),
        from_script({"kind": "namespace", "ref": namespace("crm", "public", "archive")}),
        from_script({"kind": "dataset", "ref": dataset(*archived)}),
        from_script({"kind": "dataset", "ref": dataset(*loose)}),
        from_script({"kind": "primary_key", "fields": [field(*customer, "id")]}),
        from_script(
            {
                "kind": "foreign_key",
                "fields": [field(*copy, "id")],
                "references": [field(*customer, "id")],
                "name": "fk_copy_customer",
            }
        ),
        from_script(
            {
                "kind": "index",
                "fields": [field(*customer, "email"), field(*customer, "id")],
                "name": "ix_email",
                "unique": True,
            }
        ),
        from_user(pii()),
        from_user(
            {
                "kind": "classification_assignment",
                "classification": classification("pii"),
                "target": field(*customer, "email"),
                "propagate": True,
            }
        ),
        from_user(
            {
                "kind": "classification_assignment",
                "classification": classification("pii"),
                "target": concept("customer"),
            }
        ),
        from_script({"kind": "system", "ref": system("lake")}),
        from_script(kind_of("lake", "file_store")),
        from_script({"kind": "dataset", "ref": dataset(*raw)}),
        from_script({"kind": "field", "ref": field(*raw, "id")}),
        from_script({"kind": "field", "ref": field(*raw, "customer_id")}),
        from_script({"kind": "primary_key", "fields": [field(*raw, "customer_id"), field(*raw, "id")]}),
        from_script(
            {"kind": "foreign_key", "fields": [field(*raw, "customer_id")], "references": [field(*customer, "id")]}
        ),
        from_script(
            {
                "kind": "index",
                "fields": [field(*raw, "id"), field(*raw, "customer_id")],
                "name": "ix_raw",
                "unique": False,
            }
        ),
    ]


def relational_export() -> AtlasExport:
    return exported(*(held(claim) for claim in relational_shop()))


def registry_of(export: AtlasExport) -> TypeRegistry:
    return TypeRegistry.of([*AtlasRelease().standard_types(), export.types])


def only(export: AtlasExport, type_name: str) -> list[str]:
    return [str(item.attributes["qualifiedName"]) for item in export.entities if item.type_name == type_name]


def test_a_relational_system_maps_to_the_relational_types() -> None:
    """
    Arrange: a system of kind relational database with a database, a schema below it, three tables and keys.
    Act: export.
    Assert: the system is an instance, its first namespace a database, each dataset a table with its name path,
    each field a column with `isPrimaryKey`, and the owners are `owner`.
    """
    export = relational_export()

    assert only(export, RdbmsEntity.instance) == ["system:crm"]
    assert only(export, RdbmsEntity.database) == ["namespace:crm/public"]
    assert only(export, CustomEntity.namespace) == ["namespace:crm/public/archive"]
    tables = {name: entity(export, name).attributes["name_path"] for name in only(export, RdbmsEntity.table)}
    assert tables == {
        "dataset:crm/loose": "loose",
        "dataset:crm/public/archive/old_customer": "archive/old_customer",
        "dataset:crm/public/customer": "customer",
        "dataset:crm/public/customer_copy": "customer_copy",
    }
    assert {name: entity(export, name).attributes.get("isPrimaryKey") for name in only(export, RdbmsEntity.column)} == {
        "field:crm/public/customer/id": True,
        "field:crm/public/customer/email": False,
        "field:crm/public/customer_copy/id": None,
    }
    assert entity(export, "dataset:crm/public/customer").custom_attributes["primary_key"] == '["id"]'
    assert entity(export, "system:crm").attributes["owner"] == "platform team"
    assert entity(export, "dataset:crm/public/customer").attributes["owner"] == "sales team"
    assert entity(export, "namespace:crm/public").custom_attributes["level"] == "schema"


def test_a_relational_foreign_key_and_index_keep_their_field_order() -> None:
    """
    Arrange: the relational shop with a named foreign key and an index on two columns in the order email, id.
    Act: export.
    Assert: each is its relational type, with its name, its uniqueness and its fields in order.
    """
    export = relational_export()

    (key,) = only(export, RdbmsEntity.foreign_key)
    (index,) = only(export, RdbmsEntity.table_index)
    assert entity(export, key).attributes["name"] == "fk_copy_customer"
    assert entity(export, key).custom_attributes["fields"] == '["id"]'
    assert entity(export, key).custom_attributes["referenced_fields"] == '["id"]'
    assert entity(export, index).attributes["isUnique"] is True
    assert entity(export, index).custom_attributes["fields"] == '["email", "id"]'


def test_each_relational_relationship_joins_the_ends_that_the_model_file_names() -> None:
    """
    Arrange: the relational shop.
    Act: export.
    Assert: each relationship type of the relational model file occurs, and both ends of each relationship have
    the types that its definition names at that end. The added custom relationships do the same.
    """
    export = relational_export()
    registry = registry_of(export)
    types = {str(item.attributes["qualifiedName"]): item.type_name for item in export.entities}

    for relation in [*RdbmsRelation, CustomRelation.instance_tables, CustomRelation.database_namespaces]:
        found = relationships(export, relation)
        definition = registry.relationships[relation]
        assert found, relation
        for link in found:
            first, second = ends(link)
            assert definition.end_def1.type_name in registry.entity_lineage(types[first]), (relation, first)
            assert definition.end_def2.type_name in registry.entity_lineage(types[second]), (relation, second)
    assert [ends(link) for link in relationships(export, CustomRelation.instance_tables)] == [
        ("system:crm", "dataset:crm/loose")
    ]
    assert [ends(link) for link in relationships(export, CustomRelation.database_namespaces)] == [
        ("namespace:crm/public", "namespace:crm/public/archive")
    ]
    assert ("namespace:crm/public", "dataset:crm/public/archive/old_customer") in {
        ends(link) for link in relationships(export, RdbmsRelation.database_tables)
    }


def test_a_non_relational_system_keeps_the_custom_types_with_its_keys_in_order() -> None:
    """
    Arrange: a file store with a dataset whose primary key, index and foreign key name fields in an order that
    differs from the declaration order, beside the relational shop.
    Act: export.
    Assert: the store keeps the custom types with its kind, its keys are custom entities, and each field of a key
    carries its place. A foreign key to a relational table is a custom foreign key.
    """
    export = relational_export()
    raw = "dataset:lake/raw/events"

    assert entity(export, "system:lake").type_name == CustomEntity.system
    assert entity(export, "system:lake").attributes["kind"] == "file_store"
    assert entity(export, raw).type_name == CustomEntity.dataset
    assert [ends(link) for link in relationships(export, CustomRelation.dataset_primary_key)] == [
        (raw, f"primary_key:{raw}")
    ]
    assert entity(export, f"primary_key:{raw}").custom_attributes["fields"] == '["customer_id", "id"]'
    assert sorted(
        (ends(link)[1], link.attributes["positions"])
        for link in relationships(export, CustomRelation.primary_key_fields)
    ) == [("field:lake/raw/events/customer_id", [1]), ("field:lake/raw/events/id", [2])]
    assert sorted(
        (ends(link)[1], link.attributes["positions"]) for link in relationships(export, CustomRelation.index_fields)
    ) == [("field:lake/raw/events/customer_id", [2]), ("field:lake/raw/events/id", [1])]
    assert entity(export, f"index:{raw}#ix_raw").attributes["is_unique"] is False
    (key,) = only(export, CustomEntity.foreign_key)
    assert [ends(link) for link in relationships(export, CustomRelation.foreign_key_references)] == [
        (key, "dataset:crm/public/customer")
    ]
    assert [
        (ends(link)[1], link.attributes["positions"])
        for link in relationships(export, CustomRelation.foreign_key_referenced_fields)
    ] == [("field:crm/public/customer/id", [1])]


def test_the_selected_relational_kind_gives_the_relational_types_and_the_other_kind_is_in_conflict() -> None:
    """
    Arrange: the relational shop, and a later claim that says crm is a file store.
    Act: export.
    Assert: the earlier claim is selected, so crm is an instance with its kind as a custom attribute and its
    datasets are tables. The later kind claim is in conflict.
    """
    other = from_script(kind_of("crm", "file_store"), minutes=1)

    export = exported(*(held(claim) for claim in [*relational_shop(), other]))

    assert only(export, RdbmsEntity.instance) == ["system:crm"]
    assert entity(export, "system:crm").custom_attributes["kind"] == "relational_database"
    assert reasons(export)[other.id] == NotExportedReason.conflict
    assert entity(export, "dataset:crm/public/customer").type_name == RdbmsEntity.table


def test_a_stale_relational_kind_loses_to_another_kind_and_the_system_keeps_the_custom_types() -> None:
    """
    Arrange: the relational shop with its kind claim stale, and a later claim that says crm is a file store.
    Act: export.
    Assert: the stale claim comes after a claim in force by the state step, so the file store is selected and the
    stale claim is in conflict. crm, its datasets and its namespaces keep the custom types, and its primary key is a custom entity.
    """
    stale_kind = from_script(kind_of("crm", "relational_database"))
    other = from_script(kind_of("crm", "file_store"), minutes=1)
    rest = [claim for claim in relational_shop() if claim.id != stale_kind.id]

    export = exported(*(held(claim) for claim in [*rest, other]), held(stale_kind, State.stale))

    assert entity(export, "system:crm").type_name == CustomEntity.system
    assert entity(export, "system:crm").attributes["kind"] == "file_store"
    assert reasons(export)[stale_kind.id] == NotExportedReason.conflict
    assert entity(export, "dataset:crm/public/customer").type_name == CustomEntity.dataset
    assert entity(export, "namespace:crm/public").type_name == CustomEntity.namespace
    assert only(export, RdbmsEntity.instance) == []
    assert "primary_key:dataset:crm/public/customer" in only(export, CustomEntity.primary_key)


def test_a_system_without_a_kind_keeps_the_custom_types() -> None:
    """
    Arrange: the shop of the export tests, which states no kind.
    Act: export.
    Assert: no entity has a relational type, and the system has no kind.
    """
    export = exported(*(held(claim) for claim in shop()))

    assert not [item for item in export.entities if item.type_name in set(RdbmsEntity)]
    assert "kind" not in entity(export, "system:crm").attributes


def test_two_primary_keys_of_one_dataset_conflict() -> None:
    """
    Arrange: the relational shop, and a later primary key of the customer table on its email.
    Act: export.
    Assert: the later key is in conflict, and the columns follow the first.
    """
    later = from_script({"kind": "primary_key", "fields": [field("crm", "public", "customer", "email")]}, minutes=1)

    export = exported(*(held(claim) for claim in [*relational_shop(), later]))

    assert reasons(export)[later.id] == NotExportedReason.conflict
    assert entity(export, "field:crm/public/customer/email").attributes["isPrimaryKey"] is False


def test_classifications_are_type_definitions_and_sit_on_their_entities() -> None:
    """
    Arrange: the relational shop, whose classification pii is on a column with propagation and on a term without.
    Act: export, validate and write the archive.
    Assert: the type definition file holds the classification with its name and description, for assets and
    terms. Each entity carries the classification with its propagate flag. Validation finds no classification
    failure.
    """
    export = relational_export()
    registry = registry_of(export)

    with zipfile.ZipFile(io.BytesIO(archive_bytes(export, registry))) as archive:
        typesdef = json.loads(archive.read("atlas-typesdef.json"))
        order = json.loads(archive.read("atlas-export-order.json"))
        stored = [EntityWithExtInfo.model_validate_json(archive.read(f"{guid}.json")).entity for guid in order]
    failures = validate(export.entities, export.relationships, registry, CustomAttributeLimits())

    (definition,) = typesdef["classificationDefs"]
    assert (definition["name"], definition["description"], definition["options"]) == (
        "dataatlas_classification_pii",
        "Personal data.",
        {"name": "PII"},
    )
    assert definition["entityTypes"] == ["Asset", "AtlasGlossaryTerm"]
    column, term = entity(export, "field:crm/public/customer/email"), entity(export, "concept:customer")
    assert [(item.type_name, item.entity_guid, item.propagate) for item in column.classifications] == [
        ("dataatlas_classification_pii", column.guid, True)
    ]
    assert [(item.type_name, item.propagate) for item in term.classifications] == [
        ("dataatlas_classification_pii", False)
    ]
    assert sorted(
        (str(item.attributes["qualifiedName"]), [(found.type_name, found.propagate) for found in item.classifications])
        for item in stored
        if item.classifications
    ) == [
        ("concept:customer", [("dataatlas_classification_pii", False)]),
        ("field:crm/public/customer/email", [("dataatlas_classification_pii", True)]),
    ]
    assert not [failure for failure in failures if failure.kind is FailureKind.not_permitted]


def test_validation_refuses_an_unknown_classification_and_one_on_a_type_it_does_not_permit() -> None:
    """
    Arrange: the relational shop, exported, with the classification definition left out of the registry, and with
    a definition that permits only terms.
    Act: validate.
    Assert: each classified entity fails, first as unknown, then as not permitted on a column.
    """
    export = relational_export()
    (definition,) = export.types.classification_defs
    without = TypeRegistry.of(
        [*AtlasRelease().standard_types(), export.types.model_copy(update={"classification_defs": ()})]
    )
    terms_only = TypeRegistry.of(
        [
            *AtlasRelease().standard_types(),
            export.types.model_copy(
                update={
                    "classification_defs": (definition.model_copy(update={"entity_types": ("AtlasGlossaryTerm",)}),)
                }
            ),
        ]
    )

    unknown = validate(export.entities, export.relationships, without, CustomAttributeLimits())
    refused = validate(export.entities, export.relationships, terms_only, CustomAttributeLimits())

    assert sorted(failure.element for failure in unknown if failure.kind is FailureKind.unknown_type) == [
        "concept:customer",
        "field:crm/public/customer/email",
    ]
    assert [failure.element for failure in refused if failure.kind is FailureKind.not_permitted] == [
        "field:crm/public/customer/email"
    ]


def test_the_export_of_each_new_kind_lacks_only_the_relational_product() -> None:
    """
    Arrange: the relational shop, whose statements include each new kind.
    Act: export and validate.
    Assert: the one failure is the missing `rdbms_type` of the instance, which no statement gives.
    """
    export = relational_export()

    failures = validate(export.entities, export.relationships, registry_of(export), CustomAttributeLimits())

    assert [(failure.element, failure.attribute, failure.kind) for failure in failures] == [
        ("system:crm", "rdbms_type", FailureKind.missing_required)
    ]


def test_the_export_with_the_relational_product_passes_validation() -> None:
    """
    Arrange: the relational shop, whose kind claim also gives the product PostgreSQL.
    Act: export and validate.
    Assert: the instance has the product as `rdbms_type`, and validation finds no failure.
    """
    plain = from_script(kind_of("crm", "relational_database"))
    with_product = from_script(kind_of("crm", "relational_database", "PostgreSQL"))
    claims = [with_product if claim.id == plain.id else claim for claim in relational_shop()]
    export = exported(*(held(claim) for claim in claims))

    failures = validate(export.entities, export.relationships, registry_of(export), CustomAttributeLimits())

    assert entity(export, "system:crm").attributes["rdbms_type"] == "PostgreSQL"
    assert failures == ()


def foreign_key_of_email(name: str | None, minutes: int = 0) -> Claim:
    """A foreign key between two tables of the relational shop, with the constraint name given or not."""
    stated: Payload = {
        "kind": "foreign_key",
        "fields": [field("crm", "public", "customer", "email")],
        "references": [field("crm", "public", "customer_copy", "id")],
    }
    return from_script(stated if name is None else {**stated, "name": name}, minutes=minutes)


def email_foreign_keys(export: AtlasExport) -> list[tuple[str, object]]:
    """The type and name of each exported foreign key from the email column."""
    return [
        (item.type_name, item.attributes.get("name", item.attributes.get("constraint_name")))
        for item in export.entities
        if str(item.attributes["qualifiedName"]).startswith("foreign_key:dataset:crm/public/customer#")
    ]


def test_an_unnamed_foreign_key_between_two_tables_is_a_custom_foreign_key() -> None:
    """
    Arrange: the relational shop with a foreign key between two of its tables that has no constraint name.
    Act: export and validate.
    Assert: the key is a custom foreign key without a name, and validation finds no failure on it.
    """
    export = exported(*(held(claim) for claim in [*relational_shop(), foreign_key_of_email(None)]))

    failures = validate(export.entities, export.relationships, registry_of(export), CustomAttributeLimits())

    assert email_foreign_keys(export) == [(CustomEntity.foreign_key, None)]
    assert not [failure for failure in failures if failure.element.startswith("foreign_key:")]


def test_a_named_and_an_unnamed_claim_of_one_foreign_key_give_one_named_relational_key() -> None:
    """
    Arrange: the relational shop with two claims of one foreign key between two tables, the earlier without a
    constraint name and the later with one.
    Act: export.
    Assert: the claims agree, and the export holds one relational foreign key with the name.
    """
    unnamed, named = foreign_key_of_email(None), foreign_key_of_email("fk_email", minutes=1)

    export = exported(*(held(claim) for claim in [*relational_shop(), unnamed, named]))

    assert email_foreign_keys(export) == [(RdbmsEntity.foreign_key, "fk_email")]
    assert unnamed.id not in reasons(export)
    assert named.id not in reasons(export)


def test_two_names_of_one_foreign_key_give_one_key_with_the_selected_name() -> None:
    """
    Arrange: the relational shop with two claims of one foreign key between two tables that give different names.
    Act: export.
    Assert: the export holds one relational foreign key with the name of the earlier claim, and the later claim
    is in conflict.
    """
    first, second = foreign_key_of_email("fk_email", minutes=1), foreign_key_of_email("fk_mail", minutes=2)

    export = exported(*(held(claim) for claim in [*relational_shop(), first, second]))

    assert email_foreign_keys(export) == [(RdbmsEntity.foreign_key, "fk_email")]
    assert reasons(export)[second.id] == NotExportedReason.conflict


def test_two_exports_of_one_relational_store_are_equal_byte_for_byte() -> None:
    """
    Arrange: the relational shop.
    Act: export it twice, the second time with the claims in reverse order, and write each archive.
    Assert: the archives are equal.
    """
    first = relational_export()
    second = exported(*(held(claim) for claim in reversed(relational_shop())))

    assert archive_bytes(first, registry_of(first)) == archive_bytes(second, registry_of(second))


def test_the_gap_report_names_kinds_owners_and_tables_without_a_primary_key() -> None:
    """
    Arrange: the relational shop, where one system has no owner, three tables have no primary key, and the shop's
    codebase has no owner.
    Act: export, validate and report the gaps.
    Assert: the recommended kind and owner are counted per type, and the part for relational datasets lists each
    table without a primary key.
    """
    stated = relational_shop()
    claims = [held(claim) for claim in stated]
    export = exported(*claims)

    report = gap_report(
        export,
        validate(export.entities, export.relationships, registry_of(export), CustomAttributeLimits()),
        claims,
        (),
        (),
    )

    lacking = {(item.type_name, item.attribute): (item.lacking, item.total) for item in report.lacking}
    assert lacking[CustomEntity.system, "owner"] == (1, 1)
    assert lacking[CustomEntity.system, "product"] == (1, 1)
    assert (CustomEntity.system, "kind") not in lacking
    assert (RdbmsEntity.instance, "owner") not in lacking
    assert lacking[RdbmsEntity.table, "owner"] == (3, 4)
    assert report.tables_without_primary_key == (
        "dataset:crm/loose",
        "dataset:crm/public/archive/old_customer",
        "dataset:crm/public/customer_copy",
    )
    assert "dataset:crm/loose" in report.assets_without_term
    assert [(failure.element, failure.attribute) for failure in report.missing_required] == [
        ("system:crm", "rdbms_type")
    ]


# Tools


def tool_claims() -> list[Claim]:
    """A relational system with two tables, keys, an index, owners and a classification, stated by a script."""
    customer, orders = ("crm", "public", "customer"), ("crm", "public", "orders")
    payloads: list[Payload] = [
        {"kind": "system", "ref": system("crm")},
        {"kind": "dataset", "ref": dataset(*customer)},
        {"kind": "field", "ref": field(*customer, "id")},
        {"kind": "field", "ref": field(*customer, "email")},
        {"kind": "dataset", "ref": dataset(*orders)},
        {"kind": "field", "ref": field(*orders, "customer_id")},
        kind_of("crm", "relational_database"),
        {"kind": "owner", "subject": system("crm"), "text": "platform team"},
        {"kind": "primary_key", "fields": [field(*customer, "id")]},
        {
            "kind": "foreign_key",
            "fields": [field(*orders, "customer_id")],
            "references": [field(*customer, "id")],
            "name": "fk_orders_customer",
        },
        {"kind": "index", "fields": [field(*customer, "email")], "name": "ix_email", "unique": True},
        pii(),
        {
            "kind": "classification_assignment",
            "classification": classification("pii"),
            "target": field(*customer, "email"),
        },
    ]
    return [from_script(payload) for payload in payloads]


def lines_of(text: str) -> list[str]:
    return [line.split(" | ", 1)[0] for line in text.splitlines()]


def test_about_a_dataset_shows_its_keys_and_the_foreign_keys_in_both_directions(
    call_tool: ToolCaller, data_dir: Path
) -> None:
    """
    Arrange: a customer table with a primary key, an index and a foreign key that refers to it from orders.
    Act: ask about the customer table and the orders table.
    Assert: the customer table shows its primary key, its index and the foreign key to it; the orders table shows
    the foreign key from it.
    """
    fill(data_dir, tool_claims())

    customer = lines_of(call_tool("atlas_about", {"key": "dataset:crm/public/customer"}))
    orders = lines_of(call_tool("atlas_about", {"key": "dataset:crm/public/orders"}))

    foreign_key = (
        "foreign key dataset:crm/public/orders (customer_id) references dataset:crm/public/customer (id) "
        "named 'fk_orders_customer'"
    )
    assert "primary key of dataset:crm/public/customer (id)" in customer
    assert "unique index 'ix_email' on dataset:crm/public/customer (email)" in customer
    assert foreign_key in customer
    assert foreign_key in orders


def catalog_with_a_foreign_key(*more: Payload) -> list[Claim]:
    """
    The keyed catalog of the shop imported, with the system declared and a concept that a column of each of the two
    tables stores, and the claims that `more` states. The catalog states a foreign key from orders to store and no
    join.
    """
    orders, store = ("shop", "sales", "orders"), ("shop", "crm", "store")
    payloads: list[Payload] = [
        {"kind": "system", "ref": system("shop")},
        {"kind": "concept", "ref": concept("store"), "definition": "A shop of the chain."},
        {"kind": "meaning", "asset": field(*orders, "store_no"), "concept": concept("store"), "match": "exact"},
        {"kind": "meaning", "asset": field(*store, "store_no"), "concept": concept("store"), "match": "exact"},
        *more,
    ]
    return [
        *(from_script(payload) for payload in payloads),
        *imported(run(rows_file(*keyed_rows()), catalog_day())).claims,
    ]


def test_a_foreign_key_without_a_join_statement_gives_a_join_line(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: an imported catalog with a foreign key from orders to store and no join statement, and a concept that
    both tables store.
    Act: ask about the orders table and about the concept.
    Assert: each answer has the many-to-one join of the foreign key, cited by the foreign key claim, marked as a
    foreign key with its constraint name.
    """
    joined = (
        "join field:shop/sales/orders/store_no = field:shop/crm/store/store_no and "
        "field:shop/sales/orders/region = field:shop/crm/store/region (many_to_one)"
    )
    fill(data_dir, catalog_with_a_foreign_key())

    about = call_tool("atlas_about", {"key": "dataset:shop/sales/orders"})
    concept_text = call_tool("atlas_concept", {"key": "concept:store"})

    about_line = next(line for line in about.splitlines() if line.startswith(joined))
    assert "foreign key 'fk_orders_store'" in about_line
    assert list_facts_under(concept_text, "joins:") == [f"  {joined}"]
    assert "foreign key 'fk_orders_store'" in next(
        line for line in concept_text.splitlines() if "(many_to_one)" in line
    )


def test_a_join_and_a_foreign_key_on_the_same_fields_give_one_line_that_cites_both(
    call_tool: ToolCaller, data_dir: Path
) -> None:
    """
    Arrange: the imported catalog with its foreign key, and a join statement that pairs the same fields from the
    referenced side as one_to_many.
    Act: ask for the concept.
    Assert: one join line, which cites the join claim and the foreign key claim.
    """
    orders, store = ("shop", "sales", "orders"), ("shop", "crm", "store")
    join: Payload = {
        "kind": "relationship",
        "left": [field(*store, "region"), field(*store, "store_no")],
        "right": [field(*orders, "region"), field(*orders, "store_no")],
        "cardinality": "one_to_many",
    }
    claims = catalog_with_a_foreign_key(join)
    fill(data_dir, claims)

    text = call_tool("atlas_concept", {"key": "concept:store"})

    (line,) = [line for line in text.splitlines() if "(many_to_one)" in line]
    cited = {claim.id for claim in claims if claim.statement.kind in ("relationship", "foreign_key")}
    assert len(cited) == 2
    assert all(claim_id in line for claim_id in cited)
    assert "foreign key 'fk_orders_store'" in line


def test_about_a_system_shows_its_kind_and_owner_and_an_asset_its_classification(
    call_tool: ToolCaller, data_dir: Path
) -> None:
    """
    Arrange: a relational system with an owner, and a classified column.
    Act: ask about the system and about the column.
    Assert: the system shows its kind and owner, and the column its classification.
    """
    fill(data_dir, tool_claims())

    about_system = lines_of(call_tool("atlas_about", {"key": "system:crm"}))
    about_column = lines_of(call_tool("atlas_about", {"key": "field:crm/public/customer/email"}))

    assert "system:crm is a relational_database" in about_system
    assert "system:crm is owned by 'platform team'" in about_system
    assert "field:crm/public/customer/email is classified classification:pii" in about_column


def test_a_person_declares_a_classification_through_the_server(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: an atlas with a declared field.
    Act: declare a classification and assign it with atlas_declare, then find it by its name.
    Assert: both claims are recorded, and the classification is found by its name.
    """
    fill(data_dir, tool_claims()[:4])

    recorded_text = call_tool(
        "atlas_declare",
        {
            "project": build_test_project().id,
            "statements": [
                {
                    "kind": "classification",
                    "ref": "classification:confidential",
                    "name": "Confidential",
                    "description": "Only for staff.",
                },
                {
                    "kind": "classification_assignment",
                    "classification": "classification:confidential",
                    "target": "field:crm/public/customer/id",
                },
            ],
            "origin": "the data steward",
            "content": "Customer ids are confidential.",
            "agent": "atlas",
            "model": "top",
        },
    )
    found = call_tool("atlas_find", {"text": "Confidential"})

    assert recorded_text == "Recorded 2 claims."
    assert "classification:confidential" in found


def test_the_gap_tool_lists_relational_datasets_without_a_primary_key(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: a relational system whose orders table has no primary key.
    Act: list the export gaps.
    Assert: the part for relational datasets without a primary key lists the orders table only.
    """
    fill(data_dir, tool_claims())

    text = call_tool("atlas_export_gaps", {})

    part = text.split("relational datasets without a primary key:\n", 1)[1].splitlines()
    assert part[0] == "  dataset:crm/public/orders"
    assert not part[1:2] or not part[1].startswith("  dataset:")


def test_the_schema_tool_lists_the_new_tables(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: an atlas with claims.
    Act: list the schema of the index.
    Assert: each new statement table is listed.
    """
    fill(data_dir, tool_claims())

    text = call_tool("atlas_schema", {})

    listed = {line.split(" ", 1)[0].rstrip(":") for line in text.splitlines() if not line.startswith(" ")}
    assert {table.__tablename__ for table in key_tables()} <= listed
