"""
Which elements can be one element: the one rule of kinds that a same-as statement and a group of merges follow.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import assert_never

from agent_skills_mcp.atlas.base import OtherName, known_or_other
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
    PartRef,
    PersonRef,
    ProcessRef,
    Ref,
    RuleRef,
    SystemRef,
)


class KnownWord(StrEnum):
    """
    A kind name of an open element that names a known kind: the open element stands for an element of that kind.
    table and view: a dataset. column: a field. schema: a namespace. The list is open to addition.
    """

    table = "table"
    view = "view"
    column = "column"
    schema = "schema"


class KindConflict(StrEnum):
    """
    Why elements can never be one element.
    two_known_kinds: they are of two known kinds.
    known_word_of_another_kind: the kind name of an open element stands for another kind than another element.
    """

    two_known_kinds = "two_known_kinds"
    known_word_of_another_kind = "known_word_of_another_kind"


@dataclass(frozen=True)
class MergeKind:
    """The kind that an element is or stands for, for the rule of kinds of merges."""

    kind: str | None
    """
    The known kind that the element is, or that an open element stands for by a known word as its kind name. None: an
    open element of another kind name, which can be one element with an element of any kind.
    """
    open: bool


def merge_kind(ref: Ref) -> MergeKind:
    match ref:
        case OpenRef(element_kind=element_kind):
            match known_or_other(KnownWord, element_kind):
                case KnownWord.table | KnownWord.view:
                    return MergeKind("dataset", open=True)
                case KnownWord.column:
                    return MergeKind("field", open=True)
                case KnownWord.schema:
                    return MergeKind("namespace", open=True)
                case OtherName():
                    return MergeKind(None, open=True)
                case _ as unreachable:
                    assert_never(unreachable)
        case (
            SystemRef()
            | CodebaseRef()
            | PartRef()
            | NamespaceRef()
            | DatasetRef()
            | FieldRef()
            | ProcessRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | ClassificationRef()
            | PersonRef()
        ):
            return MergeKind(ref.kind, open=False)
        case _ as unreachable:
            assert_never(unreachable)


def kind_conflict(refs: Iterable[Ref]) -> KindConflict | None:
    """
    Why the elements can never be one element. Elements of two known kinds can not. An open element whose kind name
    is a known word is one only with elements of the kind that the word stands for and with open elements. An open
    element of another kind name is one with an element of any kind. None: they can be one element.
    """
    kinds = [merge_kind(ref) for ref in refs]
    known = {kind.kind for kind in kinds if kind.kind is not None and not kind.open}
    stood_for = {kind.kind for kind in kinds if kind.kind is not None and kind.open}
    if len(known) > 1:
        return KindConflict.two_known_kinds
    if len(known | stood_for) > 1:
        return KindConflict.known_word_of_another_kind
    return None
