"""One line of text per statement, so that a lookup spends few tokens."""

from collections.abc import Sequence
from typing import assert_never

from agent_skills_mcp.atlas.claims import Claim, Passage, Report
from agent_skills_mcp.atlas.index import DescribedDataset, QueryResult, SqlValue
from agent_skills_mcp.atlas.orm import TableDescription
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import (
    Access,
    AnyStatement,
    CodebaseDeclaration,
    ConceptDeclaration,
    ConceptRelation,
    DatasetDeclaration,
    Derivation,
    Description,
    FieldDeclaration,
    Formula,
    Gap,
    Meaning,
    Name,
    ProcessDeclaration,
    Relationship,
    RuleDeclaration,
    RuleScope,
    SystemDeclaration,
)


def one_line(text: str) -> str:
    return " ".join(text.split())


def describe(statement: AnyStatement) -> str:
    """Free text such as an expression can span lines, so its whitespace is joined into single spaces."""
    return one_line(statement_text(statement))


def statement_text(statement: AnyStatement) -> str:
    match statement:
        case SystemDeclaration() | CodebaseDeclaration() | DatasetDeclaration() | ProcessDeclaration():
            return f"declared {key_of(statement.ref)}"
        case FieldDeclaration():
            data_type = "" if statement.data_type is None else f" ({statement.data_type})"
            return f"declared {key_of(statement.ref)}{data_type}"
        case ConceptDeclaration():
            return f"declared {key_of(statement.ref)}: {statement.definition}"
        case RuleDeclaration():
            expression = "" if statement.expression is None else f" [{statement.expression}]"
            return f"declared {key_of(statement.ref)}: {statement.description}{expression}"
        case Name():
            return f"{key_of(statement.subject)} is named {statement.name!r}"
        case Description():
            return f"{key_of(statement.subject)}: {statement.text}"
        case Derivation():
            process = "" if statement.process is None else f" by {key_of(statement.process)}"
            expression = "" if statement.expression is None else f" [{statement.expression}]"
            source = key_of(statement.source)
            return f"{key_of(statement.target)} <- {source} ({statement.transformation.value}){process}{expression}"
        case Access():
            verb = "reads" if statement.mode == "read" else "writes"
            return f"{key_of(statement.process)} {verb} {key_of(statement.asset)}"
        case Meaning():
            restriction = "" if statement.restriction is None else f" where {statement.restriction}"
            return f"{key_of(statement.asset)} stores {key_of(statement.concept)} ({statement.match}){restriction}"
        case ConceptRelation():
            return f"{key_of(statement.subject)} {statement.relation} {key_of(statement.other)}"
        case Relationship():
            pairs = " and ".join(
                f"{key_of(left)} = {key_of(right)}" for left, right in zip(statement.left, statement.right, strict=True)
            )
            return f"join {pairs} ({statement.cardinality})"
        case RuleScope():
            having = "" if statement.having_field is None else f" having field {statement.having_field!r}"
            return f"{key_of(statement.rule)} {statement.status} on {key_of(statement.scope)}{having}"
        case Formula():
            inputs = ", ".join(key_of(field) for field in statement.inputs)
            return f"{key_of(statement.concept)} = {statement.expression} over {inputs}"
        case Gap():
            return f"{key_of(statement.subject)} has no known {statement.missing} ({statement.cause})"
        case _:
            assert_never(statement)


def cite(claim: Claim) -> str:
    match claim.evidence:
        case Passage() as passage:
            return f"{passage.document}@{passage.revision}#L{passage.first_line}-L{passage.last_line}"
        case Report() as report:
            return f"reported by {one_line(report.origin)}"
        case _:
            assert_never(claim.evidence)


def labelled(key: str, data_types: tuple[str, ...], names: tuple[str, ...], descriptions: tuple[str, ...]) -> str:
    typed = f" type {', '.join(one_line(data_type) for data_type in data_types)}" if data_types else ""
    named = f" named {', '.join(repr(one_line(name)) for name in names)}" if names else ""
    described = "".join(f" | {one_line(text)}" for text in descriptions)
    return f"{key}{typed}{named}{described}"


def bracketed(expression: str | None) -> str:
    return "" if expression is None else f" [{one_line(expression)}]"


def dataset_lines(dataset: DescribedDataset) -> tuple[str, ...]:
    """
    The dataset on the first line, then one line for each process that writes it, each source of the whole
    dataset and each rule in force, then one line per field, so that a claim can cite the lines of one thing.
    """
    return (
        labelled(dataset.key, (), dataset.names, dataset.descriptions),
        *(f"written by {process}" for process in dataset.writers),
        *(
            f"derived from {source.source} ({source.transformation.value}){bracketed(source.expression)}"
            for source in dataset.sources
        ),
        *(f"rule {rule.rule} {rule.status}{bracketed(rule.expression)}" for rule in dataset.rules),
        *(labelled(field.key, field.data_types, field.names, field.descriptions) for field in dataset.fields),
    )


def sql_value(value: SqlValue) -> str:
    match value:
        case None:
            return "null"
        case str():
            return one_line(value)
        case int() | float():
            return str(value)
        case bytes():
            return f"x'{value.hex()}'"
        case _:
            assert_never(value)


def query_lines(result: QueryResult) -> tuple[str, ...]:
    """A header line, then one line per row. A last line says when rows were left out."""
    more = (f"(only the first {len(result.rows)} rows)",) if result.truncated else ()
    return (
        " | ".join(result.columns),
        *(" | ".join(sql_value(value) for value in row) for row in result.rows),
        *more,
    )


def schema_lines(tables: Sequence[TableDescription]) -> tuple[str, ...]:
    """Per table a line with its columns, then indented lines with the table's comment and each column's comment."""
    return tuple(
        line
        for table in tables
        for line in (
            f"{table.name}: {', '.join(column.name for column in table.columns)}",
            *(() if table.comment is None else (f"  {one_line(table.comment)}",)),
            *(f"  {column.name}: {one_line(column.comment)}" for column in table.columns if column.comment is not None),
        )
    )
