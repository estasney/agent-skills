"""
Inference. The exact inference states the joins that the names of fields and the primary keys of their system
show: it reads claims in force and states claims, never reads a file and never asks a model, so one set of claims
gives one result. The reasoned inference takes what an agent infers from the claims about a dataset: each
statement rests on claims in force.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, assert_never

from pydantic import AwareDatetime, Field

from agent_skills_mcp.atlas.base import AtlasRecord, OtherName, ParsedClaimId, Text, bare_name_form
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
    Script,
    State,
)
from agent_skills_mcp.atlas.refs import DatasetRef, FieldRef, NamespaceRef, SystemRef, key_of, path_containers
from agent_skills_mcp.atlas.statements import (
    Access,
    AccessMode,
    Cardinality,
    DatasetDeclaration,
    DatasetIndex,
    Derivation,
    Description,
    FieldDeclaration,
    ForeignKey,
    Gap,
    Meaning,
    Missing,
    Name,
    NamespaceDeclaration,
    OpenRelation,
    PrimaryKey,
    Relationship,
    SystemDeclaration,
    comparison_key,
    declared_by,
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
class ExactFacts:
    """The claims in force that the exact inference reads."""

    declarations: Sequence[Found]
    """Field declarations."""
    primary_keys: Sequence[Found]
    joins: Sequence[Found]
    """Relationships and foreign keys."""
    indexes: Sequence[Found]
    """Indexes of datasets, of one field or of several."""
    rejected_joins: Sequence[Found]
    """Relationships and foreign keys, not in force, whose latest person verdict rejects them."""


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


def source_joins(joins: Iterable[Found]) -> list[Relationship | ForeignKey]:
    """The relationships and foreign keys among `joins` that a source states, not an inference."""
    stated: list[Relationship | ForeignKey] = []
    for found in joins:
        match found.claim.statement, found.claim.evidence:
            case Relationship() | ForeignKey() as join, Passage() | Report():
                stated.append(join)
            case Relationship() | ForeignKey(), Inference():
                pass
            case statement, _:
                raise TypeError(f"{found.claim.id} is a {statement.kind}, not a join or a foreign key")
    return stated


@dataclass(frozen=True)
class JoinSides:
    """The two sides of a join or a foreign key."""

    many: tuple[FieldRef, ...]
    """The side that refers to the other: its fields hold the values of the fields of the one side."""
    one: tuple[FieldRef, ...]
    """The side that the many side refers to."""


def join_sides(join: Relationship | ForeignKey) -> JoinSides:
    """
    The many side and the one side of a join or a foreign key. The many side is the left of a many-to-one or a
    one-to-one join, the right of a one-to-many join, both sides of a many-to-many join, which has no one side, and
    the fields of a foreign key.
    """
    match join:
        case ForeignKey(fields=fields, references=references):
            return JoinSides(fields, references)
        case Relationship(left=left, right=right, cardinality=cardinality):
            match cardinality:
                case Cardinality.many_to_one | Cardinality.one_to_one:
                    return JoinSides(left, right)
                case Cardinality.one_to_many:
                    return JoinSides(right, left)
                case Cardinality.many_to_many:
                    return JoinSides((*left, *right), ())
                case _:
                    assert_never(cardinality)
        case _:
            assert_never(join)


def join_pairs(join: Relationship | ForeignKey) -> list[frozenset[str]]:
    """The field pairs of a join or a foreign key, each without an order."""
    match join:
        case Relationship(left=first, right=second) | ForeignKey(fields=first, references=second):
            return [frozenset({key_of(one), key_of(other)}) for one, other in zip(first, second, strict=True)]
        case _:
            assert_never(join)


def stated_pairs(joins: Iterable[Found]) -> frozenset[frozenset[str]]:
    """The field pairs of the single-pair joins and foreign keys that a source states, not an inference."""
    return frozenset(pair for join in source_joins(joins) if len(pairs := join_pairs(join)) == 1 for pair in pairs)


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


def inferred_join(
    field: FieldRef,
    candidate: Candidate,
    cardinality: Cardinality,
    basis: Iterable[Claim | None],
    producer: Producer,
    now: AwareDatetime,
) -> Claim:
    """A join from the field to the key of the candidate, resting on each claim of `basis`; None: no such claim."""
    rests_on = tuple(sorted({claim.id for claim in basis if claim is not None}))
    evidence = Inference(kind="inference", rests_on=rests_on, method=candidate.method, reason=candidate.reason)
    statement = Relationship(
        kind="relationship", left=(field,), right=(candidate.target.field,), cardinality=cardinality
    )
    return Claim.record(statement, evidence, producer, now)


def key_name_joins(facts: ExactFacts, producer: Producer, now: AwareDatetime) -> list[Claim]:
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
        basis = (declarations[key_of(field)], candidate.target.key, declarations.get(target_key))
        claims.append(inferred_join(field, candidate, cardinality, basis, producer, now))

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


def fk_indexes(indexes: Iterable[Found]) -> dict[str, tuple[Claim, str]]:
    """
    By field key, the earliest index claim on that field alone whose name starts with the word `fk`, with the
    index name.
    """
    chosen: dict[str, tuple[Claim, str]] = {}
    for found in sorted(indexes, key=lambda found: (found.claim.recorded, found.claim.id)):
        match found.claim.statement:
            case DatasetIndex(fields=(single,), name=name) if name_words(name)[:1] == ("fk",):
                chosen.setdefault(key_of(single), (found.claim, name))
            case DatasetIndex():
                pass
            case other:
                raise TypeError(f"{found.claim.id} is a {other.kind}, not an index")
    return chosen


def index_name_joins(
    facts: ExactFacts, joined: AbstractSet[str], producer: Producer, now: AwareDatetime
) -> list[Claim]:
    """
    For each field that is the single field of an index whose name starts with the word `fk`, that is not among
    `joined`, and that no join or foreign key that a source states holds on its many side (`join_sides`): a
    many-to-one join to the single-field primary key of the one other dataset of its system whose name words the
    field's name holds, when both data types, if known, are of one family. Of several such datasets, the one with
    the most name words wins; a tie states no join. No join is stated on a pair that a single-pair join or foreign
    key of a source holds, in either order (`stated_pairs`). A field takes its earliest index of that name. Each
    claim rests on the index, the field's declaration, the primary key and the key field's declaration.
    """
    declarations = earliest_declarations(facts.declarations)
    targets = key_targets(facts.primary_keys)
    blocked = {*joined, *(key_of(field) for join in source_joins(facts.joins) for field in join_sides(join).many)}
    stated = stated_pairs(facts.joins)
    claims: list[Claim] = []
    for field_key, (index, index_name) in sorted(fk_indexes(facts.indexes).items()):
        if field_key in blocked:
            continue
        match declarations.get(field_key):
            case None:
                continue
            case Claim(statement=FieldDeclaration(ref=field)) as declaration:
                pass
            case Claim() as other:
                raise TypeError(f"{other.id} is a {other.statement.kind}, not a field declaration")
        words = name_words(field.field)
        matches = [
            (len(dataset_words), target)
            for target in targets
            if target.field.system == field.system
            and target.field.path != field.path
            and (dataset_words := name_words(target.field.path[-1]))
            and all(holds_word(words, word) for word in dataset_words)
            and types_agree(declaration, declarations.get(key_of(target.field)))
        ]
        most = max((count for count, _ in matches), default=0)
        best = [target for count, target in matches if count == most]
        if len(best) != 1:
            continue
        (target,) = best
        if frozenset({field_key, key_of(target.field)}) in stated:
            continue
        reason = (
            f"the name of the index {index_name} on {field.field} marks a foreign key, and {field.field} holds the "
            f"name of the dataset {key_of(dataset_of(target.field))}"
        )
        basis = (index, declaration, target.key, declarations.get(key_of(target.field)))
        candidate = Candidate(target, InferenceMethod.index_name, reason)
        claims.append(inferred_join(field, candidate, Cardinality.many_to_one, basis, producer, now))
    return claims


def exact_joins(facts: ExactFacts, producer: Producer, now: AwareDatetime) -> list[Claim]:
    """
    The joins of the key names, then the joins of the indexes named as foreign keys for the fields that no join of
    a key name holds on its left side.
    """
    by_key_name = key_name_joins(facts, producer, now)
    joined: set[str] = set()
    for claim in by_key_name:
        match claim.statement:
            case Relationship(left=left):
                joined.update(key_of(field) for field in left)
            case other:
                raise TypeError(f"the key name inference stated a {other.kind}, not a join")
    return [*by_key_name, *index_name_joins(facts, joined, producer, now)]


@dataclass(frozen=True)
class SameNameSupport:
    """A join in force of one pair, from a field of one dataset to a field of another, that a same-name join reads."""

    claim: Claim
    many: FieldRef
    one: FieldRef


def held_joins(found: Iterable[Found]) -> list[tuple[Claim, Relationship | ForeignKey]]:
    """
    The joins and foreign keys among `found`, without the joins of the method `same_name`: a same-name join is no
    support of another one and blocks no field.
    """
    held: list[tuple[Claim, Relationship | ForeignKey]] = []
    for item in found:
        match item.claim.statement, item.claim.evidence:
            case Relationship() | ForeignKey(), Inference(method=InferenceMethod.same_name):
                pass
            case Relationship() | ForeignKey() as join, Passage() | Report() | Inference():
                held.append((item.claim, join))
            case _:
                raise TypeError(f"{item.claim.id} is a {item.claim.statement.kind}, not a join or a foreign key")
    return held


def same_name_supports(joins: Iterable[tuple[Claim, Relationship | ForeignKey]]) -> list[SameNameSupport]:
    """Each join of one pair whose many side and one side are in two datasets, by the time recorded, then claim id."""
    supports: list[SameNameSupport] = []
    for claim, join in joins:
        sides = join_sides(join)
        match sides:
            case JoinSides(many=(many,), one=(one,)) if key_of(many.container) != key_of(one.container):
                supports.append(SameNameSupport(claim, many, one))
            case JoinSides():
                pass
            case _:
                assert_never(sides)
    return sorted(supports, key=lambda support: (support.claim.recorded, support.claim.id))


def data_type_text(declaration: Claim | None) -> str | None:
    """The data type of a field declaration, case folded, with one blank between its words. None: none is given."""
    data_type = data_type_of(declaration)
    return None if data_type is None else " ".join(data_type.casefold().split())


def same_name_joins(facts: ExactFacts, producer: Producer, now: AwareDatetime) -> list[Claim]:
    """
    For each declared field that no join in force holds on either side, and that is not the single field of a
    primary key in force: a many-to-one join to the field that the fields of its name take. The joins in force
    whose many side is a field of the same name in its key form and of the same data type, in another dataset of
    its system, must all join one field, from at least two datasets. A join whose two sides are in one dataset is
    no support. The data types of the field and of the joined field must
    agree. A join in force on the pair, or one that a person rejected, blocks it. A join of this method is no support
    and blocks nothing, so the rule makes no chain. The claim rests on the declaration of the field and on two
    supports: of the supports of each dataset, the earliest by the time recorded, then the claim id; of those, the
    two earliest by the same order. A support that arrives later does not change the basis. One store gives one
    result.
    """
    declarations = earliest_declarations(facts.declarations)
    joins = held_joins(facts.joins)
    joined = {key_of(field) for _, join in joins for field in (*join_sides(join).many, *join_sides(join).one)}
    keys: set[str] = set()
    for found in facts.primary_keys:
        match found.claim.statement:
            case PrimaryKey(fields=(single,)):
                keys.add(key_of(single))
            case PrimaryKey():
                pass
            case _:
                raise TypeError(f"{found.claim.id} is a {found.claim.statement.kind}, not a primary key")
    rejected: list[Relationship | ForeignKey] = []
    for found in facts.rejected_joins:
        match found.claim.statement:
            case Relationship() | ForeignKey() as join:
                rejected.append(join)
            case _:
                raise TypeError(f"{found.claim.id} is a {found.claim.statement.kind}, not a join or a foreign key")
    blocked = {pair for join in [*(join for _, join in joins), *rejected] for pair in join_pairs(join)}
    by_name: dict[tuple[str, str, str | None], list[SameNameSupport]] = {}
    for support in same_name_supports(joins):
        many_type = data_type_text(declarations.get(key_of(support.many)))
        by_name.setdefault((support.many.system, bare_name_form(support.many.field), many_type), []).append(support)
    claims: list[Claim] = []
    for field_key in sorted(declarations):
        declaration = declarations[field_key]
        match declaration.statement:
            case FieldDeclaration(ref=field):
                pass
            case _:
                raise TypeError(f"{declaration.id} is a {declaration.statement.kind}, not a field declaration")
        if field_key in joined or field_key in keys:
            continue
        name = (field.system, bare_name_form(field.field), data_type_text(declaration))
        supports = [
            support for support in by_name.get(name, []) if key_of(support.many.container) != key_of(field.container)
        ]
        targets = {key_of(support.one): support.one for support in supports}
        if len(targets) != 1:
            continue
        ((target_key, target),) = targets.items()
        first_of_dataset: dict[str, SameNameSupport] = {}
        for support in supports:
            first_of_dataset.setdefault(key_of(support.many.container), support)
        if (
            len(first_of_dataset) < 2
            or target_key == field_key
            or frozenset({field_key, target_key}) in blocked
            or not types_agree(declaration, declarations.get(target_key))
        ):
            continue
        first, second = sorted(
            first_of_dataset.values(), key=lambda support: (support.claim.recorded, support.claim.id)
        )[:2]
        reason = (
            f"{key_of(first.many)} and {key_of(second.many)} have the name and the data type of {field.field} and "
            f"join {target_key}"
        )
        evidence = Inference(
            kind="inference",
            rests_on=(declaration.id, first.claim.id, second.claim.id),
            method=InferenceMethod.same_name,
            reason=reason,
        )
        statement = Relationship(
            kind="relationship", left=(field,), right=(target,), cardinality=Cardinality.many_to_one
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


def method_problem(finding: InferredFinding) -> str | None:
    """A method that only the atlas states. None: the finding may name its method."""
    match finding.method:
        case InferenceMethod.path_container:
            return f"the method {finding.method} is for the containers that the atlas states: name another"
        case InferenceMethod.same_name:
            return f"the method {finding.method} is for the joins that atlas_infer states: name another"
        case InferenceMethod() | OtherName():
            return None
        case _ as unreachable:
            assert_never(unreachable)


def gap_identity(gap: Gap) -> tuple[str, str]:
    """The subject key and the cause of a gap: one inferred gap holds for each."""
    return key_of(gap.subject), gap.cause.value


def accept_inferences(
    findings: Mapping[int, InferredFinding],
    states: Mapping[str, State],
    earlier: Iterable[Claim],
    gaps_in_force: Iterable[Claim],
    producer: Agent,
    recorded: AwareDatetime,
) -> Checked:
    """
    Refuse each finding that names a claim that the atlas does not hold or holds out of force, and say which.
    Accept the rest as inferred claims. `states`: the state of each held claim that a finding names. `earlier`: the
    claims that earlier runs of an infer task of the dataset stated. A finding with the statement of such a claim,
    on the same set of claims, gives that claim, with its id, method and reason: one fact on one basis stays one
    claim across runs. `gaps_in_force`: the inferred gaps in force. A gap with the subject and the cause of such a
    gap, or of a gap that an earlier finding of the call gave, gives that gap: one subject and cause has one
    inferred gap.
    """
    problems = [
        Problem((position,), problem)
        for position, finding in findings.items()
        for problem in basis_problems(finding, states)
    ]
    problems.extend(
        Problem((position,), problem)
        for position, finding in findings.items()
        if (problem := method_problem(finding)) is not None
    )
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
    gaps: dict[tuple[str, str], Claim] = {}
    for claim in sorted(gaps_in_force, key=lambda claim: claim.id):
        match claim.statement:
            case Gap() as gap:
                gaps.setdefault(gap_identity(gap), claim)
            case _:
                raise TypeError(f"{claim.id} is a {claim.statement.kind}, not a gap")
    accepted: list[Claim] = []
    for position, finding in findings.items():
        if position in refused:
            continue
        rests_on = tuple(sorted(set(finding.rests_on)))
        match finding.statement:
            case Gap() as gap:
                identity = gap_identity(gap)
            case Name() | Description() | Derivation() | Access() | Meaning() | Relationship() | OpenRelation():
                identity = None
            case _:
                assert_never(finding.statement)
        same = (None if identity is None else gaps.get(identity)) or kept.get(
            (comparison_key(finding.statement), rests_on)
        )
        claim = (
            same
            if same is not None
            else Claim.record(
                finding.statement,
                Inference(kind="inference", rests_on=rests_on, method=finding.method, reason=finding.reason),
                producer,
                recorded,
            )
        )
        if identity is not None:
            gaps.setdefault(identity, claim)
        accepted.append(claim)
    return Checked(
        claims=tuple(accepted), refused=tuple(sorted(refused)), problems=tuple(problem.line for problem in problems)
    )


@dataclass(frozen=True)
class TraceStop:
    """A dataset that no derivation in force feeds."""

    dataset: str
    underived: tuple[str, ...]
    """When a derivation gives some of its declared fields: the declared fields that none gives. Else empty."""


@dataclass(frozen=True)
class Writer:
    """A process that writes a dataset, with each access claim in force of the process, oldest first."""

    process: str
    accesses: tuple[Found, ...]
    reads_other: bool
    """An access claim shows the process reading a dataset or field other than the written dataset and its fields."""


def writers(accesses: Iterable[tuple[str, Found]], written: AbstractSet[str]) -> list[Writer]:
    """
    Each process of `accesses`, in key order, with its access claims in their order. `written`: the keys of the
    written dataset and of its fields, whose reads do not count as reading another dataset.
    """

    def reads_other(found: Found) -> bool:
        match found.claim.statement:
            case Access(mode=AccessMode.read, asset=asset):
                return key_of(asset) not in written
            case Access():
                return False
            case other:
                raise TypeError(f"{found.claim.id} is a {other.kind}, not an access")

    by_process: dict[str, list[Found]] = {}
    for process, found in accesses:
        by_process.setdefault(process, []).append(found)
    return [Writer(process, tuple(held), any(map(reads_other, held))) for process, held in sorted(by_process.items())]


@dataclass(frozen=True)
class InferenceContext:
    """What an infer task gives besides its rendering."""

    facts: tuple[Found, ...]
    """The claims in force about the dataset or one of its fields, oldest first."""
    trace_stops: tuple[TraceStop, ...]
    """The datasets where the upstream trace of the dataset stops."""
    writers: tuple[Writer, ...]
    """The processes that write the dataset or one of its fields."""
    own_tasks: frozenset[str]
    """The datasets where the trace stops, other than the dataset of the task, that have an infer task of their own."""


def trace_stops(datasets: Mapping[str, Sequence[str]], derivations: Iterable[Derivation]) -> list[TraceStop]:
    """
    The datasets of `datasets`, each with its declared fields, that the derivations in force do not feed. A dataset
    is fed when a derivation gives its data, or when derivations give the data of some of its fields and of each of
    its declared fields. `derivations`: those whose target is one of the datasets or one of their fields.
    """
    whole: set[str] = set()
    derived: set[str] = set()
    partly: set[str] = set()
    for derivation in derivations:
        match derivation.target:
            case DatasetRef() as target:
                whole.add(key_of(target))
            case FieldRef() as target:
                derived.add(key_of(target))
                partly.add(key_of(target.container))
            case _:
                assert_never(derivation.target)
    stops: list[TraceStop] = []
    for dataset, fields in sorted(datasets.items()):
        if dataset in whole:
            continue
        underived = tuple(sorted(field for field in fields if field not in derived))
        if dataset not in partly:
            stops.append(TraceStop(dataset, ()))
        elif underived:
            stops.append(TraceStop(dataset, underived))
    return stops


def stop_dataset(gap: Claim) -> str | None:
    """
    The dataset where a trace stops by a gap of a missing derivation: its subject, or the dataset of its subject
    field. None: the gap says no such stop.
    """
    match gap.statement:
        case Gap(subject=DatasetRef() as subject, missing=Missing.derivation):
            return key_of(subject)
        case Gap(subject=FieldRef() as subject, missing=Missing.derivation):
            return key_of(subject.container)
        case Gap():
            return None
        case _:
            raise TypeError(f"{gap.id} is a {gap.statement.kind}, not a gap")


def gaps_off_the_trace(gaps: Iterable[Claim], stops: Mapping[str, TraceStop]) -> list[str]:
    """
    The ids of the gaps of a missing derivation whose subject is no longer where a trace stops. `stops`: by dataset,
    the stop of each dataset of the gaps that the derivations in force do not feed. A dataset is such a subject
    while it is a stop. A field is such a subject while its dataset is a stop that lists no field, or that lists the
    field. A gap of any other kind is left out.
    """
    off: list[str] = []
    for gap in gaps:
        match gap.statement:
            case Gap(subject=DatasetRef() as subject, missing=Missing.derivation):
                stopped = key_of(subject) in stops
            case Gap(subject=FieldRef() as subject, missing=Missing.derivation):
                stop = stops.get(key_of(subject.container))
                stopped = stop is not None and (not stop.underived or key_of(subject) in stop.underived)
            case Gap():
                stopped = True
            case _:
                raise TypeError(f"{gap.id} is a {gap.statement.kind}, not a gap")
        if not stopped:
            off.append(gap.id)
    return off


def derivation_cycles(derivations: Iterable[Derivation]) -> list[tuple[str, ...]]:
    """
    Each group of things that the derivations lead from each one to each other one, through the source and the
    target of each derivation: a group of two or more things, or one thing that a derivation gives from itself.
    Each group once, its keys in order, the groups in the order of their first keys.
    """
    edges: dict[str, set[str]] = {}
    looped: set[str] = set()
    for derivation in derivations:
        source, target = key_of(derivation.source), key_of(derivation.target)
        edges.setdefault(source, set()).add(target)
        edges.setdefault(target, set())
        if source == target:
            looped.add(source)
    order: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    groups: list[tuple[str, ...]] = []
    for root in sorted(edges):
        if root in order:
            continue
        walk: list[tuple[str, list[str]]] = [(root, sorted(edges[root]))]
        order[root] = low[root] = len(order)
        stack.append(root)
        on_stack.add(root)
        while walk:
            node, pending = walk[-1]
            if pending:
                successor = pending.pop(0)
                if successor not in order:
                    order[successor] = low[successor] = len(order)
                    stack.append(successor)
                    on_stack.add(successor)
                    walk.append((successor, sorted(edges[successor])))
                elif successor in on_stack:
                    low[node] = min(low[node], order[successor])
                continue
            walk.pop()
            if walk:
                parent = walk[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == order[node]:
                group: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    group.append(member)
                    if member == node:
                        break
                if len(group) > 1 or node in looped:
                    groups.append(tuple(sorted(group)))
    return sorted(groups)


def container_declaration(
    ref: SystemRef | NamespaceRef | DatasetRef,
) -> SystemDeclaration | NamespaceDeclaration | DatasetDeclaration:
    match ref:
        case SystemRef():
            return SystemDeclaration(kind="system", ref=ref)
        case NamespaceRef():
            return NamespaceDeclaration(kind="namespace", ref=ref)
        case DatasetRef():
            return DatasetDeclaration(kind="dataset", ref=ref)
        case _:
            assert_never(ref)


def container_claim(
    container: SystemRef | NamespaceRef | DatasetRef,
    witness: Claim,
    producer: Script,
    recorded: AwareDatetime,
) -> Claim | None:
    """
    The claim that states the container on the key path of the element that `witness` declares, and rests on the
    witness alone. Its reason names the witness, so the same witness gives the same claim id. None: the witness
    declares nothing.
    """
    declared = declared_by(witness.statement)
    if declared is None:
        return None
    evidence = Inference(
        kind="inference",
        rests_on=(witness.id,),
        method=InferenceMethod.path_container,
        reason=f"the key of {key_of(declared)} puts it on its path",
    )
    return Claim.record(container_declaration(container), evidence, producer, recorded)


def stated_containers(
    elements: Iterable[Claim], settled: frozenset[str], producer: Script, recorded: AwareDatetime
) -> dict[str, Claim]:
    """
    By container key, one claim for each container on the key path of an element of `elements` whose key is not in
    `settled`. Its witness is the element with the smallest key that holds the container on its path, then the
    smallest claim id.
    """
    keyed = {element.id: (ref, element) for element in elements if (ref := declared_by(element.statement)) is not None}
    claims: dict[str, Claim] = {}
    for witness_id in sorted(keyed, key=lambda claim_id: (key_of(keyed[claim_id][0]), claim_id)):
        ref, witness = keyed[witness_id]
        for container in path_containers(ref):
            key = key_of(container)
            if key in settled or key in claims:
                continue
            stated = container_claim(container, witness, producer, recorded)
            if stated is not None:
                claims[key] = stated
    return claims
