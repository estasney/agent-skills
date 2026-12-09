"""
Inference. The exact inference states the joins that the names of fields and the primary keys of their system
show: it reads claims in force and states claims, never reads a file and never asks a model, so one set of claims
gives one result. The reasoned inference takes what an agent infers from the claims about a dataset: each
statement rests on claims in force.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, assert_never

from pydantic import AwareDatetime, Field

from agent_skills_mcp.atlas.base import AtlasRecord, ParsedClaimId, Text
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Found,
    Inference,
    InferenceMethod,
    InferenceMethodName,
    Passage,
    Producer,
    Report,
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
    comparison_key,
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


def name_words(name: str) -> tuple[str, ...]:
    """
    The words of a name in lower case: split at `_`, `-` and blanks, before an upper case letter that follows a lower
    case letter or a digit, and before the last upper case letter of a run when a lower case letter follows it.
    """
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    return tuple(word for word in re.split(r"[\s_-]+", spaced.casefold()) if word)


def word_forms(word: str) -> frozenset[str]:
    """The word, and the word without a plural ending: `s`, `es`, or `ies` that becomes `y`."""
    forms = {word}
    if word.endswith("s"):
        forms.add(word[:-1])
    if word.endswith("es"):
        forms.add(word[:-2])
    if word.endswith("ies"):
        forms.add(f"{word[:-3]}y")
    return frozenset(forms)


def same_word(first: str, second: str) -> bool:
    """Equal words, also when one of them has a plural ending."""
    return bool(word_forms(first) & word_forms(second))


def same_words(first: Sequence[str], second: Sequence[str]) -> bool:
    return len(first) == len(second) and all(map(same_word, first, second))


def holds_word(words: Sequence[str], word: str) -> bool:
    return any(same_word(held, word) for held in words)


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
    """
    The single field of a primary key, with the claim that states the key, the words that a field must match to
    join it, and whether its dataset is the home of those words.
    """

    field: FieldRef
    key: Claim
    name: tuple[str, ...]
    home: bool


def key_target(field: FieldRef, key: Claim) -> KeyTarget:
    """
    A key name that holds a word of the dataset's name is the key's own name. Another one, such as `id`, is
    generic: the name to match is the dataset's name followed by it. A dataset is the home of the name when its
    words are the name without its last word, or the name holds each word of the dataset's name.
    """
    key_words = name_words(field.field)
    dataset_words = name_words(field.path[-1])
    generic = not any(holds_word(dataset_words, word) for word in key_words)
    name = (*dataset_words, *key_words) if generic else key_words
    home = same_words(dataset_words, name[:-1]) or all(holds_word(name, word) for word in dataset_words)
    return KeyTarget(field, key, name, home)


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
                targets.setdefault(key_of(single), key_target(single, found.claim))
            case _:
                pass
    return [targets[key] for key in sorted(targets)]


def stated_pairs(joins: Iterable[Found]) -> frozenset[frozenset[str]]:
    """The field pairs of the single-pair joins and foreign keys that a source states, not an inference."""
    pairs: set[frozenset[str]] = set()
    for found in joins:
        match found.claim.statement, found.claim.evidence:
            case (
                Relationship(left=(left,), right=(right,)) | ForeignKey(fields=(left,), references=(right,)),
                Passage() | Report(),
            ):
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


@dataclass(frozen=True)
class Candidate:
    """A key that a field can join, by a method, with the reason."""

    target: KeyTarget
    method: InferenceMethod
    reason: str


def name_match(field: FieldRef, target: KeyTarget) -> Candidate | None:
    """
    key_name when the words of the field's name are the key name, key_name_ending when they end with it and are
    more. A field of the key's own dataset joins it only by the ending. None: the names do not match.
    """
    words = name_words(field.field)
    spoken = " ".join(target.name)
    if same_words(words, target.name) and field.path != target.field.path:
        return Candidate(
            target, InferenceMethod.key_name, f"{field.field} is named {spoken}, as the key {key_of(target.field)}"
        )
    if len(words) > len(target.name) and same_words(words[-len(target.name) :], target.name):
        return Candidate(
            target,
            InferenceMethod.key_name_ending,
            f"{field.field} ends with {spoken}, the name of the key {key_of(target.field)}",
        )
    return None


def types_agree(first: Claim | None, second: Claim | None) -> bool:
    """When both data types are known, they are of one family."""
    families = {type_family(data_type) for data_type in (data_type_of(first), data_type_of(second)) if data_type}
    return None in families or len(families) < 2


def key_name_joins(facts: KeyNameFacts, producer: Producer, now: AwareDatetime) -> list[Claim]:
    """
    For each declared field whose words match the key name of the single field of a primary key of its system
    (`key_target`): a many-to-one join from the field to the key, of another dataset, or of its own dataset by the
    ending. Only the keys with the longest matching name are joined: a field named for a whole key name does not
    also join a key whose name is its last words. When some of those keys are of a home dataset, only those are
    joined. When both data types are known, they must be of one family. A field that is itself the single field of
    its dataset's primary key joins only one-to-one the key of the same name of the home dataset, when its own
    dataset is not that home. A join that a source states on the same pair is not stated again. Each claim rests on
    the field's declaration, the primary key and the key field's declaration.
    """
    declarations = earliest_declarations(facts.declarations)
    targets = key_targets(facts.primary_keys)
    stated = stated_pairs(facts.joins)
    own = {key_of(target.field): target for target in targets}
    claims: list[Claim] = []

    def state(field: FieldRef, candidate: Candidate, cardinality: Cardinality) -> None:
        target_key = key_of(candidate.target.field)
        if frozenset({key_of(field), target_key}) in stated:
            return
        rests_on = {declarations[key_of(field)].id, candidate.target.key.id}
        target_declaration = declarations.get(target_key)
        if target_declaration is not None:
            rests_on.add(target_declaration.id)
        evidence = Inference(
            kind="inference", rests_on=tuple(sorted(rests_on)), method=candidate.method, reason=candidate.reason
        )
        statement = Relationship(
            kind="relationship", left=(field,), right=(candidate.target.field,), cardinality=cardinality
        )
        claims.append(Claim.record(statement, evidence, producer, now))

    for field_key in sorted(declarations):
        declaration = declarations[field_key]
        match declaration.statement:
            case FieldDeclaration(ref=field):
                pass
            case _:
                continue
        same_system = [
            target
            for target in targets
            if target.field.system == field.system
            and key_of(target.field) != field_key
            and types_agree(declaration, declarations.get(key_of(target.field)))
        ]
        if field_key in own:
            key = own[field_key]
            if key.home:
                continue
            for target in same_system:
                if target.home and target.field.path != field.path and same_words(target.name, key.name):
                    state(
                        field,
                        Candidate(
                            target,
                            InferenceMethod.key_name,
                            f"{field.field} is the key of its dataset and of the dataset that {' '.join(key.name)} "
                            "names",
                        ),
                        Cardinality.one_to_one,
                    )
            continue
        matches = [found for target in same_system if (found := name_match(field, target)) is not None]
        longest = max((len(candidate.target.name) for candidate in matches), default=0)
        candidates = [candidate for candidate in matches if len(candidate.target.name) == longest]
        homes = [candidate for candidate in candidates if candidate.target.home]
        if homes:
            chosen = homes
        else:
            chosen = [
                Candidate(
                    candidate.target,
                    candidate.method,
                    f"{candidate.reason}; {len(candidates)} datasets of the system have a key with that name",
                )
                if len(candidates) > 1
                else candidate
                for candidate in candidates
            ]
        for candidate in chosen:
            state(field, candidate, Cardinality.many_to_one)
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
    """
    Each claim that the finding names and that the project does not hold, or holds out of force, with what to do.
    """
    problems: list[str] = []
    for claim_id in dict.fromkeys(finding.rests_on):
        state = states.get(claim_id)
        if state is None:
            problems.append(
                f"claim {claim_id} does not exist: copy each id from the task or from a lookup line, as written"
            )
        elif not state.in_force:
            problems.append(
                f"claim {claim_id} is {state}, not in force: remove that id and rest on claims that the task lists, "
                "or drop the finding"
            )
    return problems


def accept_inferences(
    findings: Mapping[int, InferredFinding],
    states: Mapping[str, State],
    earlier: Iterable[Claim],
    producer: Agent,
    recorded: AwareDatetime,
) -> Checked:
    """
    Refuse each finding that names a claim that the atlas does not hold or holds out of force, and say which.
    Accept the rest as inferred claims. `states`: the state of each held claim that a finding names. `earlier`: the
    claims that earlier runs of an infer task of the dataset stated. A finding with the statement of such a claim,
    on the same set of claims, gives that claim, with its id, method and reason: one fact on one basis stays one
    claim across runs.
    """
    problems = [
        Problem((position,), problem)
        for position, finding in findings.items()
        for problem in basis_problems(finding, states)
    ]
    refused = {position for problem in problems for position in problem.positions}
    kept: dict[tuple[str, tuple[str, ...]], Claim] = {}
    for claim in earlier:
        match claim.evidence:
            case Inference(rests_on=rests_on):
                kept.setdefault((comparison_key(claim.statement), rests_on), claim)
            case Passage() | Report():
                pass
            case _ as unreachable:
                assert_never(unreachable)
    accepted: list[Claim] = []
    for position, finding in findings.items():
        if position in refused:
            continue
        rests_on = tuple(sorted(set(finding.rests_on)))
        same = kept.get((comparison_key(finding.statement), rests_on))
        accepted.append(
            same
            if same is not None
            else Claim.record(
                finding.statement,
                Inference(kind="inference", rests_on=rests_on, method=finding.method, reason=finding.reason),
                producer,
                recorded,
            )
        )
    return Checked(
        claims=tuple(accepted), refused=tuple(sorted(refused)), problems=tuple(problem.line for problem in problems)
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
