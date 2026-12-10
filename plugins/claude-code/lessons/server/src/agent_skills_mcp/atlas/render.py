from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from typing import assert_never

from agent_skills_mcp.atlas.agent_sql import QueryResult, SqlValue, TableDescription
from agent_skills_mcp.atlas.claims import Claim, Inference, Passage, Report
from agent_skills_mcp.atlas.datasets import DescribedDataset
from agent_skills_mcp.atlas.inference import TraceStop
from agent_skills_mcp.atlas.refs import FieldRef, key_of
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    AnyStatement,
    Authority,
    CategoryDeclaration,
    ClassificationAssignment,
    ClassificationDeclaration,
    CodebaseDeclaration,
    ConceptCategory,
    ConceptDeclaration,
    ConceptGlossary,
    ConceptRelation,
    DatasetDeclaration,
    DatasetIndex,
    Derivation,
    Description,
    FieldDeclaration,
    ForeignKey,
    Formula,
    Gap,
    GlossaryDeclaration,
    KindOfSystem,
    Meaning,
    Name,
    NamespaceDeclaration,
    OpenDeclaration,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PartDeclaration,
    PersonDeclaration,
    PersonRole,
    PrimaryKey,
    ProcessDeclaration,
    Relationship,
    RuleDeclaration,
    RuleScope,
    SameAs,
    SystemDeclaration,
    Usage,
)


def one_line(text: str) -> str:
    return " ".join(text.split())


def counted(count: int, noun: str, plural: str | None = None) -> str:
    """
    The count and the noun in the form that the count takes: the noun for one, else its plural. The plural is the
    noun with `s` unless `plural` gives another form.
    """
    if count == 1:
        return f"{count} {noun}"
    return f"{count} {f'{noun}s' if plural is None else plural}"


def key_list(fields: Sequence[FieldRef]) -> str:
    """The dataset of the fields, then their names in order."""
    return f"{key_of(fields[0].container)} ({', '.join(field.field for field in fields)})"


def describe(statement: AnyStatement) -> str:
    """Collapse whitespace."""
    match statement:
        case SystemDeclaration() | CodebaseDeclaration():
            named = "" if statement.name is None else f" named {statement.name!r}"
            text = f"declared {key_of(statement.ref)}{named}"
        case NamespaceDeclaration() | DatasetDeclaration() | ProcessDeclaration():
            text = f"declared {key_of(statement.ref)}"
        case FieldDeclaration():
            facts = [
                *(() if statement.data_type is None else (statement.data_type,)),
                *(() if statement.nullable is None else ("null" if statement.nullable else "not null",)),
                *(() if statement.default_value is None else (f"default {statement.default_value}",)),
            ]
            text = f"declared {key_of(statement.ref)}{f' ({", ".join(facts)})' if facts else ''}"
        case ConceptDeclaration():
            named = "" if statement.name is None else f" named {statement.name!r}"
            definition = "definition not known" if statement.definition is None else statement.definition
            text = f"declared {key_of(statement.ref)}{named}: {definition}"
        case RuleDeclaration():
            named = "" if statement.name is None else f" named {statement.name!r}"
            expression = "" if statement.expression is None else f" [{statement.expression}]"
            text = f"declared {key_of(statement.ref)}{named}: {statement.description}{expression}"
        case GlossaryDeclaration():
            text = f"declared {key_of(statement.ref)} named {statement.name!r}"
        case CategoryDeclaration():
            parent = "" if statement.parent is None else f" in {key_of(statement.parent)}"
            text = f"declared {key_of(statement.ref)} named {statement.name!r}{parent}"
        case ClassificationDeclaration():
            text = f"declared {key_of(statement.ref)} named {statement.name!r}: {statement.description}"
        case PersonDeclaration():
            text = f"declared {key_of(statement.ref)} named {statement.name!r}"
        case PartDeclaration():
            prefixes = ", ".join(repr(prefix) for prefix in statement.prefixes)
            text = f"declared {key_of(statement.ref)} over {prefixes}"
        case OpenDeclaration():
            home = "" if statement.home is None else f" in {key_of(statement.home)}"
            text = f"declared {key_of(statement.ref)} named {statement.name!r}{home}"
        case PersonRole():
            text = f"{key_of(statement.subject)} has the role {statement.role!r}"
        case Authority():
            text = f"{key_of(statement.subject)} is {statement.authority}"
        case Name():
            text = f"{key_of(statement.subject)} is named {statement.name!r}"
        case Description():
            text = f"{key_of(statement.subject)}: {statement.text}"
        case Derivation():
            process = "" if statement.process is None else f" by {key_of(statement.process)}"
            expression = "" if statement.expression is None else f" [{statement.expression}]"
            source = key_of(statement.source)
            text = f"{key_of(statement.target)} <- {source} ({statement.transformation.value}){process}{expression}"
        case Access():
            verb = "reads" if statement.mode == "read" else "writes"
            text = f"{key_of(statement.process)} {verb} {key_of(statement.asset)}"
        case Meaning():
            restriction = "" if statement.restriction is None else f" where {statement.restriction}"
            text = f"{key_of(statement.asset)} stores {key_of(statement.concept)} ({statement.match}){restriction}"
        case ConceptRelation():
            text = f"{key_of(statement.subject)} {statement.relation.value} {key_of(statement.other)}"
        case ConceptGlossary():
            text = f"{key_of(statement.concept)} is in {key_of(statement.glossary)}"
        case ConceptCategory():
            text = f"{key_of(statement.concept)} is in {key_of(statement.category)}"
        case Abbreviation():
            text = f"{key_of(statement.concept)} is abbreviated {statement.text!r}"
        case Usage():
            text = f"{key_of(statement.concept)} usage: {statement.text}"
        case KindOfSystem():
            product = "" if statement.product is None else f" ({statement.product!r})"
            text = f"{key_of(statement.subject)} is a {statement.system_kind.value}{product}"
        case Owner():
            text = f"{key_of(statement.subject)} is owned by {statement.text!r}"
        case PrimaryKey():
            text = f"primary key of {key_list(statement.fields)}"
        case ForeignKey():
            name = "" if statement.name is None else f" named {statement.name!r}"
            text = f"foreign key {key_list(statement.fields)} references {key_list(statement.references)}{name}"
        case DatasetIndex():
            unique = "unique index" if statement.unique else "index"
            text = f"{unique} {statement.name!r} on {key_list(statement.fields)}"
        case ClassificationAssignment():
            propagates = ", propagates" if statement.propagate else ""
            text = f"{key_of(statement.target)} is classified {key_of(statement.classification)}{propagates}"
        case Relationship():
            pairs = " and ".join(
                f"{key_of(left)} = {key_of(right)}" for left, right in zip(statement.left, statement.right, strict=True)
            )
            text = f"join {pairs} ({statement.cardinality})"
        case RuleScope():
            having = "" if statement.having_field is None else f" having field {statement.having_field!r}"
            text = f"{key_of(statement.rule)} {statement.status} on {key_of(statement.scope)}{having}"
        case Formula():
            inputs = ", ".join(key_of(ref) for ref in statement.inputs)
            text = f"{key_of(statement.concept)} = {statement.expression} over {inputs}"
        case Gap():
            text = f"{key_of(statement.subject)} has no known {statement.missing} ({statement.cause.value})"
        case OpenFieldValue():
            text = f"{key_of(statement.element)} {statement.field_name}: {statement.value}"
        case OpenRelation():
            described = "" if statement.description is None else f": {statement.description}"
            text = f"{key_of(statement.subject)} {statement.relation} {key_of(statement.other)}{described}"
        case SameAs():
            text = f"{key_of(statement.merged)} is the same as {key_of(statement.kept)}"
        case _:
            assert_never(statement)
    return one_line(text)


def cite(claim: Claim) -> str:
    match claim.evidence:
        case Passage() as passage:
            return f"{passage.document}@{passage.revision}#L{passage.first_line}-L{passage.last_line}"
        case Report() as report:
            return f"reported by {one_line(report.origin)}"
        case Inference(method=method, rests_on=rests_on):
            return f"inferred by {method.value} from {', '.join(rests_on)}"
        case _:
            assert_never(claim.evidence)


def labelled(key: str, data_types: tuple[str, ...], names: tuple[str, ...], descriptions: tuple[str, ...]) -> str:
    typed = f" type {', '.join(one_line(data_type) for data_type in data_types)}" if data_types else ""
    named = f" named {', '.join(repr(one_line(name)) for name in names)}" if names else ""
    described = "".join(f" | {one_line(text)}" for text in descriptions)
    return f"{key}{typed}{named}{described}"


def stops_text(stops: Sequence[TraceStop], own_tasks: AbstractSet[str]) -> str:
    """
    The datasets where a trace stops, comma separated, each with the declared fields that no derivation gives when
    a derivation gives some of its fields, and the mark `has its own task` when it is among `own_tasks`.
    """

    def stop_text(stop: TraceStop) -> str:
        notes = [
            *([f"no derivation gives {', '.join(stop.underived)}"] if stop.underived else []),
            *(["has its own task"] if stop.dataset in own_tasks else []),
        ]
        return f"{stop.dataset} ({'; '.join(notes)})" if notes else stop.dataset

    return ", ".join(map(stop_text, stops))


def bracketed(expression: str | None) -> str:
    return "" if expression is None else f" [{one_line(expression)}]"


def dataset_lines(dataset: DescribedDataset) -> tuple[str, ...]:
    """One line per thing."""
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


def field_lines(dataset: DescribedDataset, lines: Sequence[str], first_line: int) -> dict[int, str]:
    """
    By line number, the key of the field of the dataset that each of `lines` renders, the first of them at
    `first_line`. `dataset_lines` starts the line of a field with its key, then a space or the end of the line, so
    a line that starts so renders that field, whatever types, names and descriptions follow. Where the keys of two
    fields start one line, the longer key is the field of the line.
    """
    keys = sorted((field.key for field in dataset.fields), key=len, reverse=True)
    rendered: dict[int, str] = {}
    for number, line in enumerate(lines, start=first_line):
        key = next((key for key in keys if line == key or line.startswith(f"{key} ")), None)
        if key is not None:
            rendered[number] = key
    return rendered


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
    """Header, rows, cut note."""
    more = (f"(only the first {len(result.rows)} rows)",) if result.truncated else ()
    return (
        " | ".join(result.columns),
        *(" | ".join(sql_value(value) for value in row) for row in result.rows),
        *more,
    )


def schema_lines(tables: Sequence[TableDescription]) -> tuple[str, ...]:
    """Table, then comments."""
    return tuple(
        line
        for table in tables
        for line in (
            f"{table.name}: {', '.join(column.name for column in table.columns)}",
            *(() if table.comment is None else (f"  {one_line(table.comment)}",)),
            *(f"  {column.name}: {one_line(column.comment)}" for column in table.columns if column.comment is not None),
        )
    )
