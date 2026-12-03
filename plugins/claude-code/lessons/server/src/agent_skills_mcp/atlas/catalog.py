"""
The catalog import: the metadata that a database reports about itself becomes claims, with no model in the path.

Rows file
---------
JSON Lines: one JSON object per line. Only a line feed ends a line, as for every document of the atlas. Blank lines
are skipped, and line numbers count every line of the file.
One file holds the catalog of one system, which the atlas already declares. Each row names that `system` by its
bare name, without 'system:'. `kind` selects the row type. `path` is the list of names that lead from the system
to a dataset or routine, as the catalog spells them, at any depth: for example database, schema and table.

- `dataset`: a table or a view. `system`, `path`. Optional: `description` (the comment), `definition` (the SQL that
  defines a view).
- `field`: a column. `system`, `path` (of its dataset), `field`. Optional: `data_type` (as the catalog reports it),
  `description` (the comment).
- `foreign_key`: one constraint. `system`, `path` and `fields` of the referencing dataset, `target_path` and
  `target_fields` of the referenced dataset. List the columns of both sides in the order of the key.
- `routine`: a stored procedure or function. `system`, `path`. Optional: `description`, `definition` (its source).

Leave out an optional value or give null. Empty text is refused, so an export query turns an empty comment into
null. A key outside this list is refused. A row may mention a dataset that another line of the same file declares.
One bad row refuses the whole file.

The file is kept in the atlas. Each claim cites its row as a passage. The quote copies the members that identify
the row and those that show the statement, never a definition. A later export of the system is a new revision of the same document,
so the claims of the old revision become stale.
"""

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
    """The member of a catalog row that names its system. The full parse of the row happens in the catalog import."""

    system: ParsedBareName


@dataclass(frozen=True)
class RowsFile:
    """Where the caller keeps the rows file in the atlas. The caller computes the revision from the content."""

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
    """The members of the row that show the statement, beside the members that identify the row."""


@dataclass(frozen=True)
class Definition:
    """
    The source text of a view or a routine. No statement type holds it, so the import hands it to the caller,
    which keeps it as a file for an extraction task. `key_of(subject)` is unique and stable, so it can name the file.
    """

    subject: DatasetRef | ProcessRef
    text: str


@dataclass(frozen=True)
class Imported:
    claims: tuple[Claim, ...]
    definitions: tuple[Definition, ...]


def system_of_rows(content: str) -> SystemRef | Refused:
    """The system that the first row names. The import refuses a later row that names another one."""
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
    """A name as one path segment: percent-encoded, and never `.`, `..` or a hidden file."""
    encoded = quote(name, safe=" ")
    return f"%2E{encoded[1:]}" if encoded.startswith(".") else encoded


def definitions_folder(system: SystemRef) -> str:
    return f"catalog/{system.system}/definitions"


def definition_document(system: SystemRef, subject: DatasetRef | ProcessRef) -> str:
    """The catalog names a routine inside its system, so the path of a definition leaves the home out."""
    names = "/".join(path_segment(name) for name in subject.path)
    return f"{definitions_folder(system)}/{subject.kind}/{names}.sql"


def identifying_members(row: AnyCatalogRow) -> tuple[str, ...]:
    """
    The members that tell the row apart from every other row of the file, so that a quote of them occurs only in
    this row. A field's name alone, such as `id`, occurs in many rows.
    """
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
            # Each referencing record matches at most one referenced record. The catalog does not say whether the
            # referencing columns are unique, so the import does not state one_to_one.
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
    """Where each top-level member of a JSON object starts and ends in its text. The text must hold valid JSON."""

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
    """`declared` holds the key of each thing that the atlas declares. The system of the file must be among them."""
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
    """For the content of a rows file. The module docstring describes its format."""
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
