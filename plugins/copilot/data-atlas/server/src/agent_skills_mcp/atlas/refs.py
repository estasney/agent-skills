"""
Typed references to things. A record stores a reference as an object. An agent writes it as its key, the one
line of text that `key_of` prints, and each reference type parses that key.
"""

import re
from typing import Annotated, ClassVar, Literal, Self, assert_never

from pydantic import (
    Field,
    GetJsonSchemaHandler,
    ModelWrapValidatorHandler,
    ValidatorFunctionWrapHandler,
    WithJsonSchema,
    WrapValidator,
    model_validator,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema

from agent_skills_mcp.atlas.base import BARE_NAME_PATTERN, AtlasRecord, Names, ParsedBareName, Text, parse_bare_name


class KeyedRef(AtlasRecord):
    """
    A reference type that also validates from its key. A tool's input schema shows it as that key: a string
    with a pattern. The pattern admits a name with whitespace at its start or end, which the parse refuses.
    """

    key_kinds: ClassVar[str]
    """The start of the key, before the bare name: a regular expression without groups that capture names."""
    key_names: ClassVar[int]
    """The least count of names that follow the bare name in the key."""
    key_form: ClassVar[str]
    """The key as a reader writes it. It is the schema description and the error."""

    @model_validator(mode="wrap")
    @classmethod
    def from_key(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        match value:
            case str():
                ref = parse_key(value)
                if isinstance(ref, cls):
                    return ref
                raise ValueError(f"must be {cls.key_form}, not the key of a {ref.kind}")
            case _:
                return handler(value)

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
        match handler.mode:
            case "validation":
                return key_schema(cls.key_form, cls)
            case "serialization":
                return handler(core_schema)
            case _:
                assert_never(handler.mode)


def escaped_name(name: str) -> str:
    """A name as a key writes it: '%' as %25 and '/' as %2F, so that '/' only separates names."""
    return name.replace("%", "%25").replace("/", "%2F")


def unescaped_name(text: str) -> str:
    """The name that `escaped_name` wrote as this text."""
    return re.sub("%25|%2F", lambda escape: "%" if escape.group() == "%25" else "/", text)


def key_pattern(*ref_types: type[KeyedRef]) -> str:
    """
    One regular expression for the keys of the reference types, valid in Python and in JSON Schema. Types whose
    keys hold as many names share one alternative, which keeps the pattern of a union short.
    """
    kinds_by_names: dict[int, list[str]] = {}
    for ref_type in ref_types:
        kinds_by_names.setdefault(ref_type.key_names, []).append(ref_type.key_kinds)
    # A name as `escaped_name` writes it.
    name = "([^/%]|%2[5F])+"

    def names(least: int) -> str:
        match least:
            case 0:
                return ""
            case 1:
                return f"(/{name})+"
            case _:
                return f"(/{name}){{{least},}}"

    def alternative(least: int, kinds: list[str]) -> str:
        start = kinds[0] if len(kinds) == 1 else f"({'|'.join(kinds)})"
        return f"{start}:{BARE_NAME_PATTERN}{names(least)}"

    alternatives = [alternative(least, kinds) for least, kinds in kinds_by_names.items()]
    return f"^{alternatives[0]}$" if len(alternatives) == 1 else f"^({'|'.join(alternatives)})$"


def key_schema(description: str, *ref_types: type[KeyedRef]) -> dict[str, str]:
    """The schema of a key of any of the reference types: one string, not a list of alternatives."""
    return {"type": "string", "pattern": key_pattern(*ref_types), "description": description}


def ref_from_key(value: object, handler: ValidatorFunctionWrapHandler) -> object:
    """For a union of reference types: a key becomes its reference, and the union then checks the kind."""
    match value:
        case str():
            return handler(parse_key(value))
        case _:
            return handler(value)


class SystemRef(KeyedRef):
    """A deployed data store or application that holds data."""

    key_kinds = "system"
    key_names = 0
    key_form = "system:<system>"

    kind: Literal["system"]
    system: ParsedBareName = Field(description="The bare name of a declared system, without 'system:'.")


class CodebaseRef(KeyedRef):
    """A repository or service that the organization writes and supports."""

    key_kinds = "codebase"
    key_names = 0
    key_form = "codebase:<codebase>"

    kind: Literal["codebase"]
    codebase: ParsedBareName = Field(description="The bare name of a declared codebase, without 'codebase:'.")


class DatasetRef(KeyedRef):
    """A collection of records that share fields: a table, a view, a file, a topic."""

    key_kinds = "dataset"
    key_names = 1
    key_form = "dataset:<system>/<name>/..."

    kind: Literal["dataset"]
    system: ParsedBareName = Field(description="The bare name of the declared system that holds it, without 'system:'.")
    path: Names = Field(description="The names that lead to the dataset inside its system, as the system spells them.")

    @property
    def container(self) -> SystemRef:
        return SystemRef(kind="system", system=self.system)


class FieldRef(KeyedRef):
    """One named value in the records of a dataset."""

    key_kinds = "field"
    key_names = 2
    key_form = "field:<system>/<dataset names>/<field>"

    kind: Literal["field"]
    system: ParsedBareName = Field(description="The bare name of the declared system that holds it, without 'system:'.")
    path: Names = Field(description="The path of the field's dataset.")
    field: Text

    @property
    def container(self) -> DatasetRef:
        return DatasetRef(kind="dataset", system=self.system, path=self.path)


class ConceptRef(KeyedRef):
    """A business idea, apart from where it is stored."""

    key_kinds = "concept"
    key_names = 0
    key_form = "concept:<concept>"

    kind: Literal["concept"]
    concept: ParsedBareName = Field(description="The bare name of a declared concept, without 'concept:'.")


class RuleRef(KeyedRef):
    """A condition on data."""

    key_kinds = "rule"
    key_names = 0
    key_form = "rule:<rule>"

    kind: Literal["rule"]
    rule: ParsedBareName = Field(description="The bare name of the rule, without 'rule:'.")


type HomeRef = Annotated[
    SystemRef | CodebaseRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key),
    WithJsonSchema(key_schema("system:<system> or codebase:<codebase>", SystemRef, CodebaseRef), mode="validation"),
]


class ProcessRef(KeyedRef):
    """A unit of logic that runs and reads or writes data. It is stored in a system or written in a codebase."""

    key_kinds = "process:(system|codebase)"
    key_names = 1
    key_form = "process:<system or codebase key>/<name>/..."

    kind: Literal["process"]
    home: HomeRef
    path: Names = Field(
        description=(
            "Stored in a database: its qualified name there, split at the dots, with the system as home. "
            "In code: each part of the file's path relative to the codebase, then the qualified name of the "
            "function or class as one name, with the codebase as home. A file that runs as a whole: its path alone. "
            "A file that creates a database routine declares the routine in the database."
        )
    )


type AnyRef = SystemRef | CodebaseRef | DatasetRef | FieldRef | ProcessRef | ConceptRef | RuleRef
type DataRef = Annotated[
    DatasetRef | FieldRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key),
    WithJsonSchema(key_schema("A dataset or field key.", DatasetRef, FieldRef), mode="validation"),
]
type ScopeRef = Annotated[
    SystemRef | DatasetRef | FieldRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key),
    WithJsonSchema(key_schema("A system, dataset or field key.", SystemRef, DatasetRef, FieldRef), mode="validation"),
]
type SubjectRef = Annotated[
    DatasetRef | FieldRef | ProcessRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key),
    WithJsonSchema(key_schema("A dataset, field or process key.", DatasetRef, FieldRef, ProcessRef), mode="validation"),
]
type Ref = Annotated[
    SystemRef | CodebaseRef | DatasetRef | FieldRef | ProcessRef | ConceptRef | RuleRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key),
    WithJsonSchema(
        key_schema(
            "A key of any kind.",
            SystemRef,
            CodebaseRef,
            DatasetRef,
            FieldRef,
            ProcessRef,
            ConceptRef,
            RuleRef,
        ),
        mode="validation",
    ),
]


def key_of(ref: Ref) -> str:
    """One line of text per thing, for files, messages and the index. `parse_key` reads it back."""

    def joined(*names: str) -> str:
        return "/".join(escaped_name(name) for name in names)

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


def parse_key(key: str) -> AnyRef:
    """
    The reference that `key_of` printed as this key. Only the exact form that `key_of` prints is accepted, so
    a name with whitespace at its start or end, or with '%' outside %25 and %2F, is refused.
    """

    def body(ref_type: type[KeyedRef]) -> str:
        """The key after its kind, once it matches the form of the reference type."""
        if re.fullmatch(key_pattern(ref_type), key) is None or any(part != part.strip() for part in key.split("/")):
            raise ValueError(f"must be {ref_type.key_form}")
        return key.split(":", 1)[1]

    def names(text: str) -> tuple[str, ...]:
        return tuple(unescaped_name(name) for name in text.split("/"))

    match key.split(":", 1)[0]:
        case "system":
            return SystemRef(kind="system", system=parse_bare_name(body(SystemRef)))
        case "codebase":
            return CodebaseRef(kind="codebase", codebase=parse_bare_name(body(CodebaseRef)))
        case "dataset":
            system, *path = names(body(DatasetRef))
            return DatasetRef(kind="dataset", system=parse_bare_name(system), path=tuple(path))
        case "field":
            system, *path, field = names(body(FieldRef))
            return FieldRef(kind="field", system=parse_bare_name(system), path=tuple(path), field=field)
        case "process":
            home_key, path = body(ProcessRef).split("/", 1)
            home_kind, home_name = home_key.split(":")
            match home_kind:
                case "system":
                    home = SystemRef(kind="system", system=parse_bare_name(home_name))
                case "codebase":
                    home = CodebaseRef(kind="codebase", codebase=parse_bare_name(home_name))
                case _:
                    raise ValueError(f"must be {ProcessRef.key_form}")
            return ProcessRef(kind="process", home=home, path=names(path))
        case "concept":
            return ConceptRef(kind="concept", concept=parse_bare_name(body(ConceptRef)))
        case "rule":
            return RuleRef(kind="rule", rule=parse_bare_name(body(RuleRef)))
        case _:
            raise ValueError(
                "must be a key that starts with system:, codebase:, dataset:, field:, process:, concept: or rule:"
            )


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
