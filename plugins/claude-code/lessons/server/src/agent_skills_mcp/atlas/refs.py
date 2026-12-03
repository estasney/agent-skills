from typing import Annotated, Literal, assert_never

from pydantic import Field

from agent_skills_mcp.atlas.base import AtlasRecord, Names, ParsedSlug, Text


class SystemRef(AtlasRecord):
    """A deployed data store or application that holds data."""

    kind: Literal["system"]
    system: ParsedSlug = Field(description="The bare name of a declared system, without 'system:'.")


class CodebaseRef(AtlasRecord):
    """A repository or service that the organization writes and supports."""

    kind: Literal["codebase"]
    codebase: ParsedSlug = Field(description="The bare name of a declared codebase, without 'codebase:'.")


class DatasetRef(AtlasRecord):
    """A collection of records that share fields: a table, a view, a file, a topic."""

    kind: Literal["dataset"]
    system: ParsedSlug = Field(description="The bare name of the declared system that holds it, without 'system:'.")
    path: Names = Field(description="The names that lead to the dataset inside its system, as the system spells them.")

    @property
    def container(self) -> SystemRef:
        return SystemRef(kind="system", system=self.system)


class FieldRef(AtlasRecord):
    """One named value in the records of a dataset."""

    kind: Literal["field"]
    system: ParsedSlug = Field(description="The bare name of the declared system that holds it, without 'system:'.")
    path: Names = Field(description="The path of the field's dataset.")
    field: Text

    @property
    def container(self) -> DatasetRef:
        return DatasetRef(kind="dataset", system=self.system, path=self.path)


type HomeRef = Annotated[SystemRef | CodebaseRef, Field(discriminator="kind")]


class ProcessRef(AtlasRecord):
    """A unit of logic that runs and reads or writes data. It is stored in a system or written in a codebase."""

    kind: Literal["process"]
    home: HomeRef
    path: Names = Field(
        description=(
            "Stored in a database: its qualified name there, split at the dots, with the system as home. "
            "In code: the file's path relative to the codebase, then the qualified name of the function or class "
            "as one name, with the codebase as home. A file that runs as a whole: its path alone."
        )
    )


class ConceptRef(AtlasRecord):
    """A business idea, apart from where it is stored."""

    kind: Literal["concept"]
    concept: ParsedSlug = Field(description="The bare name of a declared concept, without 'concept:'.")


class RuleRef(AtlasRecord):
    """A condition on data."""

    kind: Literal["rule"]
    rule: ParsedSlug = Field(description="The bare name of the rule, without 'rule:'.")


type DataRef = Annotated[DatasetRef | FieldRef, Field(discriminator="kind")]
type ScopeRef = Annotated[SystemRef | DatasetRef | FieldRef, Field(discriminator="kind")]
type Ref = Annotated[
    SystemRef | CodebaseRef | DatasetRef | FieldRef | ProcessRef | ConceptRef | RuleRef, Field(discriminator="kind")
]


def key_of(ref: Ref) -> str:
    """One line of text per thing, for files, messages and the index."""

    def joined(*names: str) -> str:
        return "/".join(name.replace("%", "%25").replace("/", "%2F") for name in names)

    match ref:
        case SystemRef():
            return f"system:{ref.system}"
        case CodebaseRef():
            return f"codebase:{ref.codebase}"
        case DatasetRef():
            return f"dataset:{joined(ref.system, *ref.path)}"
        case FieldRef():
            return f"field:{joined(ref.system, *ref.path, ref.field)}"
        case ProcessRef():
            return f"process:{key_of(ref.home)}/{joined(*ref.path)}"
        case ConceptRef():
            return f"concept:{ref.concept}"
        case RuleRef():
            return f"rule:{ref.rule}"
        case _:
            assert_never(ref)


def container_of(ref: Ref) -> SystemRef | CodebaseRef | DatasetRef | None:
    match ref:
        case DatasetRef() | FieldRef():
            return ref.container
        case ProcessRef():
            return ref.home
        case SystemRef() | CodebaseRef() | ConceptRef() | RuleRef():
            return None
        case _:
            assert_never(ref)


def name_of(ref: Ref) -> str:
    """The last name of the thing, as its source spells it."""
    match ref:
        case SystemRef():
            return ref.system
        case CodebaseRef():
            return ref.codebase
        case DatasetRef() | ProcessRef():
            return ref.path[-1]
        case FieldRef():
            return ref.field
        case ConceptRef():
            return ref.concept
        case RuleRef():
            return ref.rule
        case _:
            assert_never(ref)
