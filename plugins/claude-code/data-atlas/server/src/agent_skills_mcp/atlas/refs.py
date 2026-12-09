import difflib
import re
import unicodedata
from typing import Annotated, ClassVar, Literal, NewType, Self, assert_never

from pydantic import (
    AfterValidator,
    Field,
    GetJsonSchemaHandler,
    ModelWrapValidatorHandler,
    ValidationError,
    ValidationInfo,
    ValidatorFunctionWrapHandler,
    WithJsonSchema,
    WrapValidator,
    field_validator,
    model_validator,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema

from agent_skills_mcp.atlas.base import (
    BARE_NAME_PATTERN,
    AtlasRecord,
    Names,
    OpenName,
    ParsedBareName,
    StoredRecord,
    Text,
    name_form,
    parse_bare_name,
)


class KeyedRef(AtlasRecord):
    """Ref that parses from key."""

    key_kinds: ClassVar[str]
    """Key start before the bare name, without capturing groups."""
    key_names: ClassVar[int]
    """Minimum names after the bare name."""
    key_form: ClassVar[str]
    """Key form. Schema description and error text."""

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
    """Escape % and /."""
    return name.replace("%", "%25").replace("/", "%2F")


def unescaped_name(text: str) -> str:
    """Reverse `escaped_name`."""
    return re.sub("%25|%2F", lambda escape: "%" if escape.group() == "%25" else "/", text)


def key_pattern(*ref_types: type[KeyedRef]) -> str:
    """Shared key regex."""
    kinds_by_names: dict[int, list[str]] = {}
    for ref_type in ref_types:
        kinds_by_names.setdefault(ref_type.key_names, []).append(ref_type.key_kinds)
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
    """One string schema. The server parses each key, so the schema names the form and leaves out the pattern."""
    return {"type": "string", "description": description}


def ref_from_key(value: object, handler: ValidatorFunctionWrapHandler) -> object:
    """Key to ref."""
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


class NamespaceRef(KeyedRef):
    """A database, schema or folder inside a system, holding datasets."""

    key_kinds = "namespace"
    key_names = 1
    key_form = "namespace:<system>/<name>/..."

    kind: Literal["namespace"]
    system: ParsedBareName
    path: Names

    @property
    def container(self) -> "SystemRef | NamespaceRef":
        match self.path:
            case (_,):
                return SystemRef(kind="system", system=self.system)
            case _:
                return NamespaceRef(kind="namespace", system=self.system, path=self.path[:-1])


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

    @property
    def namespace(self) -> NamespaceRef | None:
        """The namespace its path names, if any. Need not be declared."""
        return NamespaceRef(kind="namespace", system=self.system, path=self.path[:-1]) if len(self.path) > 1 else None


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


def concept_name(value: str, info: ValidationInfo) -> str:
    """
    The name of a concept in its key form: the name in NFC and case folded, with each run of blanks, `-` and `_`
    one `-`, and none at the ends. Letters, digits and other characters of any script stay, so "Order Value",
    "order_value" and "order-value" are one concept. A bare name is in its key form. A stored name is read as
    written.
    """
    if isinstance(info.context, StoredRecord):
        return value
    form = name_form(value).replace("_", "-")
    if not form:
        raise ValueError("must hold a character that is not blank")
    return form


class ConceptRef(KeyedRef):
    """A business idea, apart from where it is stored."""

    key_kinds = "concept"
    key_names = 0
    key_form = "concept:<concept>"

    kind: Literal["concept"]
    concept: Annotated[str, AfterValidator(concept_name)] = Field(
        description="The name of a concept, without 'concept:', as written, such as 'Order Value', or in its key "
        "form, such as order-value: letter case, blanks, '-' and '_' do not tell two concepts apart."
    )


class GlossaryRef(KeyedRef):
    """A vocabulary for one domain."""

    key_kinds = "glossary"
    key_names = 0
    key_form = "glossary:<glossary>"

    kind: Literal["glossary"]
    glossary: ParsedBareName = Field(description="The bare name of a declared glossary, without 'glossary:'.")


class CategoryRef(KeyedRef):
    """A group of terms in one glossary."""

    key_kinds = "category"
    key_names = 1
    key_form = "category:<glossary>/<category>"

    kind: Literal["category"]
    glossary: ParsedBareName = Field(description="The bare name of the glossary that holds it, without 'glossary:'.")
    category: ParsedBareName = Field(description="The bare name of the category in its glossary.")

    @property
    def container(self) -> GlossaryRef:
        return GlossaryRef(kind="glossary", glossary=self.glossary)


class ClassificationRef(KeyedRef):
    """A label that can be put on a term or an asset."""

    key_kinds = "classification"
    key_names = 0
    key_form = "classification:<classification>"

    kind: Literal["classification"]
    classification: ParsedBareName = Field(
        description="The bare name of a declared classification, without 'classification:'."
    )


PersonName = NewType("PersonName", str)


def person_name(spoken: str) -> PersonName:
    """
    The name in a person key of a name as people speak it: its words in NFC and case folded, of any script, with
    `-` between them, and `%`, `/` and `-` inside a word written `%25`, `%2F` and `%2D`. Two names give one person
    name only when they differ in nothing but letter case, blanks and Unicode composition.
    """
    words = unicodedata.normalize("NFC", unicodedata.normalize("NFC", spoken).casefold()).split()
    if not words:
        raise ValueError("must hold a character that is not blank")
    return PersonName("-".join(word.replace("%", "%25").replace("/", "%2F").replace("-", "%2D") for word in words))


def parse_person_name(value: str) -> PersonName:
    """A person name is the person name of the words that it writes. A bare name is one."""
    escapes = {"%25": "%", "%2F": "/", "%2D": "-"}
    spoken = " ".join(re.sub("%25|%2F|%2D", lambda escape: escapes[escape.group()], word) for word in value.split("-"))
    if person_name(spoken) != value:
        raise ValueError(
            "must be the words of a name in lower case joined by '-', with '%', '/' and '-' inside a word written "
            "'%25', '%2F' and '%2D', without the prefix 'person:'"
        )
    return PersonName(value)


class PersonRef(KeyedRef):
    """A person who speaks in a source, such as a transcript."""

    key_kinds = "person"
    key_names = 0
    key_form = "person:<person>"

    kind: Literal["person"]
    person: Annotated[PersonName, AfterValidator(parse_person_name)] = Field(
        description="The name of a declared person, without 'person:': its words in lower case, of any script, "
        "joined by '-'."
    )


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
    """Code that reads or writes data."""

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


def known_key_forms() -> dict[str, str]:
    """The key form of each known kind, by the kind."""
    return {
        ref_type.key_form.split(":", 1)[0]: ref_type.key_form
        for ref_type in (
            SystemRef,
            CodebaseRef,
            NamespaceRef,
            DatasetRef,
            FieldRef,
            ProcessRef,
            ConceptRef,
            RuleRef,
            GlossaryRef,
            CategoryRef,
            ClassificationRef,
            PersonRef,
        )
    }


class OpenRef(KeyedRef):
    """
    An element of a kind that no known kind fits. Its kind name and its name are in the one form of a name. A kind
    name that is the kind of a known element is refused.
    """

    key_form = "<kind>:<name>"

    kind: Literal["open"]
    element_kind: OpenName = Field(description="The kind name, in short lowercase words.")
    name: OpenName

    @field_validator("element_kind")
    @classmethod
    def not_a_known_kind(cls, value: str, info: ValidationInfo) -> str:
        if isinstance(info.context, StoredRecord):
            return value
        known = known_key_forms()
        if value in known:
            raise ValueError(f"{value} is a known kind: use its key {known[value]}")
        return value


def escaped_kind(kind: str) -> str:
    """Escape %, / and the : that ends a kind."""
    return escaped_name(kind).replace(":", "%3A")


def unescaped_kind(text: str) -> str:
    """Reverse `escaped_kind`."""
    escapes = {"%25": "%", "%2F": "/", "%3A": ":"}
    return re.sub("%25|%2F|%3A", lambda escape: escapes[escape.group()], text)


def open_ref(kind: str, name: str) -> OpenRef:
    """The open element of the kind name and the name of a key, each in its form, with a problem as one line."""
    try:
        return OpenRef(kind="open", element_kind=unescaped_kind(kind), name=unescaped_name(name))
    except ValidationError as error:
        problems = (
            f"{'.'.join(str(part) for part in detail['loc'])} {str(detail['msg']).removeprefix('Value error, ')}"
            for detail in error.errors()
        )
        raise ValueError(f"must be {OpenRef.key_form}: {'; '.join(problems)}") from error


type AnyRef = (
    SystemRef
    | CodebaseRef
    | NamespaceRef
    | DatasetRef
    | FieldRef
    | ProcessRef
    | ConceptRef
    | RuleRef
    | GlossaryRef
    | CategoryRef
    | ClassificationRef
    | PersonRef
    | OpenRef
)
type DataRef = Annotated[
    DatasetRef | FieldRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key),
    WithJsonSchema(key_schema("A dataset or field key.", DatasetRef, FieldRef), mode="validation"),
]
type ScopeRef = Annotated[
    SystemRef | NamespaceRef | DatasetRef | FieldRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key),
    WithJsonSchema(
        key_schema("A system, namespace, dataset or field key.", SystemRef, NamespaceRef, DatasetRef, FieldRef),
        mode="validation",
    ),
]
type OwnedRef = Annotated[
    SystemRef | DatasetRef | CodebaseRef | OpenRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key),
    WithJsonSchema(
        key_schema("A system, dataset, codebase or open element key.", SystemRef, DatasetRef, CodebaseRef, OpenRef),
        mode="validation",
    ),
]
type ClassifiedRef = Annotated[
    ConceptRef | SystemRef | NamespaceRef | DatasetRef | FieldRef | OpenRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key),
    WithJsonSchema(
        key_schema(
            "A concept, system, namespace, dataset, field or open element key.",
            ConceptRef,
            SystemRef,
            NamespaceRef,
            DatasetRef,
            FieldRef,
            OpenRef,
        ),
        mode="validation",
    ),
]
type SubjectRef = Annotated[
    DatasetRef | FieldRef | ProcessRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key),
    WithJsonSchema(key_schema("A dataset, field or process key.", DatasetRef, FieldRef, ProcessRef), mode="validation"),
]
type Ref = Annotated[
    SystemRef
    | CodebaseRef
    | NamespaceRef
    | DatasetRef
    | FieldRef
    | ProcessRef
    | ConceptRef
    | RuleRef
    | GlossaryRef
    | CategoryRef
    | ClassificationRef
    | PersonRef
    | OpenRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key),
    WithJsonSchema(
        key_schema(
            "A key of any kind.",
            SystemRef,
            CodebaseRef,
            NamespaceRef,
            DatasetRef,
            FieldRef,
            ProcessRef,
            ConceptRef,
            RuleRef,
            GlossaryRef,
            CategoryRef,
            ClassificationRef,
            PersonRef,
            OpenRef,
        ),
        mode="validation",
    ),
]
type NamedRef = Annotated[
    SystemRef
    | CodebaseRef
    | NamespaceRef
    | DatasetRef
    | FieldRef
    | ProcessRef
    | ConceptRef
    | RuleRef
    | GlossaryRef
    | CategoryRef
    | PersonRef
    | OpenRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key),
    WithJsonSchema(
        key_schema(
            "Any key but a classification.",
            SystemRef,
            CodebaseRef,
            NamespaceRef,
            DatasetRef,
            FieldRef,
            ProcessRef,
            ConceptRef,
            RuleRef,
            GlossaryRef,
            CategoryRef,
            PersonRef,
            OpenRef,
        ),
        mode="validation",
    ),
]
"""A thing that takes names and descriptions. A classification takes its name and description in its declaration."""


def key_of(ref: Ref) -> str:
    """Inverse of parse_key."""

    def joined(*names: str) -> str:
        return "/".join(escaped_name(name) for name in names)

    match ref:
        case SystemRef():
            return f"system:{ref.system}"
        case CodebaseRef():
            return f"codebase:{ref.codebase}"
        case NamespaceRef():
            return f"namespace:{joined(ref.system, *ref.path)}"
        case DatasetRef():
            return f"dataset:{joined(ref.system, *ref.path)}"
        case FieldRef():
            return f"field:{joined(ref.system, *ref.path, ref.field)}"
        case ProcessRef():
            return f"process:{key_of(ref.home)}/{joined(*ref.path)}"
        case ConceptRef():
            return f"concept:{escaped_name(ref.concept)}"
        case RuleRef():
            return f"rule:{ref.rule}"
        case GlossaryRef():
            return f"glossary:{ref.glossary}"
        case CategoryRef():
            return f"category:{ref.glossary}/{ref.category}"
        case ClassificationRef():
            return f"classification:{ref.classification}"
        case PersonRef():
            return f"person:{ref.person}"
        case OpenRef():
            return f"{escaped_kind(ref.element_kind)}:{escaped_name(ref.name)}"
        case _:
            assert_never(ref)


def parse_key(key: str) -> AnyRef:
    """Strict inverse of key_of."""

    def body(ref_type: type[KeyedRef]) -> str:
        """The key after its kind."""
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
        case "namespace":
            system, *path = names(body(NamespaceRef))
            return NamespaceRef(kind="namespace", system=parse_bare_name(system), path=tuple(path))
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
            return ConceptRef(kind="concept", concept=unescaped_name(key.split(":", 1)[1]))
        case "rule":
            return RuleRef(kind="rule", rule=parse_bare_name(body(RuleRef)))
        case "glossary":
            return GlossaryRef(kind="glossary", glossary=parse_bare_name(body(GlossaryRef)))
        case "category":
            match body(CategoryRef).split("/"):
                case [glossary, category]:
                    return CategoryRef(
                        kind="category", glossary=parse_bare_name(glossary), category=parse_bare_name(category)
                    )
                case _:
                    raise ValueError(f"must be {CategoryRef.key_form}")
        case "classification":
            return ClassificationRef(kind="classification", classification=parse_bare_name(body(ClassificationRef)))
        case "person":
            return PersonRef(kind="person", person=parse_person_name(key.split(":", 1)[1]))
        case _ if ":" in key:
            kind, name = key.split(":", 1)
            return open_ref(kind, name)
        case _:
            raise ValueError(
                "must be a key: a kind, ':' and a name, such as dataset:<system>/<name>/... or, for an element of a "
                f"kind that no known kind fits, {OpenRef.key_form}"
            )


def container_of(ref: Ref) -> SystemRef | CodebaseRef | NamespaceRef | DatasetRef | GlossaryRef | None:
    """The thing to declare first."""
    match ref:
        case NamespaceRef() | DatasetRef() | FieldRef() | CategoryRef():
            return ref.container
        case ProcessRef():
            return ref.home
        case (
            SystemRef()
            | CodebaseRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | ClassificationRef()
            | PersonRef()
            | OpenRef()
        ):
            return None
        case _:
            assert_never(ref)


def name_of(ref: Ref) -> str:
    """The last name of the thing."""
    match ref:
        case SystemRef():
            return ref.system
        case CodebaseRef():
            return ref.codebase
        case NamespaceRef() | DatasetRef() | ProcessRef():
            return ref.path[-1]
        case FieldRef():
            return ref.field
        case ConceptRef():
            return ref.concept
        case RuleRef():
            return ref.rule
        case GlossaryRef():
            return ref.glossary
        case CategoryRef():
            return ref.category
        case ClassificationRef():
            return ref.classification
        case PersonRef():
            return ref.person
        case OpenRef():
            return ref.name
        case _:
            assert_never(ref)


def enclosing_of(ref: Ref) -> SystemRef | NamespaceRef | DatasetRef | None:
    """The nearest thing the key path puts it in: a dataset's namespace when its path has one. Need not be declared."""
    match ref:
        case DatasetRef():
            return ref.namespace or ref.container
        case NamespaceRef() | FieldRef():
            return ref.container
        case ProcessRef(home=SystemRef() as home):
            return home
        case (
            SystemRef()
            | CodebaseRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | ClassificationRef()
            | PersonRef()
            | ProcessRef()
            | OpenRef()
        ):
            return None
        case _:
            assert_never(ref)


def kind_name(ref: AnyRef) -> str:
    """The kind of a thing: its known kind, or the kind name of an open element."""
    match ref:
        case OpenRef():
            return ref.element_kind
        case (
            SystemRef()
            | CodebaseRef()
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
            return ref.kind
        case _:
            assert_never(ref)


def known_kind_hint(ref: AnyRef) -> str | None:
    """
    When the kind name of an open element is close to a known kind, as a misspelling is, the clause that names the
    known kind and its key form. The key stays an open element. None for any other reference.
    """
    match ref:
        case OpenRef(element_kind=kind):
            forms = known_key_forms()
            close = difflib.get_close_matches(kind, list(forms), n=1, cutoff=0.8)
            if not close:
                return None
            return f"the kind {kind} is close to the known kind {close[0]}, whose key form is {forms[close[0]]}"
        case (
            SystemRef()
            | CodebaseRef()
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
            return None
        case _:
            assert_never(ref)
