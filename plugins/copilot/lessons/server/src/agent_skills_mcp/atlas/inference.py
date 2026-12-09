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
    Script,
    State,
    basis_of,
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


def stated_pairs(joins: Iterable[Found]) -> frozenset[frozenset[str]]:
    """The field pairs of the single-pair joins and foreign keys that a source states, not an inference."""
    pairs: set[frozenset[str]] = set()
    for join in source_joins(joins):
        match join:
            case Relationship(left=(left,), right=(right,)) | ForeignKey(fields=(left,), references=(right,)):
                pairs.add(frozenset({key_of(left), key_of(right)}))
            case Relationship() | ForeignKey():
                pass
            case _:
                assert_never(join)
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


def left_fields(join: Relationship | ForeignKey) -> tuple[FieldRef, ...]:
    """The fields of the side of a join or a foreign key that refers to the other side."""
    match join:
        case Relationship(left=left):
            return left
        case ForeignKey(fields=fields):
            return fields
        case _:
            assert_never(join)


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
    `joined`, and that no join or foreign key that a source states holds on its left side: a many-to-one join to
    the single-field primary key of the one other dataset of its system whose name words the field's name holds,
    when both data types, if known, are of one family. Of several such datasets, the one with the most name words
    wins; a tie states no join. No join is stated on a pair that a single-pair join or foreign key of a source
    holds, in either order (`stated_pairs`). A field takes its earliest index of that name. Each claim rests on the
    index, the field's declaration, the primary key and the key field's declaration.
    """
    declarations = earliest_declarations(facts.declarations)
    targets = key_targets(facts.primary_keys)
    blocked = {*joined, *(key_of(field) for join in source_joins(facts.joins) for field in left_fields(join))}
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
    problems.extend(
        Problem(
            (position,),
            f"the method {InferenceMethod.path_container} is for the containers that the atlas states: name another",
        )
        for position, finding in findings.items()
        if finding.method == InferenceMethod.path_container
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


@dataclass(frozen=True)
class HeldContainer:
    """What the store holds of a thing that the key path of a declared element puts the element in."""

    sourced: bool
    """A declaration in force of the thing is not a path container claim."""
    claims: tuple[Found, ...]
    """The path container claims of the thing, in any state, oldest first."""


@dataclass(frozen=True)
class ContainersStated:
    """The path container claims of one submission."""

    claims: tuple[Claim, ...]
    """The new claims."""
    restated: tuple[str, ...]
    """Held claims that the submission states again on an equal basis."""
    withdrawn: tuple[str, ...]
    """Claims in force that a claim on a larger basis replaces."""
    containers: tuple[str, ...]
    """The key of each thing that the submission stated, in the order of the elements."""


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


def stated_containers(
    elements: Iterable[Claim], held: Mapping[str, HeldContainer], producer: Script, recorded: AwareDatetime
) -> ContainersStated:
    """
    For each declared element of `elements`, each container on its key path that no claim in force declares, apart
    from path container claims, and whose path container claims in force do not rest on the element already. One
    claim states each such container. It rests on the elements of the submission that put it on their paths and on
    each claim that its path container claims in force rest on, so the basis grows and never shrinks. A held claim
    of the container on an equal basis is stated again and keeps its id. The claim replaces each other path
    container claim in force of the container. Its reason names each element of the submission that it rests on
    and the containers that the atlas stated for that element.
    """
    by_container: dict[str, tuple[SystemRef | NamespaceRef | DatasetRef, list[Claim]]] = {}
    stated_for: dict[str, list[str]] = {}
    for element in {claim.id: claim for claim in elements}.values():
        declared = declared_by(element.statement)
        if declared is None:
            continue
        for container in path_containers(declared):
            key = key_of(container)
            known = held.get(key, HeldContainer(sourced=False, claims=()))
            in_force = [found.claim for found in known.claims if found.state.in_force]
            if known.sourced or any(element.id in basis_of(claim.evidence) for claim in in_force):
                continue
            by_container.setdefault(key, (container, []))[1].append(element)
            stated_for.setdefault(element.id, []).append(key)
    claims: list[Claim] = []
    restated: list[str] = []
    withdrawn: list[str] = []
    for key, (container, holding) in by_container.items():
        known = held.get(key, HeldContainer(sourced=False, claims=()))
        in_force = [found.claim for found in known.claims if found.state.in_force]
        basis = tuple(
            sorted(
                {
                    *(claim.id for claim in holding),
                    *(rested for claim in in_force for rested in basis_of(claim.evidence)),
                }
            )
        )
        same = next((found.claim for found in known.claims if basis_of(found.claim.evidence) == basis), None)
        if same is None:
            reason = "; ".join(
                f"the key of {key_of(ref)} puts it on its path, and the atlas stated {', '.join(stated_for[claim.id])} "
                "for it"
                for claim in holding
                if (ref := declared_by(claim.statement)) is not None
            )
            evidence = Inference(kind="inference", rests_on=basis, method=InferenceMethod.path_container, reason=reason)
            same = Claim.record(container_declaration(container), evidence, producer, recorded)
            claims.append(same)
        else:
            restated.append(same.id)
        withdrawn.extend(claim.id for claim in in_force if claim.id != same.id)
    return ContainersStated(tuple(claims), tuple(restated), tuple(withdrawn), tuple(by_container))
