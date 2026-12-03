"""Catalog rows become claims. Format: docs/data-atlas/model.md, section 11.2.1."""

import json
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Annotated, Literal, Self, assert_never
from urllib.parse import quote

from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter, ValidationError, model_validator

from agent_skills_mcp.atlas.base import AtlasRecord, Names, ParsedBareName, Text
from agent_skills_mcp.atlas.boundary import Refused, validation_problems
from agent_skills_mcp.atlas.claims import Claim, Passage, Script
from agent_skills_mcp.atlas.refs import DatasetRef, FieldRef, ProcessRef, Ref, SystemRef, key_of
from agent_skills_mcp.atlas.statements import (
    AnyStatement,
    Cardinality,
    DatasetDeclaration,
    Description,
    FieldDeclaration,
    ProcessDeclaration,
    Relationship,
    declared_by,
    undeclared,
)
from agent_skills_mcp.atlas.units import numbered_lines

type AnyCatalogRow = DatasetRow | FieldRow | ForeignKeyRow | RoutineRow
type CatalogRow = Annotated[AnyCatalogRow, Field(discriminator="kind")]


class DatasetRow(AtlasRecord):
    kind: Literal["dataset"]
    system: ParsedBareName
    path: Names
    description: Text | None = None
    definition: Text | None = Field(default=None, description="The SQL that defines a view.")

    @property
    def ref(self) -> DatasetRef:
        return DatasetRef(kind="dataset", system=self.system, path=self.path)


class FieldRow(AtlasRecord):
    kind: Literal["field"]
    system: ParsedBareName
    path: Names
    field: Text
    data_type: Text | None = None
    description: Text | None = None

    @property
    def ref(self) -> FieldRef:
        return FieldRef(kind="field", system=self.system, path=self.path, field=self.field)


class ForeignKeyRow(AtlasRecord):
    kind: Literal["foreign_key"]
    system: ParsedBareName
    path: Names
    fields: Names
    target_path: Names
    target_fields: Names

    @model_validator(mode="after")
    def check_sides(self) -> Self:
        if len(self.fields) != len(self.target_fields):
            raise ValueError("fields and target_fields must hold the same number of names")
        return self


class RoutineRow(AtlasRecord):
    kind: Literal["routine"]
    system: ParsedBareName
    path: Names
    description: Text | None = None
    definition: Text | None = None

    @property
    def ref(self) -> ProcessRef:
        return ProcessRef(kind="process", home=SystemRef(kind="system", system=self.system), path=self.path)


class RowSystem(BaseModel):
    """The row member naming its system."""

    system: ParsedBareName


@dataclass(frozen=True)
class RowsFile:
    """Where the rows file is kept. The caller computes the revision."""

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
    """View or routine source, kept as a file for extraction. `key_of(subject)` names the file."""

    subject: DatasetRef | ProcessRef
    text: str


@dataclass(frozen=True)
class Imported:
    claims: tuple[Claim, ...]
    definitions: tuple[Definition, ...]


def system_of_rows(content: str) -> SystemRef | Refused:
    """The system of the first row."""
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
    """Routine paths leave the home out."""
    names = "/".join(path_segment(name) for name in subject.path)
    return f"{definitions_folder(system)}/{subject.kind}/{names}.sql"


def identifying_members(row: AnyCatalogRow) -> tuple[str, ...]:
    """Members that make a quote unique to the row."""
    match row:
        case DatasetRow() | RoutineRow():
            return ("kind", "path")
        case FieldRow():
            return ("path", "field")
        case ForeignKeyRow():
            return ("path", "fields", "target_path", "target_fields")
        case _:
            assert_never(row)


def described(subject: Ref, description: str | None) -> tuple[RowStatement, ...]:
    if description is None:
        return ()
    return (RowStatement(Description(kind="description", subject=subject, text=description), ("description",)),)


def statements_of(row: AnyCatalogRow) -> tuple[RowStatement, ...]:
    match row:
        case DatasetRow():
            return (
                RowStatement(DatasetDeclaration(kind="dataset", ref=row.ref), ()),
                *described(row.ref, row.description),
            )
        case FieldRow():
            return (
                RowStatement(
                    FieldDeclaration(kind="field", ref=row.ref, data_type=row.data_type),
                    () if row.data_type is None else ("data_type",),
                ),
                *described(row.ref, row.description),
            )
        case ForeignKeyRow():
            # A foreign key is many_to_one: the catalog does not say whether the referencing columns are unique.
            relationship = Relationship(
                kind="relationship",
                left=tuple(FieldRef(kind="field", system=row.system, path=row.path, field=name) for name in row.fields),
                right=tuple(
                    FieldRef(kind="field", system=row.system, path=row.target_path, field=name)
                    for name in row.target_fields
                ),
                cardinality=Cardinality.many_to_one,
            )
            return (RowStatement(relationship, ()),)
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
        case FieldRow() | ForeignKeyRow():
            return None
        case _:
            assert_never(row)


def member_spans(text: str) -> dict[str, tuple[int, int]]:
    """Start and end of each top-level member in the JSON text."""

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
    """`declared` must hold the file's system."""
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
    known = declared | first_lines.keys() | {system}
    problems.extend(
        f"line {numbered.line}: {key} is not declared"
        for numbered, row_statements in statements
        for key in undeclared((row_statement.statement for row_statement in row_statements), known)
    )
    if problems:
        return Refused(tuple(problems))
    return Imported(
        claims=tuple(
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
