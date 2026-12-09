"""
The merges that exact rules show. The exact inference step states each as a same-as claim that rests on the
declarations and the name statements that show it.
"""

import unicodedata
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import assert_never

from pydantic import AwareDatetime

from agent_skills_mcp.atlas.base import AtlasRecord, ClaimId, OtherName, bare_name_form, known_or_other
from agent_skills_mcp.atlas.claims import Claim, Inference, InferenceMethod, Producer
from agent_skills_mcp.atlas.merges import merge_ends
from agent_skills_mcp.atlas.refs import (
    CategoryRef,
    ClassificationRef,
    CodebaseRef,
    ConceptRef,
    DatasetRef,
    FieldRef,
    GlossaryRef,
    NamespaceRef,
    OpenRef,
    PersonRef,
    ProcessRef,
    Ref,
    RuleRef,
    SystemRef,
    key_of,
    name_of,
)
from agent_skills_mcp.atlas.statements import (
    AnyDeclaration,
    ConceptGlossary,
    Declaration,
    Name,
    PersonDeclaration,
    SameAs,
    declared_name,
)


class KnownWord(StrEnum):
    """
    A kind name of an open element that names a known kind: the open element stands for the element of that kind
    whose key path its name writes. table and view: a dataset. column: a field. schema: a namespace.
    """

    table = "table"
    view = "view"
    column = "column"
    schema = "schema"


@dataclass(frozen=True)
class MergeFacts:
    """The claims that the exact merge rules read."""

    declarations: Sequence[Claim]
    """Declarations in force of concepts, persons, namespaces, datasets, fields and open elements."""
    names: Sequence[Claim]
    """Name statements in force about concepts and persons."""
    glossaries: Sequence[Claim]
    """Glossary statements in force of concepts."""
    default_glossary: str
    """The glossary of a concept without a glossary statement."""
    rejected: Sequence[Claim]
    """Same-as statements that are rejected."""


@dataclass(frozen=True)
class NameShown:
    """One name of a declared element in the form that a rule compares, within a scope, with the claim that gives it."""

    key: str
    scope: str
    """The glossary of a concept. Persons share one scope."""
    form: str
    claim: Claim


@dataclass(frozen=True)
class MergeCandidate:
    """A merge that a rule shows, with the claims that show it."""

    merged: Ref
    kept: Ref
    rests_on: tuple[ClaimId, ...]
    method: InferenceMethod
    reason: str


def person_name_match_form(text: str) -> str:
    """A name of a person, case folded, without punctuation and without blanks."""
    folded = unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).casefold())
    return "".join(char for char in folded if not char.isspace() and not unicodedata.category(char).startswith("P"))


@dataclass(frozen=True)
class Declared:
    """A declared element: its earliest declaration in force, and each claim in force that declares it."""

    first: AnyDeclaration
    claims: tuple[Claim, ...]

    @property
    def basis(self) -> ClaimId:
        """The earliest claim that declares the element, by the time recorded, then the claim id."""
        return self.claims[0].id


def declarations_by_key(facts: MergeFacts) -> dict[str, Declared]:
    declarations: dict[str, list[tuple[AnyDeclaration, Claim]]] = {}
    for claim in sorted(facts.declarations, key=lambda claim: (claim.recorded, claim.id)):
        match claim.statement:
            case Declaration() as declaration:
                declarations.setdefault(key_of(declaration.ref), []).append((declaration, claim))
            case AtlasRecord():
                raise TypeError(f"{claim.id} is a {claim.statement.kind}, not a declaration")
            case _ as unreachable:
                assert_never(unreachable)
    return {
        key: Declared(first=found[0][0], claims=tuple(claim for _, claim in found))
        for key, found in declarations.items()
    }


def concept_glossaries(facts: MergeFacts) -> dict[str, frozenset[str]]:
    """The glossaries of each concept: those that its glossary statements name, else the default glossary."""
    glossaries: dict[str, set[str]] = {}
    for claim in facts.glossaries:
        match claim.statement:
            case ConceptGlossary(concept=concept, glossary=glossary):
                glossaries.setdefault(key_of(concept), set()).add(key_of(glossary))
            case AtlasRecord():
                raise TypeError(f"{claim.id} is a {claim.statement.kind}, not a glossary statement")
            case _ as unreachable:
                assert_never(unreachable)
    return {key: frozenset(found) for key, found in glossaries.items()}


def name_written(claim: Claim) -> str:
    """
    The name that a claim gives its element: a person declaration its name, another declaration its name as written
    when it keeps one, else the last name of its key, and a name statement its name.
    """
    match claim.statement:
        case PersonDeclaration(name=name) | Name(name=name):
            return name
        case Declaration() as declaration:
            return declared_name(declaration)
        case AtlasRecord():
            raise TypeError(f"{claim.id} is a {claim.statement.kind}, neither a declaration nor a name statement")
        case _ as unreachable:
            assert_never(unreachable)


def names_shown(facts: MergeFacts, declared: Mapping[str, Declared]) -> tuple[list[NameShown], list[NameShown]]:
    """
    The names of the declared concepts in key form, in each glossary of the concept, and the names of the declared
    persons in the form that `person_name_match_form` gives. A declaration gives its name as written, and the
    earliest declaration of a concept also the name of its key. A name statement gives its name. A name statement
    about an element that is not declared shows nothing.
    """
    glossaries = concept_glossaries(facts)
    named: list[tuple[str, Claim]] = [(key, claim) for key, element in declared.items() for claim in element.claims]
    for claim in facts.names:
        match claim.statement:
            case Name(subject=subject) if key_of(subject) in declared:
                named.append((key_of(subject), claim))
            case Name():
                pass
            case AtlasRecord():
                raise TypeError(f"{claim.id} is a {claim.statement.kind}, not a name statement")
            case _ as unreachable:
                assert_never(unreachable)
    concept_names = [
        *((key, name_of(element.first.ref), element.claims[0]) for key, element in declared.items()),
        *((key, name_written(claim), claim) for key, claim in named),
    ]
    concepts = [
        NameShown(key, glossary, bare_name_form(text), claim)
        for key, text, claim in concept_names
        if isinstance(declared[key].first.ref, ConceptRef)
        for glossary in sorted(glossaries.get(key, {facts.default_glossary}))
    ]
    persons = [
        NameShown(key, "", person_name_match_form(name_written(claim)), claim)
        for key, claim in named
        if isinstance(declared[key].first.ref, PersonRef)
    ]
    return concepts, persons


def name_matches(
    shown: Iterable[NameShown],
    declared: Mapping[str, Declared],
    method: InferenceMethod,
) -> Iterator[MergeCandidate]:
    """
    For each scope and form that two or more elements share, each element merged into the one of the smallest key.
    Each element shows the form by its earliest claim that gives it.
    """
    holders: dict[tuple[str, str], dict[str, NameShown]] = {}
    for item in sorted(shown, key=lambda item: (item.claim.recorded, item.claim.id)):
        if item.form:
            holders.setdefault((item.scope, item.form), {}).setdefault(item.key, item)
    for scope, form in sorted(holders):
        by_key = holders[(scope, form)]
        kept, *merged_keys = sorted(by_key)
        for merged in merged_keys:
            in_scope = f" in {scope}" if scope else ""
            yield MergeCandidate(
                merged=declared[merged].first.ref,
                kept=declared[kept].first.ref,
                rests_on=tuple(
                    dict.fromkeys(
                        (
                            declared[merged].basis,
                            by_key[merged].claim.id,
                            declared[kept].basis,
                            by_key[kept].claim.id,
                        )
                    )
                ),
                method=method,
                reason=f"{merged} and {kept} have the name {form}{in_scope}",
            )


def key_path(ref: Ref) -> tuple[str, tuple[str, ...]] | None:
    """
    The known kind that an element is, or that an open element stands for by its kind name, and its key path in key
    form: its system, then each name of its path. None: the rule of key paths does not read the element.
    """
    match ref:
        case NamespaceRef(system=system, path=path) | DatasetRef(system=system, path=path):
            names: tuple[str, ...] = (system, *path)
        case FieldRef(system=system, path=path, field=field):
            names = (system, *path, field)
        case OpenRef(element_kind=element_kind, name=name):
            match known_or_other(KnownWord, element_kind):
                case KnownWord.table | KnownWord.view:
                    kind = "dataset"
                case KnownWord.column:
                    kind = "field"
                case KnownWord.schema:
                    kind = "namespace"
                case OtherName():
                    return None
                case _ as unreachable:
                    assert_never(unreachable)
            return kind, tuple(bare_name_form(part) for part in name.split("/"))
        case (
            SystemRef()
            | CodebaseRef()
            | ProcessRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | ClassificationRef()
            | PersonRef()
        ):
            return None
        case _ as unreachable:
            assert_never(unreachable)
    return ref.kind, tuple(bare_name_form(part) for part in names)


def key_path_matches(declared: Mapping[str, Declared]) -> Iterator[MergeCandidate]:
    """Each open element whose kind name and key path name exactly one declared known element, merged into it."""
    known: dict[tuple[str, tuple[str, ...]], list[str]] = {}
    open_elements: list[tuple[str, tuple[str, tuple[str, ...]]]] = []
    for key in sorted(declared):
        ref = declared[key].first.ref
        path = key_path(ref)
        if path is None:
            continue
        if isinstance(ref, OpenRef):
            open_elements.append((key, path))
        else:
            known.setdefault(path, []).append(key)
    for key, path in open_elements:
        match known.get(path, []):
            case [kept]:
                open_ref = declared[key].first.ref
                yield MergeCandidate(
                    merged=open_ref,
                    kept=declared[kept].first.ref,
                    rests_on=(declared[key].basis, declared[kept].basis),
                    method=InferenceMethod.same_key_path,
                    reason=f"the kind name of {key} stands for a {path[0]} and its name is the key path of {kept}",
                )
            case _:
                pass


def same_as_by_rules(facts: MergeFacts, producer: Producer, now: AwareDatetime) -> list[Claim]:
    """
    The same-as claims that the exact rules show: two concepts of one glossary with a name equal in key form, two
    persons with a name equal without case, punctuation and blanks, and an open element whose kind name is a known
    word and whose name is the key path of a known element of that kind. A pair that a rejected same-as statement
    names is not stated. A pair that two rules or two forms show is stated once, by the first rule and the smallest
    form. One store gives one result.
    """
    declared = declarations_by_key(facts)
    rejected = {
        frozenset((key_of(merged), key_of(kept)))
        for claim in facts.rejected
        if (ends := merge_ends(claim.statement)) is not None
        for merged, kept in (ends,)
    }
    concepts, persons = names_shown(facts, declared)
    chosen: dict[frozenset[str], MergeCandidate] = {}
    for candidate in (
        *name_matches(concepts, declared, InferenceMethod.same_concept_name),
        *name_matches(persons, declared, InferenceMethod.same_person_name),
        *key_path_matches(declared),
    ):
        pair = frozenset((key_of(candidate.merged), key_of(candidate.kept)))
        if pair not in rejected:
            chosen.setdefault(pair, candidate)
    return [
        Claim.record(
            SameAs(kind="same_as", merged=candidate.merged, kept=candidate.kept),
            Inference(
                kind="inference",
                rests_on=candidate.rests_on,
                method=candidate.method,
                reason=candidate.reason,
            ),
            producer,
            now,
        )
        for candidate in chosen.values()
    ]
