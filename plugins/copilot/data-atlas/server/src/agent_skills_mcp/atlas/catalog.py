import json
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Annotated, Literal, Self, assert_never
from urllib.parse import quote

from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter, ValidationError, model_validator

from agent_skills_mcp.atlas.base import AtlasRecord, BareName, Names, Text
from agent_skills_mcp.atlas.boundary import Refused, validation_problems
from agent_skills_mcp.atlas.claims import Claim, Passage, Script, with_path_containers
from agent_skills_mcp.atlas.refs import DatasetRef, FieldRef, KeyName, NamedRef, ProcessRef, SystemRef, key_of
from agent_skills_mcp.atlas.statements import (
    AnyStatement,
    DatasetDeclaration,
    DatasetIndex,
    Description,
    FieldDeclaration,
    ForeignKey,
    KindOfSystem,
    Owner,
    PrimaryKey,
    ProcessDeclaration,
    SystemKindName,
    declared_by,
    declared_with,
    key_fields_problem,
    undeclared,
)
from agent_skills_mcp.atlas.units import numbered_lines

type AnyCatalogRow = SystemRow | DatasetRow | FieldRow | PrimaryKeyRow | ForeignKeyRow | IndexRow | RoutineRow
type CatalogRow = Annotated[AnyCatalogRow, Field(discriminator="kind")]


def refuse_bad_key_fields(system: BareName, path: tuple[str, ...], names: Sequence[str]) -> None:
    """The check of the statement on the fields of one key list, so that the refusal names the row's line."""
    problem = key_fields_problem(fields_of(system, path, names))
    if problem is not None:
        raise ValueError(problem)


class SystemRow(AtlasRecord):
    """What the catalog says of its system. The export query of a relational catalog gives relational_database."""

    kind: Literal["system"]
    system: KeyName
    system_kind: SystemKindName | None = None
    product: Text | None = Field(default=None, description="The database product, such as PostgreSQL.")
    owner: Text | None = None

    @model_validator(mode="after")
    def check_statement(self) -> Self:
        if self.system_kind is None and self.owner is None:
            raise ValueError("a system row needs system_kind or owner")
        if self.system_kind is None and self.product is not None:
            raise ValueError("a system row with product needs system_kind")
        return self

    @property
    def ref(self) -> SystemRef:
        return SystemRef(kind="system", system=self.system)


class DatasetRow(AtlasRecord):
    kind: Literal["dataset"]
    system: KeyName
    path: Names
    description: Text | None = None
    definition: Text | None = Field(default=None, description="The SQL that defines a view.")
    owner: Text | None = None

    @property
    def ref(self) -> DatasetRef:
        return DatasetRef(kind="dataset", system=self.system, path=self.path)


class FieldRow(AtlasRecord):
    kind: Literal["field"]
    system: KeyName
    path: Names
    field: Text
    data_type: Text | None = None
    nullable: bool | None = None
    default_value: Text | None = None
    description: Text | None = None

    @property
    def ref(self) -> FieldRef:
        return FieldRef(kind="field", system=self.system, path=self.path, field=self.field)


def fields_of(system: BareName, path: tuple[str, ...], names: Sequence[str]) -> tuple[FieldRef, ...]:
    return tuple(FieldRef(kind="field", system=system, path=path, field=name) for name in names)


class PrimaryKeyRow(AtlasRecord):
    kind: Literal["primary_key"]
    system: KeyName
    path: Names
    fields: Names

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        refuse_bad_key_fields(self.system, self.path, self.fields)
        return self


class ForeignKeyRow(AtlasRecord):
    kind: Literal["foreign_key"]
    system: KeyName
    path: Names
    fields: Names
    target_path: Names
    target_fields: Names
    name: Text | None = None

    @model_validator(mode="after")
    def check_sides(self) -> Self:
        if len(self.fields) != len(self.target_fields):
            raise ValueError("fields and target_fields must hold the same number of names")
        refuse_bad_key_fields(self.system, self.path, self.fields)
        refuse_bad_key_fields(self.system, self.target_path, self.target_fields)
        return self


class IndexRow(AtlasRecord):
    kind: Literal["index"]
    system: KeyName
    path: Names
    name: Text
    fields: Names
    unique: bool

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        refuse_bad_key_fields(self.system, self.path, self.fields)
        return self


class RoutineRow(AtlasRecord):
    kind: Literal["routine"]
    system: KeyName
    path: Names
    description: Text | None = None
    definition: Text | None = None

    @property
    def ref(self) -> ProcessRef:
        return ProcessRef(kind="process", home=SystemRef(kind="system", system=self.system), path=self.path)


class RowSystem(BaseModel):
    """Row system."""

    system: KeyName


@dataclass(frozen=True)
class RowsFile:
    """Rows file path."""

    document: str
    revision: str
    system: SystemRef


@dataclass(frozen=True)
class NumberedRow:
    line: int
    text: str
    row: AnyCatalogRow


@dataclass(frozen=True)
class RowStatement:
    statement: AnyStatement
    members: tuple[str, ...]
    """Members that show the statement."""


@dataclass(frozen=True)
class Definition:
    """View or routine source."""

    subject: DatasetRef | ProcessRef
    text: str


@dataclass(frozen=True)
class Imported:
    claims: tuple[Claim, ...]
    definitions: tuple[Definition, ...]


def system_of_rows(content: str) -> SystemRef | Refused:
    """First row system."""
    for line, text in enumerate(numbered_lines(content), start=1):
        if not text.strip():
            continue
        try:
            row = RowSystem.model_validate_json(text)
        except ValidationError as error:
            return Refused(tuple(f"line {line}: {problem}" for problem in validation_problems(error)))
        return SystemRef(kind="system", system=row.system)
    return Refused(("the file holds no rows",))


def path_segment(name: str) -> str:
    """A name as one safe path segment."""
    encoded = quote(name, safe=" ")
    return f"%2E{encoded[1:]}" if encoded.startswith(".") else encoded


def definitions_folder(system: SystemRef) -> str:
    return f"catalog/{system.system}/definitions"


def definition_document(system: SystemRef, subject: DatasetRef | ProcessRef) -> str:
    """Path without home."""
    names = "/".join(path_segment(name) for name in subject.path)
    return f"{definitions_folder(system)}/{subject.kind}/{names}.sql"


def identifying_members(row: AnyCatalogRow) -> tuple[str, ...]:
    """Members unique to row."""
    match row:
        case SystemRow():
            return ("kind", "system")
        case DatasetRow() | RoutineRow() | PrimaryKeyRow():
            return ("kind", "path")
        case FieldRow():
            return ("path", "field")
        case ForeignKeyRow():
            return ("path", "fields", "target_path", "target_fields")
        case IndexRow():
            return ("path", "name")
        case _:
            assert_never(row)


def once_per_file(row: AnyCatalogRow) -> str | None:
    """What a file states in one row at most, by name: its system, and the primary key and each index of a dataset."""
    match row:
        case SystemRow():
            return "the system row"
        case PrimaryKeyRow():
            return f"the primary key of {key_of(DatasetRef(kind='dataset', system=row.system, path=row.path))}"
        case IndexRow():
            return f"index {row.name!r} of {key_of(DatasetRef(kind='dataset', system=row.system, path=row.path))}"
        case DatasetRow() | FieldRow() | ForeignKeyRow() | RoutineRow():
            return None
        case _:
            assert_never(row)


def described(subject: NamedRef, description: str | None) -> tuple[RowStatement, ...]:
    if description is None:
        return ()
    return (RowStatement(Description(kind="description", subject=subject, text=description), ("description",)),)


def owned(subject: SystemRef | DatasetRef, owner: str | None) -> tuple[RowStatement, ...]:
    if owner is None:
        return ()
    return (RowStatement(Owner(kind="owner", subject=subject, text=owner), ("owner",)),)


def statements_of(row: AnyCatalogRow) -> tuple[RowStatement, ...]:
    match row:
        case SystemRow():
            kind = (
                ()
                if row.system_kind is None
                else (
                    RowStatement(
                        KindOfSystem(
                            kind="system_kind", subject=row.ref, system_kind=row.system_kind, product=row.product
                        ),
                        ("system_kind",) if row.product is None else ("system_kind", "product"),
                    ),
                )
            )
            return (*kind, *owned(row.ref, row.owner))
        case DatasetRow():
            return (
                RowStatement(DatasetDeclaration(kind="dataset", ref=row.ref), ()),
                *described(row.ref, row.description),
                *owned(row.ref, row.owner),
            )
        case FieldRow():
            return (
                RowStatement(
                    FieldDeclaration(
                        kind="field",
                        ref=row.ref,
                        data_type=row.data_type,
                        nullable=row.nullable,
                        default_value=row.default_value,
                    ),
                    tuple(
                        member
                        for member, value in (
                            ("data_type", row.data_type),
                            ("nullable", row.nullable),
                            ("default_value", row.default_value),
                        )
                        if value is not None
                    ),
                ),
                *described(row.ref, row.description),
            )
        case PrimaryKeyRow():
            return (
                RowStatement(
                    PrimaryKey(kind="primary_key", fields=fields_of(row.system, row.path, row.fields)), ("fields",)
                ),
            )
        case ForeignKeyRow():
            foreign_key = ForeignKey(
                kind="foreign_key",
                fields=fields_of(row.system, row.path, row.fields),
                references=fields_of(row.system, row.target_path, row.target_fields),
                name=row.name,
            )
            return (RowStatement(foreign_key, () if row.name is None else ("name",)),)
        case IndexRow():
            index = DatasetIndex(
                kind="index", fields=fields_of(row.system, row.path, row.fields), name=row.name, unique=row.unique
            )
            return (RowStatement(index, ("fields", "unique")),)
        case RoutineRow():
            return (
                RowStatement(ProcessDeclaration(kind="process", ref=row.ref), ()),
                *described(row.ref, row.description),
            )
        case _:
            assert_never(row)


def definition_of(row: AnyCatalogRow) -> Definition | None:
    match row:
        case DatasetRow() | RoutineRow():
            return None if row.definition is None else Definition(row.ref, row.definition)
        case SystemRow() | FieldRow() | PrimaryKeyRow() | ForeignKeyRow() | IndexRow():
            return None
        case _:
            assert_never(row)


def member_spans(text: str) -> dict[str, tuple[int, int]]:
    """Top-level member spans."""

    def next_token(position: int) -> int:
        return len(text) - len(text[position:].lstrip())

    decoder = json.JSONDecoder()
    spans: dict[str, tuple[int, int]] = {}
    position = next_token(0) + 1
    while True:
        position = next_token(position)
        if text[position] == "}":
            return spans
        key, key_end = decoder.raw_decode(text, position)
        value_end = decoder.raw_decode(text, next_token(next_token(key_end) + 1))[1]
        spans[key] = (position, value_end)
        position = next_token(value_end)
        if text[position] == ",":
            position += 1


def quote_of(text: str, members: tuple[str, ...]) -> str:
    spans = member_spans(text)
    cited = [spans[member] for member in members]
    return text[min(span[0] for span in cited) : max(span[1] for span in cited)]


def import_rows(
    rows: Sequence[NumberedRow], file: RowsFile, declared: AbstractSet[str], producer: Script, recorded: AwareDatetime
) -> Imported | Refused:
    """Rows to claims."""
    system = key_of(file.system)
    problems = [] if system in declared else [f"{system} is not declared"]
    problems.extend(
        f"line {numbered.line}: system {numbered.row.system} is not {system}, the system of this file"
        for numbered in rows
        if numbered.row.system != file.system.system
    )
    statements = [
        (numbered, statements_of(numbered.row)) for numbered in rows if numbered.row.system == file.system.system
    ]
    once: dict[str, int] = {}
    for numbered, _ in statements:
        stated = once_per_file(numbered.row)
        if stated is None:
            continue
        if stated in once:
            problems.append(f"line {numbered.line}: {stated} is also on line {once[stated]}")
        else:
            once[stated] = numbered.line
    first_lines: dict[str, int] = {}
    for numbered, row_statements in statements:
        for row_statement in row_statements:
            ref = declared_by(row_statement.statement)
            if ref is None:
                continue
            key = key_of(ref)
            if key in first_lines:
                problems.append(f"line {numbered.line}: {key} is also declared on line {first_lines[key]}")
            else:
                first_lines[key] = numbered.line
    containers = {
        key_of(ref)
        for _, row_statements in statements
        for row_statement in row_statements
        for ref in declared_with(row_statement.statement)
    }
    known = declared | first_lines.keys() | containers | {system}
    problems.extend(
        f"line {numbered.line}: {key} is not declared"
        for numbered, row_statements in statements
        for key in undeclared((row_statement.statement for row_statement in row_statements), known)
    )
    if problems:
        return Refused(tuple(problems))
    return Imported(
        claims=with_path_containers(
            (
                Claim.record(
                    row_statement.statement,
                    Passage(
                        kind="passage",
                        document=file.document,
                        revision=file.revision,
                        first_line=numbered.line,
                        last_line=numbered.line,
                        quote=quote_of(numbered.text, (*identifying_members(numbered.row), *row_statement.members)),
                    ),
                    producer,
                    recorded,
                )
                for numbered, row_statements in statements
                for row_statement in row_statements
            ),
            declared,
        ),
        definitions=tuple(definition for numbered in rows if (definition := definition_of(numbered.row)) is not None),
    )


def parse_catalog(
    content: str, file: RowsFile, declared: AbstractSet[str], producer: Script, recorded: AwareDatetime
) -> Imported | Refused:
    """Parse a rows file."""
    adapter = TypeAdapter[AnyCatalogRow](CatalogRow)
    rows: list[NumberedRow] = []
    problems: list[str] = []
    for line, text in enumerate(numbered_lines(content), start=1):
        if not text.strip():
            continue
        try:
            rows.append(NumberedRow(line, text, adapter.validate_json(text)))
        except ValidationError as error:
            problems.extend(f"line {line}: {problem}" for problem in validation_problems(error))
    if problems:
        return Refused(tuple(problems))
    return import_rows(rows, file, declared, producer, recorded)
