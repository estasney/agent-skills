"""
Inference. The exact inference states the joins that the names of fields and the primary keys of their system
show: it reads claims in force and states claims, never reads a file and never asks a model, so one set of claims
gives one result. The reasoned inference takes what an agent infers from the claims about a dataset: each
statement rests on claims in force.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated

from pydantic import AwareDatetime, Field

from agent_skills_mcp.atlas.base import AtlasRecord, ParsedClaimId, Text, name_form
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Found,
    Inference,
    InferenceMethod,
    InferenceMethodName,
    Producer,
    State,
)
from agent_skills_mcp.atlas.refs import FieldRef, key_of
from agent_skills_mcp.atlas.statements import (
    Access,
    Cardinality,
    Derivation,
    Description,
    FieldDeclaration,
    ForeignKey,
    Gap,
    Meaning,
    Name,
    OpenRelation,
    PrimaryKey,
    Relationship,
)
from agent_skills_mcp.atlas.submission import Checked, Problem, dataset_of


class TypeFamily(StrEnum):
    """Data types whose values can equal each other."""

    number = "number"
    text = "text"
    uuid = "uuid"
    time = "time"
    boolean = "boolean"
    binary = "binary"


def type_family(data_type: str) -> TypeFamily | None:
    """
    The family of a data type as a system reports it, by its first word without its size, such as `varchar` of
    `varchar(20)` or `double` of `double precision`. None: a type that this code does not know.
    """
    words = data_type.split("(", 1)[0].casefold().split()
    if not words:
        return None
    match words[0]:
        case (
            "int"
            | "integer"
            | "bigint"
            | "smallint"
            | "tinyint"
            | "mediumint"
            | "int2"
            | "int4"
            | "int8"
            | "serial"
            | "bigserial"
            | "smallserial"
            | "numeric"
            | "decimal"
            | "number"
            | "float"
            | "float4"
            | "float8"
            | "double"
            | "real"
            | "money"
            | "long"
            | "short"
        ):
            return TypeFamily.number
        case (
            "char"
            | "character"
            | "varchar"
            | "varchar2"
            | "nchar"
            | "nvarchar"
            | "nvarchar2"
            | "text"
            | "ntext"
            | "string"
            | "clob"
            | "nclob"
            | "citext"
        ):
            return TypeFamily.text
        case "uuid" | "uniqueidentifier" | "guid":
            return TypeFamily.uuid
        case "date" | "time" | "timetz" | "timestamp" | "timestamptz" | "datetime" | "datetime2" | "smalldatetime":
            return TypeFamily.time
        case "bool" | "boolean" | "bit":
            return TypeFamily.boolean
        case "binary" | "varbinary" | "bytea" | "blob" | "raw":
            return TypeFamily.binary
        case _:
            return None


def name_words(field: FieldRef) -> tuple[str, ...]:
    """The words of the key form of the field's name."""
    return tuple(name_form(field.field).split("_"))


@dataclass(frozen=True)
class KeyNameFacts:
    """The claims in force that the exact inference reads."""

    declarations: Sequence[Found]
    """Field declarations."""
    primary_keys: Sequence[Found]
    joins: Sequence[Found]
    """Relationships and foreign keys."""


@dataclass(frozen=True)
class KeyTarget:
    """The single field of a primary key, with the claim that states the key."""

    field: FieldRef
    key: Claim


def earliest_declarations(declarations: Iterable[Found]) -> dict[str, Claim]:
    """For each field, the earliest declaration that gives a data type, else the earliest one."""
    chosen: dict[str, Claim] = {}
    for found in sorted(declarations, key=lambda found: (found.claim.recorded, found.claim.id)):
        match found.claim.statement:
            case FieldDeclaration(ref=ref, data_type=data_type):
                key = key_of(ref)
                held = chosen.get(key)
                if held is None or (data_type is not None and data_type_of(held) is None):
                    chosen[key] = found.claim
            case _:
                pass
    return chosen


def key_targets(primary_keys: Iterable[Found]) -> list[KeyTarget]:
    """The single-field primary keys, each field once, by the earliest claim that states it."""
    targets: dict[str, KeyTarget] = {}
    for found in sorted(primary_keys, key=lambda found: (found.claim.recorded, found.claim.id)):
        match found.claim.statement:
            case PrimaryKey(fields=(single,)):
                targets.setdefault(key_of(single), KeyTarget(single, found.claim))
            case _:
                pass
    return [targets[key] for key in sorted(targets)]


def stated_pairs(joins: Iterable[Found]) -> frozenset[frozenset[str]]:
    """The field pairs of the single-pair joins and foreign keys that a source states, not an inference."""
    pairs: set[frozenset[str]] = set()
    for found in joins:
        if isinstance(found.claim.evidence, Inference):
            continue
        match found.claim.statement:
            case Relationship(left=(left,), right=(right,)) | ForeignKey(fields=(left,), references=(right,)):
                pairs.add(frozenset({key_of(left), key_of(right)}))
            case _:
                pass
    return frozenset(pairs)


def data_type_of(declaration: Claim | None) -> str | None:
    match declaration:
        case Claim(statement=FieldDeclaration(data_type=data_type)):
            return data_type
        case _:
            return None


def name_match(field: FieldRef, target: FieldRef) -> tuple[InferenceMethod, str] | None:
    """
    The method and the reason: key_name when the names are equal, key_name_ending when the field's name ends with
    the key's name. None: the names do not match.
    """
    words, key_words = name_words(field), name_words(target)
    if words == key_words:
        return InferenceMethod.key_name, f"{field.field} has the name of the primary key {key_of(target)}"
    if len(words) > len(key_words) and words[-len(key_words) :] == key_words:
        return InferenceMethod.key_name_ending, f"{field.field} ends with the name of the primary key {key_of(target)}"
    return None


def key_name_joins(facts: KeyNameFacts, producer: Producer, now: AwareDatetime) -> list[Claim]:
    """
    For each declared field of one dataset whose name equals, or ends with the words of, the name of the single
    field of the primary key of another dataset of its system: a many-to-one join from the field to the key. A field
    that is itself the single field of its dataset's primary key is not a candidate. When both data types are
    known, they must be of one family. A join that a source states on the same pair is not stated again. Each claim
    rests on the field's declaration, the primary key and the key field's declaration.
    """
    declarations = earliest_declarations(facts.declarations)
    targets = key_targets(facts.primary_keys)
    own_keys = {key_of(target.field) for target in targets}
    stated = stated_pairs(facts.joins)
    claims: list[Claim] = []
    for field_key in sorted(declarations):
        declaration = declarations[field_key]
        match declaration.statement:
            case FieldDeclaration(ref=field):
                pass
            case _:
                continue
        if field_key in own_keys:
            continue
        for target in targets:
            target_key = key_of(target.field)
            if field.system != target.field.system or field.path == target.field.path:
                continue
            if frozenset({field_key, target_key}) in stated:
                continue
            matched = name_match(field, target.field)
            if matched is None:
                continue
            method, reason = matched
            target_declaration = declarations.get(target_key)
            families = {
                type_family(data_type)
                for data_type in (data_type_of(declaration), data_type_of(target_declaration))
                if data_type is not None
            }
            if None not in families and len(families) > 1:
                continue
            rests_on = {declaration.id, target.key.id}
            if target_declaration is not None:
                rests_on.add(target_declaration.id)
            evidence = Inference(kind="inference", rests_on=tuple(sorted(rests_on)), method=method, reason=reason)
            statement = Relationship(
                kind="relationship", left=(field,), right=(target.field,), cardinality=Cardinality.many_to_one
            )
            claims.append(Claim.record(statement, evidence, producer, now))
    return claims


# What a reasoner can state: names, descriptions, sources, read and write processes, meanings, joins, gaps and
# relations that no known statement fits. It declares nothing.
type InferredStatement = Annotated[
    Name | Description | Derivation | Access | Meaning | Relationship | Gap | OpenRelation,
    Field(discriminator="kind"),
]


class InferredFinding(AtlasRecord):
    """A statement and the claims in force that show it."""

    statement: InferredStatement
    rests_on: tuple[ParsedClaimId, ...] = Field(
        min_length=1, description="The ids of the claims that show the statement, each once."
    )
    method: InferenceMethodName = Field(description="names_and_use, source_trace, or another method in a few words.")
    reason: Text = Field(description="In a few plain words, why these claims show the statement.")


def basis_problems(finding: InferredFinding, states: Mapping[str, State]) -> list[str]:
    """Each claim that the finding names and that the atlas does not hold, or holds out of force."""
    problems: list[str] = []
    for claim_id in dict.fromkeys(finding.rests_on):
        state = states.get(claim_id)
        if state is None:
            problems.append(f"claim {claim_id} does not exist")
        elif not state.in_force:
            problems.append(f"claim {claim_id} is {state}, not in force")
    return problems


def accept_inferences(
    findings: Mapping[int, InferredFinding], states: Mapping[str, State], producer: Agent, recorded: AwareDatetime
) -> Checked:
    """
    Refuse each finding that names a claim that the atlas does not hold or holds out of force, and say which.
    Accept the rest as inferred claims. `states`: the state of each held claim that a finding names.
    """
    problems = [
        Problem((position,), problem)
        for position, finding in findings.items()
        for problem in basis_problems(finding, states)
    ]
    refused = {position for problem in problems for position in problem.positions}
    return Checked(
        claims=tuple(
            Claim.record(
                finding.statement,
                Inference(
                    kind="inference",
                    rests_on=tuple(sorted(set(finding.rests_on))),
                    method=finding.method,
                    reason=finding.reason,
                ),
                producer,
                recorded,
            )
            for position, finding in findings.items()
            if position not in refused
        ),
        refused=tuple(sorted(refused)),
        problems=tuple(problem.line for problem in problems),
    )


@dataclass(frozen=True)
class InferenceContext:
    """What an infer task gives besides its rendering."""

    facts: tuple[Found, ...]
    """The claims in force about the dataset or one of its fields, oldest first."""
    trace_stops: tuple[str, ...]
    """The keys where the upstream trace of the dataset stops."""


def trace_stops(dataset: str, derivations: Iterable[Derivation]) -> list[str]:
    """
    The keys where the upstream trace of the dataset stops: the dataset and each dataset upstream of it, by
    `derivations`, whose own data and the data of whose fields no derivation in `derivations` gives.
    """
    found = list(derivations)
    fed = {key_of(dataset_of(derivation.target)) for derivation in found}
    upstream = {key_of(dataset_of(derivation.source)) for derivation in found}
    return sorted(key for key in {dataset, *upstream} if key not in fed)
