# /// script
# requires-python = ">=3.12"
# dependencies = ["sqlalchemy>=2.1"]
# ///
"""Flatten JetBrains IDE database introspection metadata into a SQLite file for querying.

JetBrains IDEs (DataGrip, IntelliJ IDEA Ultimate, PyCharm Professional, ...) store what they
introspect from each data source as a flat "dbm" XML model: one element per database object,
linked to its parent by id. This script loads those models, the data source definitions, and
the stored source text of views and routines into SQLite.

Usage:
    uv run jb_db_parser.py locate
    uv run jb_db_parser.py build <PATH> [<PATH> ...] [--out FILE]
    uv run jb_db_parser.py schema <DB>
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from typing import ClassVar

from sqlalchemy import (
    ColumnElement,
    Engine,
    ForeignKey,
    Integer,
    MetaData,
    SQLColumnExpression,
    Text,
    UniqueConstraint,
    and_,
    case,
    cast,
    create_engine,
    event,
    func,
    insert,
    inspect,
    or_,
    select,
    text,
)
from sqlalchemy.ext.associationproxy import AssociationProxy, association_proxy
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    aliased,
    attribute_keyed_dict,
    mapped_column,
    relationship,
)
from sqlalchemy.pool import ConnectionPoolEntry
from sqlalchemy.schema import CreateTable, CreateView


class Base(DeclarativeBase):
    # STRICT tables accept only INTEGER, REAL, TEXT, BLOB and ANY column types.
    type_annotation_map: ClassVar[dict[type[str], type[Text]]] = {str: Text}


class DataSource(Base):
    """One configured connection: its definition and the model file introspected from it."""

    __tablename__ = "data_sources"
    __table_args__ = ({"sqlite_strict": True},)

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(unique=True, comment="uuid when known, else the model file path")
    name: Mapped[str | None] = mapped_column()
    uuid: Mapped[str | None] = mapped_column()
    rdbms: Mapped[str | None] = mapped_column()
    format_version: Mapped[str | None] = mapped_column()
    driver: Mapped[str | None] = mapped_column()
    jdbc_url: Mapped[str | None] = mapped_column()
    definition_file: Mapped[str | None] = mapped_column()
    model_file: Mapped[str | None] = mapped_column()

    objects: Mapped[list[DbObject]] = relationship(back_populates="data_source", cascade="all, delete-orphan")
    sources: Mapped[list[SourceText]] = relationship(back_populates="data_source", cascade="all, delete-orphan")


class Prop(Base):
    """One property of an object: a childless child element or an extra attribute."""

    __tablename__ = "props"
    __table_args__ = ({"sqlite_strict": True},)

    object_id: Mapped[int] = mapped_column(ForeignKey("objects.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True, comment="DataType, NotNull, ColNames, Comment, ...")
    value: Mapped[str | None] = mapped_column()

    owner: Mapped[DbObject] = relationship(back_populates="props")

    @classmethod
    def of(cls, key: str, value: str | None) -> Prop:
        return cls(key=key, value=value)


class DbObject(Base):
    """One element of a dbm model: database, schema, table, column, key, ..."""

    __tablename__ = "objects"
    __table_args__ = (
        UniqueConstraint("data_source_id", "model_id"),
        {"sqlite_strict": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"), index=True)
    model_id: Mapped[str] = mapped_column(comment="id attribute in the XML model")
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("objects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(index=True, comment="XML element name")
    name: Mapped[str | None] = mapped_column(index=True)
    database: Mapped[str | None] = mapped_column(comment="nearest ancestor of kind database")
    schema: Mapped[str | None] = mapped_column(comment="nearest ancestor of kind schema")
    path: Mapped[str | None] = mapped_column(comment="names from the top down, joined with '.'")

    data_source: Mapped[DataSource] = relationship(back_populates="objects")
    parent: Mapped[DbObject | None] = relationship(back_populates="children", remote_side="DbObject.id")
    children: Mapped[list[DbObject]] = relationship(back_populates="parent")
    props: Mapped[dict[str, Prop]] = relationship(
        collection_class=attribute_keyed_dict("key"),
        cascade="all, delete-orphan",
        back_populates="owner",
    )
    values: AssociationProxy[dict[str, str]] = association_proxy("props", "value", creator=Prop.of)


class SourceText(Base):
    """Stored source text of a view, routine or trigger from a storage_v2 directory."""

    __tablename__ = "sources"
    __table_args__ = ({"sqlite_strict": True},)

    id: Mapped[int] = mapped_column(primary_key=True)
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(comment="relative to the storage_v2 directory")
    kind: Mapped[str | None] = mapped_column(comment="directory the file sits in")
    name: Mapped[str | None] = mapped_column()
    text: Mapped[str | None] = mapped_column()

    data_source: Mapped[DataSource] = relationship(back_populates="sources")


def flag(value: SQLColumnExpression[str | None]) -> ColumnElement[bool]:
    """A dbm boolean property: present as '1' when true, absent when false."""
    return func.coalesce(value, "0") == "1"


def name_list(value: SQLColumnExpression[str | None]) -> ColumnElement[str | None]:
    """ColNames and RefColNames separate names with a newline."""
    return func.replace(value, "\n", ", ")


def register_views(metadata: MetaData) -> list[CreateView]:
    """Attach the convenience views to the metadata, so that create_all emits them after the tables."""
    comment = aliased(Prop, name="comment_prop")
    relations = CreateView(
        select(
            DataSource.key.label("data_source"),
            DbObject.database,
            DbObject.schema,
            DbObject.name.label("relation"),
            DbObject.kind,
            DbObject.id,
            comment.value.label("comment"),
        )
        .join(DbObject.data_source)
        .outerjoin(comment, and_(comment.object_id == DbObject.id, comment.key == "Comment"))
        .where(DbObject.kind.in_(("table", "view", "mat-view", "foreign-table"))),
        "v_relations",
        metadata=metadata,
    )
    relation = relations.table.c

    column = aliased(DbObject, name="col")
    column_props = {
        key: aliased(Prop, name=f"p_{key.lower()}")
        for key in ("Position", "DataType", "NotNull", "DefaultExpression", "Comment")
    }
    data_type = column_props["DataType"].value
    columns_select = (
        select(
            relation.data_source,
            relation.database,
            relation.schema,
            relation.relation,
            relation.kind.label("relation_kind"),
            column.name.label("column_name"),
            cast(column_props["Position"].value, Integer).label("position"),
            case(
                (func.instr(data_type, "|") > 0, func.substr(data_type, 1, func.instr(data_type, "|") - 1)),
                else_=data_type,
            ).label("data_type"),
            flag(column_props["NotNull"].value).label("not_null"),
            column_props["DefaultExpression"].value.label("default_expression"),
            column_props["Comment"].value.label("comment"),
        )
        .select_from(relations.table)
        .join(column, and_(column.parent_id == relation.id, column.kind == "column"))
    )
    for key, prop in column_props.items():
        columns_select = columns_select.outerjoin(prop, and_(prop.object_id == column.id, prop.key == key))

    constraint = aliased(DbObject, name="con")
    constraint_props = {
        key: aliased(Prop, name=f"p_{key.lower()}")
        for key in ("ColNames", "Primary", "Unique", "RefSchemaName", "RefTableName", "RefColNames", "Predicate")
    }
    constraints_select = (
        select(
            relation.data_source,
            relation.database,
            relation.schema,
            relation.relation,
            constraint.kind,
            constraint.name.label("constraint_name"),
            name_list(constraint_props["ColNames"].value).label("columns"),
            flag(constraint_props["Primary"].value).label("is_primary"),
            or_(constraint.kind == "key", flag(constraint_props["Unique"].value)).label("is_unique"),
            constraint_props["RefSchemaName"].value.label("ref_schema"),
            constraint_props["RefTableName"].value.label("ref_relation"),
            name_list(constraint_props["RefColNames"].value).label("ref_columns"),
            constraint_props["Predicate"].value.label("predicate"),
        )
        .select_from(relations.table)
        .join(
            constraint,
            and_(
                constraint.parent_id == relation.id,
                constraint.kind.in_(("key", "foreign-key", "index", "check")),
            ),
        )
    )
    for key, prop in constraint_props.items():
        constraints_select = constraints_select.outerjoin(prop, and_(prop.object_id == constraint.id, prop.key == key))
    constraints = CreateView(constraints_select, "v_constraints", metadata=metadata)
    found = constraints.table.c

    foreign_keys = CreateView(
        select(
            found.data_source,
            found.database,
            found.schema,
            found.relation,
            found.constraint_name,
            found.columns,
            func.coalesce(found.ref_schema, found.schema).label("ref_schema"),
            found.ref_relation,
            found.ref_columns,
        ).where(found.kind == "foreign-key"),
        "v_foreign_keys",
        metadata=metadata,
    )
    return [
        relations,
        CreateView(columns_select, "v_columns", metadata=metadata),
        constraints,
        foreign_keys,
    ]


def sqlite_engine(path: Path, *, read_only: bool) -> Engine:
    engine = create_engine(f"sqlite:///{path}")

    @event.listens_for(engine, "connect")
    def set_pragmas(dbapi_connection: sqlite3.Connection, _record: ConnectionPoolEntry) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        match read_only:
            case True:
                cursor.execute("PRAGMA query_only = ON")
            case False:
                cursor.execute("PRAGMA journal_mode = WAL")
                cursor.execute("PRAGMA synchronous = NORMAL")
        cursor.close()

    return engine


@dataclass(eq=False)
class ParsedObject:
    model_id: str
    parent_model_id: str | None
    kind: str
    name: str | None
    props: dict[str, str] = field(default_factory=dict)


def local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def is_uuid(value: str) -> bool:
    return (
        re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", value) is not None
    )


def sniff(path: Path, marker: bytes) -> bool:
    try:
        with path.open("rb") as handle:
            return marker in handle.read(8192)
    except OSError:
        return False


def parse_xml(path: Path) -> ET.Element | None:
    try:
        return ET.parse(path).getroot()
    except (ET.ParseError, OSError) as error:
        print(f"skip {path}: {error}", file=sys.stderr)
        return None


def discover(roots: list[Path]) -> tuple[list[Path], list[Path], list[Path]]:
    """Return (definition files, model files, storage directories) found under the roots."""
    files = [
        found
        for root in roots
        for found in ([root] if root.is_file() else root.rglob("*.xml"))
        if ".corrupted." not in found.name
    ]
    definitions = [f for f in files if f.name in ("dataSources.xml", "dataSources.local.xml")]
    models = [f for f in files if f not in definitions and sniff(f, b"database-model")]
    storages = [d for root in roots if root.is_dir() for d in root.rglob("storage_v2") if d.is_dir()]
    return definitions, models, storages


def walk_model(model: ET.Element) -> Iterator[ParsedObject]:
    """Yield every object in a database-model element.

    An object is an element with an id or a name attribute. Childless elements without
    either are properties of the enclosing object. The parent attribute links an object
    to its parent, and nesting is the fallback when it is absent.
    """
    synthetic = 0

    def visit(element: ET.Element, enclosing: str | None) -> Iterator[ParsedObject]:
        nonlocal synthetic
        for child in element:
            match child.get("id"), child.get("name"), len(child):
                case None, None, 0:
                    continue  # a property: read by its owner
                case None, _, _:
                    synthetic += 1
                    model_id = f"_{synthetic}"
                case found_id, _, _:
                    model_id = found_id
            props = {key: value for key, value in child.attrib.items() if key not in ("id", "parent", "name")} | {
                local_tag(prop.tag): (prop.text or "")
                for prop in child
                if prop.get("id") is None and prop.get("name") is None and len(prop) == 0
            }
            yield ParsedObject(
                model_id=model_id,
                parent_model_id=child.get("parent") or enclosing,
                kind=local_tag(child.tag),
                name=child.get("name"),
                props=props,
            )
            yield from visit(child, model_id)

    yield from visit(model, None)


class Loader:
    """Collects data sources by key and the rows for their objects, properties and source text.

    Ids are assigned here so that the rows go to the database as ORM bulk inserts. The unit
    of work would otherwise sort a self-referential object tree row by row.
    """

    def __init__(self) -> None:
        self.sources: dict[str, DataSource] = {}
        self.object_rows: list[dict[str, object]] = []
        self.prop_rows: list[dict[str, object]] = []
        self.source_rows: list[dict[str, object]] = []
        self.object_ids = count(1)

    def source(self, key: str, uuid: str | None = None) -> DataSource:
        if key not in self.sources:
            self.sources[key] = DataSource(id=len(self.sources) + 1, key=key, uuid=uuid)
        return self.sources[key]

    def read_definitions(self, path: Path) -> None:
        root = parse_xml(path)
        if root is None:
            return
        for element in root.iter("data-source"):
            if not (uuid := element.get("uuid")):
                continue
            source = self.source(uuid, uuid)
            source.name = element.get("name") or source.name
            source.driver = element.findtext("driver-ref") or source.driver
            source.jdbc_url = element.findtext("jdbc-url") or source.jdbc_url
            if path.name == "dataSources.xml":
                source.definition_file = str(path)

    def read_model(self, path: Path) -> None:
        root = parse_xml(path)
        if root is None:
            return
        stem = path.stem
        key = stem if is_uuid(stem) else str(path)
        wrappers = [root] if local_tag(root.tag) == "dataSource" else list(root.iter("dataSource")) or [root]
        for wrapper in wrappers:
            models = [wrapper] if local_tag(wrapper.tag) == "database-model" else list(wrapper.iter("database-model"))
            for model in models:
                source = self.source(key, stem if is_uuid(stem) else None)
                source.name = source.name or wrapper.get("name")
                source.rdbms = model.get("dbms") or model.get("rdbms") or source.rdbms
                source.format_version = model.get("format-version")
                source.model_file = str(path)
                self.add_objects(source, list(walk_model(model)))

    def add_objects(self, source: DataSource, parsed: list[ParsedObject]) -> None:
        ids = {item.model_id: next(self.object_ids) for item in parsed}
        by_model_id = {item.model_id: item for item in parsed}

        def lineage(item: ParsedObject) -> list[ParsedObject]:
            chain: list[ParsedObject] = []
            current: ParsedObject | None = item
            while current is not None and current not in chain:
                chain.append(current)
                current = by_model_id.get(current.parent_model_id) if current.parent_model_id else None
            return chain[::-1]

        def nearest(chain: list[ParsedObject], kind: str) -> str | None:
            return next((link.name for link in reversed(chain) if link.kind == kind), None)

        for item in parsed:
            chain = lineage(item)
            object_id = ids[item.model_id]
            self.object_rows.append(
                {
                    "id": object_id,
                    "data_source_id": source.id,
                    "model_id": item.model_id,
                    "parent_id": ids.get(item.parent_model_id) if item.parent_model_id else None,
                    "kind": item.kind,
                    "name": item.name,
                    "database": nearest(chain, "database"),
                    "schema": nearest(chain, "schema"),
                    "path": ".".join(link.name for link in chain if link.name),
                }
            )
            self.prop_rows.extend(
                {"object_id": object_id, "key": key, "value": value} for key, value in item.props.items()
            )

    def read_storage(self, storage: Path) -> None:
        owner = storage.parent.name
        source = self.source(owner if is_uuid(owner) else str(storage.parent), owner if is_uuid(owner) else None)
        for file in storage.rglob("*"):
            if not file.is_file() or file.suffix == ".meta":
                continue
            meta = file.with_suffix(".meta")
            meta_name = next(
                (
                    line[3:].strip()
                    for line in (meta.read_text(errors="replace").splitlines() if meta.is_file() else [])
                    if line.startswith("#n:")
                ),
                None,
            )
            # File stems look like "<name>.<hash>": drop the hash when no .meta names the object.
            name = meta_name or (file.stem.rsplit(".", 1)[0] if "." in file.stem else file.stem)
            self.source_rows.append(
                {
                    "data_source_id": source.id,
                    "path": str(file.relative_to(storage)),
                    "kind": file.parent.name,
                    "name": name,
                    "text": file.read_text(errors="replace"),
                }
            )


def jetbrains_config_root() -> Path:
    match sys.platform:
        case "win32":
            return Path(os.environ["APPDATA"]) / "JetBrains"
        case "darwin":
            return Path.home() / "Library" / "Application Support" / "JetBrains"
        case _:
            return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "JetBrains"


def locate() -> None:
    """Print each IDE configuration directory and DataGrip project that has data sources."""
    config_root = jetbrains_config_root()
    configs = sorted(path.parent.parent for path in config_root.glob("*/options/dataSources.xml"))
    projects = sorted(path.parent for path in (Path.home() / "DataGripProjects").glob("*/.idea/dataSources.xml"))
    for path in configs + projects:
        print(path)
    if not configs + projects:
        sys.exit(f"no data sources under {config_root} or {Path.home() / 'DataGripProjects'}")


def build(roots: list[Path], out: Path) -> None:
    if missing := [str(root) for root in roots if not root.exists()]:
        sys.exit(f"not found: {', '.join(missing)}")
    definitions, models, storages = discover(roots)
    loader = Loader()
    for path in definitions:
        loader.read_definitions(path)
    for path in models:
        loader.read_model(path)
    for storage in storages:
        loader.read_storage(storage)

    out.parent.mkdir(parents=True, exist_ok=True)
    for stale in (out, out.with_name(out.name + "-wal"), out.with_name(out.name + "-shm")):
        stale.unlink(missing_ok=True)
    engine = sqlite_engine(out, read_only=False)
    register_views(Base.metadata)
    Base.metadata.create_all(engine)
    # Keep the loaded attributes readable after commit: the summary below prints them.
    with Session(engine, expire_on_commit=False) as session, session.begin():
        # A child can come before its parent in the XML: check foreign keys at commit.
        session.execute(text("PRAGMA defer_foreign_keys = ON"))
        session.add_all(loader.sources.values())
        session.flush()
        for entity, rows in (
            (DbObject, loader.object_rows),
            (Prop, loader.prop_rows),
            (SourceText, loader.source_rows),
        ):
            if rows:
                session.execute(insert(entity), rows)
        counts = session.execute(
            select(DbObject.kind, func.count()).group_by(DbObject.kind).order_by(func.count().desc())
        ).all()
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    engine.dispose()

    print(f"wrote {out}")
    print(f"data sources: {len(loader.sources)}  model files: {len(models)}  source texts: {len(loader.source_rows)}")
    for source in loader.sources.values():
        print(f"  {source.key}  {source.name or '?'}  {source.rdbms or '-'}  {source.model_file or 'no model'}")
    print("objects: " + ", ".join(f"{kind} {n}" for kind, n in counts))


def schema(db_path: Path) -> None:
    if not db_path.is_file():
        sys.exit(f"not found: {db_path}")
    engine = sqlite_engine(db_path, read_only=True)
    inspector = inspect(engine)
    tables = [
        str(CreateTable(Base.metadata.tables[name]).compile(engine)).strip()
        for name in inspector.get_table_names()
        if name in Base.metadata.tables
    ]
    views = [str(inspector.get_view_definition(name)).strip() for name in inspector.get_view_names()]
    engine.dispose()
    for statement in tables + views:
        print(statement + ";\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Load JetBrains IDE database metadata into SQLite.")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser(
        "locate", help="print the IDE configuration directories and DataGrip projects that have data sources"
    )

    build_cmd = commands.add_parser("build", help="parse metadata into a SQLite file")
    build_cmd.add_argument(
        "paths", nargs="+", type=Path, help=".idea directories, IDE config directories, or model files"
    )
    build_cmd.add_argument("--out", type=Path, default=Path(".claude/jb-db/metadata.sqlite"))

    schema_cmd = commands.add_parser("schema", help="print the tables and views of a built file")
    schema_cmd.add_argument("db", type=Path)

    args = parser.parse_args()
    match args.command:
        case "locate":
            locate()
        case "build":
            build([path.expanduser() for path in args.paths], args.out.expanduser())
        case "schema":
            schema(args.db.expanduser())
        case unknown:
            parser.error(f"unknown command: {unknown}")


if __name__ == "__main__":
    main()
