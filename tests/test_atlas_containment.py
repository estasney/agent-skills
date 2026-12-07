from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import Connection

from agent_skills_mcp.atlas.claims import Claim, Report, Script
from agent_skills_mcp.atlas.index import container_chain, contents_of, rules_in_force, things_inside
from agent_skills_mcp.atlas.refs import NamespaceRef, enclosing_of, key_of, parse_key
from tests.atlas_db import Atlases
from tests.atlas_payloads import Payload, dataset, field, parse, rule, rule_scope, system
from tests.test_atlas_index import indexed


def namespace(name: str, *path: str) -> Payload:
    return {"kind": "namespace", "system": name, "path": list(path)}


def claim(payload: Payload) -> Claim:
    return Claim.record(
        parse(payload),
        Report(kind="report", origin="test", content="stated by the test"),
        Script(kind="script", name="test"),
        datetime(2026, 12, 1, tzinfo=UTC),
    )


def oracle_statements() -> list[Payload]:
    """A platform, a database system that is part of it, a database and a schema in it, and two tables."""
    return [
        {"kind": "system", "ref": system("oracle")},
        {"kind": "system", "ref": system("oracle-erp"), "part_of": system("oracle")},
        {"kind": "namespace", "ref": namespace("oracle-erp", "ERP"), "level": "database"},
        {"kind": "namespace", "ref": namespace("oracle-erp", "ERP", "SALES"), "level": "schema"},
        {"kind": "dataset", "ref": dataset("oracle-erp", "ERP", "SALES", "ORDERS")},
        {"kind": "field", "ref": field("oracle-erp", "ERP", "SALES", "ORDERS", "ID")},
        {"kind": "dataset", "ref": dataset("oracle-erp", "AUDIT")},
        {"kind": "rule", "ref": rule("live"), "description": "Read live rows only."},
        rule_scope("live", namespace("oracle-erp", "ERP"), "required"),
        {"kind": "rule", "ref": rule("masked"), "description": "Mask personal data."},
        rule_scope("masked", system("oracle"), "required"),
    ]


@pytest.fixture
def oracle(tmp_path: Path) -> Iterator[Connection]:
    with Atlases() as databases:
        database = indexed(databases, tmp_path, [claim(payload) for payload in oracle_statements()])
        with database.reader.connect() as connection:
            yield connection


def test_namespace_key_round_trips_and_encloses_by_key_path() -> None:
    """
    Arrange: a schema key and a table key below it.
    Act: parse the keys and walk what encloses them.
    Assert: the table is in the schema, the schema in the database, the database in the system.
    """
    schema = parse_key("namespace:oracle-erp/ERP/SALES")
    table = parse_key("dataset:oracle-erp/ERP/SALES/ORDERS")

    assert isinstance(schema, NamespaceRef)

    assert key_of(schema) == "namespace:oracle-erp/ERP/SALES"
    enclosing = [enclosing_of(table), enclosing_of(schema), enclosing_of(schema.container)]

    assert [None if ref is None else key_of(ref) for ref in enclosing] == [
        "namespace:oracle-erp/ERP/SALES",
        "namespace:oracle-erp/ERP",
        "system:oracle-erp",
    ]


def test_system_cannot_be_part_of_itself() -> None:
    """
    Arrange: a system declaration that names itself as its parent.
    Act: validate it.
    Assert: validation fails, so no containment cycle of one system enters the atlas.
    """
    with pytest.raises(ValidationError, match="part of itself"):
        parse({"kind": "system", "ref": system("oracle"), "part_of": system("oracle")})


def test_container_chain_stops_at_a_cycle() -> None:
    """
    Arrange: two systems that each name the other as parent.
    Act: walk the chain of one.
    Assert: the walk ends, with each system once.
    """
    assert container_chain("system:a", {"system:a": "system:b", "system:b": "system:a"}) == ["system:a", "system:b"]


def test_lookup_inside_a_parent_system_includes_its_parts(oracle: Connection) -> None:
    """
    Arrange: a platform with a database system that is part of it.
    Act: list what is inside the platform, then inside the database namespace.
    Assert: the platform includes every level below it; the database includes only its schema and that schema's table.
    """
    assert things_inside(oracle, "system:oracle") == {
        "system:oracle-erp",
        "namespace:oracle-erp/ERP",
        "namespace:oracle-erp/ERP/SALES",
        "dataset:oracle-erp/ERP/SALES/ORDERS",
        "field:oracle-erp/ERP/SALES/ORDERS/ID",
        "dataset:oracle-erp/AUDIT",
    }
    assert things_inside(oracle, "namespace:oracle-erp/ERP") == {
        "namespace:oracle-erp/ERP/SALES",
        "dataset:oracle-erp/ERP/SALES/ORDERS",
        "field:oracle-erp/ERP/SALES/ORDERS/ID",
    }


def test_namespace_contains_the_datasets_its_key_path_names(oracle: Connection) -> None:
    """
    Arrange: a schema with one table.
    Act: list the contents of the schema.
    Assert: the table is listed.
    """
    assert [thing.key for thing in contents_of(oracle, "namespace:oracle-erp/ERP/SALES")] == [
        "dataset:oracle-erp/ERP/SALES/ORDERS"
    ]


def test_rules_on_a_namespace_or_a_parent_system_reach_the_datasets_below(oracle: Connection) -> None:
    """
    Arrange: a rule on the database namespace and a rule on the parent platform.
    Act: read the rules in force for a table in the database and for a table outside it.
    Assert: the table in the database gets both rules; the other table gets only the platform's rule.
    """
    inside = {found.rule for found in rules_in_force(oracle, "dataset:oracle-erp/ERP/SALES/ORDERS")}
    outside = {found.rule for found in rules_in_force(oracle, "dataset:oracle-erp/AUDIT")}

    assert inside == {"rule:live", "rule:masked"}
    assert outside == {"rule:masked"}
