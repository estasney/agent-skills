"""One line of text per statement, so that a lookup spends few tokens."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import assert_never

from agent_skills_mcp.atlas.claims import Claim, Passage, Report
from agent_skills_mcp.atlas.index import DescribedDataset, Found, QueryResult, SqlValue, TableColumns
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


def claim_line(claim: Claim, state: str) -> str:
    return cited_line(claim, state, cite(claim))


def cited_line(claim: Claim, state: str, citation: str) -> str:
    return f"{claim.id} {state}: {describe(claim.statement)} | {citation}"


@dataclass(frozen=True)
class RenderedClaims:
    """
    `lines` holds one line per claim, in the order given. `revisions` holds one line per document whose revision
    the claim lines leave out.
    """

    lines: tuple[str, ...]
    revisions: tuple[str, ...]


def render_claims(found: Sequence[Found]) -> RenderedClaims:
    """
    Claim lines that cite a passage by document and lines, with each document's revision printed once after them.
    A document that the claims cite at two or more revisions keeps the revision on each of its lines.
    """
    revisions: defaultdict[str, set[str]] = defaultdict(set)
    for item in found:
        match item.claim.evidence:
            case Passage(document=document, revision=revision):
                revisions[document].add(revision)
            case Report():
                pass
            case _:
                assert_never(item.claim.evidence)
    once = {document: next(iter(cited)) for document, cited in revisions.items() if len(cited) == 1}

    def short_cite(claim: Claim) -> str:
        match claim.evidence:
            case Passage() as passage if passage.document in once:
                return f"{passage.document}#L{passage.first_line}-L{passage.last_line}"
            case Passage() | Report():
                return cite(claim)
            case _:
                assert_never(claim.evidence)

    return RenderedClaims(
        lines=tuple(cited_line(item.claim, item.state, short_cite(item.claim)) for item in found),
        revisions=tuple(f"revision {document}@{revision}" for document, revision in sorted(once.items())),
    )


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


def schema_lines(tables: list[TableColumns]) -> tuple[str, ...]:
    return tuple(f"{table.table}: {', '.join(table.columns)}" for table in tables)
