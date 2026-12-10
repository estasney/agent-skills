import difflib
import re
import unicodedata
from collections.abc import Callable
from contextvars import ContextVar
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
    AtlasRecord,
    BareName,
    Names,
    OpenName,
    StoredRecord,
    Text,
    bare_name_form,
    name_form,
)
from agent_skills_mcp.models.base import parse_slug


class KeyedRef(AtlasRecord):
    """Ref that parses from key."""

    key_form: ClassVar[str]
    """Key form. Schema description and error text."""
    key_words: ClassVar[str]
    """The key form in words, for a problem that a small model can act on."""

    @model_validator(mode="wrap")
    @classmethod
    def from_key(cls, value: object, handler: ModelWrapValidatorHandler[Self], info: ValidationInfo) -> Self:
        match value, info.context:
            case str(), StoredRecord():
                ref = stored_ref(value)
            case str(), _:
                ref = parse_key(value)
            case _:
                return handler(value)
        if isinstance(ref, cls):
            return ref
        raise ValueError(f"must be {cls.key_form}, {cls.key_words}, not the key of a {kind_name(ref)}")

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


def key_schema(description: str, *ref_types: type[KeyedRef]) -> dict[str, str]:
    """One string schema. The server parses each key, so the schema names the form and leaves out the pattern."""
    return {"type": "string", "description": description}


def ref_from_key(
    *ref_types: type[KeyedRef],
) -> Callable[[object, ValidatorFunctionWrapHandler, ValidationInfo], object]:
    """
    The validator of a union of references: a key becomes the reference of one of `ref_types`. A key of another
    kind is refused in words that name the key forms of `ref_types`, as a single reference type refuses it.
    """

    def from_key(value: object, handler: ValidatorFunctionWrapHandler, info: ValidationInfo) -> object:
        match value, info.context:
            case str(), StoredRecord():
                return handler(stored_ref(value))
            case str(), _:
                ref = parse_key(value)
                if type(ref) not in ref_types:
                    forms = " or ".join(ref_type.key_form for ref_type in ref_types)
                    raise ValueError(f"must be {forms}, not the key of a {kind_name(ref)}")
                return handler(ref)
            case _:
                return handler(value)

    return from_key


earlier_keys: ContextVar[frozenset[str]] = ContextVar("earlier_keys", default=frozenset())
"""
The keys that an earlier version stored (table `earlier_key`), set by the server for the length of one tool call.
Pydantic reads the arguments of a tool before the tool runs and takes no validation context from it, so the keys
reach the name validator this way.
"""


def earlier_forms(written: str) -> tuple[str, ...]:
    """
    The names that earlier versions made of a written name, in the order that resolution tries them: the concept
    form that kept ':', then the slug of tracking and of bare names, lowercase letters and digits with each other run
    one '-'. The name of an earlier key is its own first form.
    """
    try:
        slug = (parse_slug(written),)
    except ValueError:
        slug = ()
    return (name_form(written).replace("_", "-"), *slug)


def bare_name(value: str, info: ValidationInfo) -> BareName:
    """
    A name that a key holds whole. A stored name is read as written; a name that a caller writes is read by
    `written_bare_name`. The field name is the kind of the name.
    """
    match info.context:
        case StoredRecord():
            return BareName(value)
        case _:
            glossary = info.data.get("glossary") if info.field_name == "category" else None
            return written_bare_name(value, str(info.field_name), None if glossary is None else str(glossary))


def written_bare_name(value: str, kind: str, glossary: str | None) -> BareName:
    """
    A name that a caller writes, put in its key form (`bare_name_form`), so that "Single Row", "single_row" and
    "single-row" are one name. Only a name that holds no character but blanks, '-', '_' and ':', or that the caller
    writes with the prefix of its own kind, a colon and no blank after it, is refused. The name means the element of
    an earlier key (`earlier_keys`) that one of its earlier forms gives, else its key form. `glossary`: the glossary
    of a category name.
    """
    form = bare_name_form(value)
    if not form:
        raise ValueError(
            "holds nothing once blanks, '-', '_' and ':' are dropped: write a name with a letter or a digit"
        )
    prefix, colon, rest = value.strip().partition(":")
    if colon and rest[:1].strip() and prefix.casefold() == kind and bare_name_form(rest):
        raise ValueError(f"must be the name alone, without the prefix '{prefix}:'")
    earlier = earlier_keys.get()
    if not earlier:
        return BareName(form)
    container = "" if glossary is None else f"{escaped_name(glossary)}/"
    return BareName(
        next((name for name in earlier_forms(value) if f"{kind}:{container}{escaped_name(name)}" in earlier), form)
    )


type KeyName = Annotated[BareName, AfterValidator(bare_name)]


class SystemRef(KeyedRef):
    """A deployed data store or application that holds data."""

    key_form = "system:<system>"
    key_words = "'system:' and the name of the system as written"

    kind: Literal["system"]
    system: KeyName = Field(description="The name of a declared system as written, without 'system:'.")


class CodebaseRef(KeyedRef):
    """A repository or service that the organization writes and supports."""

    key_form = "codebase:<codebase>"
    key_words = "'codebase:' and the name of the codebase as written"

    kind: Literal["codebase"]
    codebase: KeyName = Field(description="The name of a declared codebase as written, without 'codebase:'.")


class PartRef(KeyedRef):
    """A part of a codebase: the files below its path prefixes, with one role in the source."""

    key_form = "part:<codebase>/<part>"
    key_words = "'part:', the name of its codebase, '/' and the name of the part, each as written"

    kind: Literal["part"]
    codebase: KeyName = Field(description="The name of the declared codebase that holds it, without 'codebase:'.")
    part: KeyName = Field(description="The name of the part in its codebase, as written.")

    @property
    def container(self) -> CodebaseRef:
        return CodebaseRef(kind="codebase", codebase=self.codebase)


class NamespaceRef(KeyedRef):
    """A database, schema or folder inside a system, holding datasets."""

    key_form = "namespace:<system>/<name>/..."
    key_words = "'namespace:', the name of its system, then each name of its path in the system, each after '/'"

    kind: Literal["namespace"]
    system: KeyName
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

    key_form = "dataset:<system>/<name>/..."
    key_words = "'dataset:', the name of its system, then each name of its path in the system, each after '/'"

    kind: Literal["dataset"]
    system: KeyName = Field(description="The name of the declared system that holds it, without 'system:'.")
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

    key_form = "field:<system>/<dataset names>/<field>"
    key_words = (
        "'field:', the name of its system, each name of the path of its dataset, then the name of the field, each "
        "after '/'"
    )

    kind: Literal["field"]
    system: KeyName = Field(description="The name of the declared system that holds it, without 'system:'.")
    path: Names = Field(description="The path of the field's dataset.")
    field: Text

    @property
    def container(self) -> DatasetRef:
        return DatasetRef(kind="dataset", system=self.system, path=self.path)


class ConceptRef(KeyedRef):
    """A business idea, apart from where it is stored."""

    key_form = "concept:<concept>"
    key_words = "'concept:' and the name of the concept as written"

    kind: Literal["concept"]
    concept: KeyName = Field(
        description="The name of a concept, without 'concept:', as written, such as 'Order Value', or in its key "
        "form, such as order-value: letter case, blanks, '-' and '_' do not tell two concepts apart."
    )


class GlossaryRef(KeyedRef):
    """A vocabulary for one domain."""

    key_form = "glossary:<glossary>"
    key_words = "'glossary:' and the name of the glossary as written"

    kind: Literal["glossary"]
    glossary: KeyName = Field(description="The name of a declared glossary as written, without 'glossary:'.")


class CategoryRef(KeyedRef):
    """A group of terms in one glossary."""

    key_form = "category:<glossary>/<category>"
    key_words = "'category:', the name of its glossary, '/' and the name of the category, each as written"

    kind: Literal["category"]
    glossary: KeyName = Field(description="The name of the glossary that holds it, without 'glossary:'.")
    category: KeyName = Field(description="The name of the category in its glossary, as written.")

    @property
    def container(self) -> GlossaryRef:
        return GlossaryRef(kind="glossary", glossary=self.glossary)


class ClassificationRef(KeyedRef):
    """A label that can be put on a term or an asset."""

    key_form = "classification:<classification>"
    key_words = "'classification:' and the name of the classification as written"

    kind: Literal["classification"]
    classification: KeyName = Field(
        description="The name of a declared classification as written, without 'classification:'."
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

    key_form = "person:<person>"
    key_words = "'person:' and the words of the name of the person in lower case, joined by '-'"

    kind: Literal["person"]
    person: Annotated[PersonName, AfterValidator(parse_person_name)] = Field(
        description="The name of a declared person, without 'person:': its words in lower case, of any script, "
        "joined by '-'."
    )


class RuleRef(KeyedRef):
    """A condition on data."""

    key_form = "rule:<rule>"
    key_words = "'rule:' and the name of the rule as written, such as the name of a constraint"

    kind: Literal["rule"]
    rule: KeyName = Field(description="The name of the rule as written, such as a constraint name, without 'rule:'.")


type HomeRef = Annotated[
    SystemRef | CodebaseRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key(SystemRef, CodebaseRef)),
    WithJsonSchema(key_schema("system:<system> or codebase:<codebase>", SystemRef, CodebaseRef), mode="validation"),
]


class ProcessRef(KeyedRef):
    """Code that reads or writes data."""

    key_form = "process:<system or codebase key>/<name>/..."
    key_words = (
        "'process:', the key of its home, system:<system> or codebase:<codebase>, then each name of its path, each "
        "after '/'"
    )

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
            PartRef,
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
    key_words = "its kind name in plain words, ':' and its name"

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


type AnyRef = (
    SystemRef
    | CodebaseRef
    | PartRef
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
    WrapValidator(ref_from_key(DatasetRef, FieldRef)),
    WithJsonSchema(key_schema("A dataset or field key.", DatasetRef, FieldRef), mode="validation"),
]
type ScopeRef = Annotated[
    SystemRef | NamespaceRef | DatasetRef | FieldRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key(SystemRef, NamespaceRef, DatasetRef, FieldRef)),
    WithJsonSchema(
        key_schema("A system, namespace, dataset or field key.", SystemRef, NamespaceRef, DatasetRef, FieldRef),
        mode="validation",
    ),
]
type OwnedRef = Annotated[
    SystemRef | DatasetRef | CodebaseRef | OpenRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key(SystemRef, DatasetRef, CodebaseRef, OpenRef)),
    WithJsonSchema(
        key_schema("A system, dataset, codebase or open element key.", SystemRef, DatasetRef, CodebaseRef, OpenRef),
        mode="validation",
    ),
]
type ElementHomeRef = Annotated[
    SystemRef | NamespaceRef | DatasetRef | ProcessRef | OpenRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key(SystemRef, NamespaceRef, DatasetRef, ProcessRef, OpenRef)),
    WithJsonSchema(
        key_schema(
            "A system, namespace, dataset, process or open element key, such as the routine of a parameter.",
            SystemRef,
            NamespaceRef,
            DatasetRef,
            ProcessRef,
            OpenRef,
        ),
        mode="validation",
    ),
]
type InputRef = Annotated[
    FieldRef | OpenRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key(FieldRef, OpenRef)),
    WithJsonSchema(
        key_schema("A field key, or the key of an open element such as a routine parameter.", FieldRef, OpenRef),
        mode="validation",
    ),
]
type ClassifiedRef = Annotated[
    ConceptRef | SystemRef | NamespaceRef | DatasetRef | FieldRef | OpenRef,
    Field(discriminator="kind"),
    WrapValidator(ref_from_key(ConceptRef, SystemRef, NamespaceRef, DatasetRef, FieldRef, OpenRef)),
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
type Ref = Annotated[
    SystemRef
    | CodebaseRef
    | PartRef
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
    WrapValidator(
        ref_from_key(
            SystemRef,
            CodebaseRef,
            PartRef,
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
        )
    ),
    WithJsonSchema(
        key_schema(
            "A key of any kind.",
            SystemRef,
            CodebaseRef,
            PartRef,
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
    | PartRef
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
    WrapValidator(
        ref_from_key(
            SystemRef,
            CodebaseRef,
            PartRef,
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
        )
    ),
    WithJsonSchema(
        key_schema(
            "Any key but a classification.",
            SystemRef,
            CodebaseRef,
            PartRef,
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
            return f"system:{joined(ref.system)}"
        case CodebaseRef():
            return f"codebase:{joined(ref.codebase)}"
        case PartRef():
            return f"part:{joined(ref.codebase, ref.part)}"
        case NamespaceRef():
            return f"namespace:{joined(ref.system, *ref.path)}"
        case DatasetRef():
            return f"dataset:{joined(ref.system, *ref.path)}"
        case FieldRef():
            return f"field:{joined(ref.system, *ref.path, ref.field)}"
        case ProcessRef():
            return f"process:{key_of(ref.home)}/{joined(*ref.path)}"
        case ConceptRef():
            return f"concept:{joined(ref.concept)}"
        case RuleRef():
            return f"rule:{joined(ref.rule)}"
        case GlossaryRef():
            return f"glossary:{joined(ref.glossary)}"
        case CategoryRef():
            return f"category:{joined(ref.glossary, ref.category)}"
        case ClassificationRef():
            return f"classification:{joined(ref.classification)}"
        case PersonRef():
            return f"person:{ref.person}"
        case OpenRef():
            return f"{escaped_kind(ref.element_kind)}:{escaped_name(ref.name)}"
        case _:
            assert_never(ref)


def corrected_key(key: str) -> str:
    """
    The key that the server makes of a key that breaks only the written form: the kind and the kind of a home in
    lower case, the prefix of its own kind dropped from a name that holds one (the system of a namespace, a dataset
    or a field, the glossary and the category of a category) and no other part of a name, each name without blanks
    at its ends, each escape in upper case, each other '%' written '%25', no empty name, and the
    names of a kind that holds one name joined with '%2F'. A key without a colon stays.
    """

    def fixed(names: list[str]) -> list[str]:
        decoded = (re.sub("%25|%2[Ff]", lambda escape: "%" if escape.group() == "%25" else "/", name) for name in names)
        return [escaped_name(name.strip()) for name in decoded if name.strip()]

    written_kind, colon, body = key.partition(":")
    kind = written_kind.strip().casefold() if written_kind.strip().casefold() in known_key_forms() else written_kind

    def unprefixed(name: str, own: str) -> str:
        prefix, colon, rest = name.partition(":")
        return rest if colon and prefix.strip().casefold() == own else name

    match kind:
        case _ if not colon:
            return key
        case "process":
            home, separator, path = body.partition("/")
            home_kind, home_colon, home_name = home.partition(":")
            written_home = f"{home_kind.strip().casefold()}{home_colon}{home_name}"
            return f"process:{written_home}{separator}{'/'.join(fixed(path.split('/')))}" if separator else key
        case "system" | "codebase" | "rule" | "glossary" | "classification":
            return f"{kind}:{'%2F'.join(fixed(unprefixed(body, kind).split('/')))}"
        case "part":
            codebase, *names = body.split("/")
            return f"part:{'/'.join(fixed([unprefixed(codebase, 'codebase'), *(unprefixed(name, kind) for name in names)]))}"
        case "category":
            glossary, *names = body.split("/")
            return f"category:{'/'.join(fixed([unprefixed(glossary, 'glossary'), *(unprefixed(name, kind) for name in names)]))}"
        case "namespace" | "dataset" | "field":
            return f"{kind}:{'/'.join(fixed(unprefixed(body, 'system').split('/')))}"
        case _:
            return f"{kind}:{'/'.join(fixed(unprefixed(body, kind).split('/')))}"


def parse_key(key: str) -> AnyRef:
    """
    Inverse of key_of. A problem states the key form in words and, when `corrected_key` makes a key that reads, that
    key.
    """
    try:
        return exact_ref(key, None)
    except ValueError as error:
        corrected = corrected_key(key)
        if corrected == key:
            raise
        try:
            exact_ref(corrected, None)
        except ValueError:
            raise error from None
        raise ValueError(f"{error}; the corrected key is {corrected}") from error


def problem_words(kind: str, message: str) -> str:
    """The problem of a name of a key in words: a name that is empty or blank, else the message of the reference."""
    match kind:
        case "string_too_short" | "too_short":
            return "a name is empty: write a name with a letter or a digit"
        case _:
            return message.removeprefix("Value error, ")


def stored_ref(key: str) -> AnyRef:
    """The reference of a key that the store holds, read as stored, whatever version stored it."""
    return exact_ref(key, StoredRecord())


def built[R: KeyedRef](ref_type: type[R], kind: str, fields: dict[str, object], context: StoredRecord | None) -> R:
    """
    The reference of the names of a key. A problem of a name is the problem that the same reference written as an
    object gives, after the key form in words.
    """
    try:
        return ref_type.model_validate({"kind": kind, **fields}, context=context)
    except ValidationError as error:
        problems = (
            f"{'.'.join(str(part) for part in detail['loc'])} {problem_words(detail['type'], str(detail['msg']))}"
            for detail in error.errors()
        )
        raise ValueError(f"must be {ref_type.key_form}, {ref_type.key_words}: {'; '.join(problems)}") from error


def exact_ref(key: str, context: StoredRecord | None) -> AnyRef:
    """
    The reference of a key in the form that key_of prints. A name that a key holds whole is taken as written, and
    blanks at the ends of a name are dropped. A key of a stored record (`context`) is read as stored.
    """

    def names(ref_type: type[KeyedRef], text: str, least: int, most: int | None = None) -> tuple[str, ...]:
        """
        The names of the text after the kind: escapes only of '%' and '/'. Blanks at the ends of a name are dropped,
        as the object form drops them, and the reference itself refuses an empty name, so both forms give one message.
        """
        parts = [part.strip() for part in text.split("/")]
        match most:
            case 1 if len(parts) > 1:
                count = ("it holds one name: write '/' inside the name as '%2F'",)
            case int() if len(parts) > most:
                count = (f"it holds at most {most} names: write '/' inside a name as '%2F'",)
            case _ if len(parts) < least:
                count = (f"it needs {least} names or more",)
            case _:
                count = ()
        problems = [
            *count,
            *(
                ("'%' stands outside an escape: write '%' as '%25' and '/' inside a name as '%2F'",)
                if any(re.fullmatch("([^%]|%2[5F])*", part) is None for part in parts)
                else ()
            ),
        ]
        if problems:
            raise ValueError(f"must be {ref_type.key_form}, {ref_type.key_words}: {'; '.join(problems)}")
        return tuple(unescaped_name(part) for part in parts)

    kind, colon, body = key.partition(":")
    match kind:
        case _ if not colon:
            raise ValueError(
                "must be a key: a kind, ':' and a name, such as dataset:<system>/<name>/... or, for an element of a "
                f"kind that no known kind fits, {OpenRef.key_form}"
            )
        case _ if kind != kind.casefold() and kind.casefold() in known_key_forms():
            raise ValueError(f"must be {known_key_forms()[kind.casefold()]}: the kind is written in lower case")
        case "system":
            (system,) = names(SystemRef, body, 1, 1)
            return built(SystemRef, kind, {"system": system}, context)
        case "codebase":
            (codebase,) = names(CodebaseRef, body, 1, 1)
            return built(CodebaseRef, kind, {"codebase": codebase}, context)
        case "part":
            codebase, part = names(PartRef, body, 2, 2)
            return built(PartRef, kind, {"codebase": codebase, "part": part}, context)
        case "namespace":
            system, *path = names(NamespaceRef, body, 2)
            return built(NamespaceRef, kind, {"system": system, "path": path}, context)
        case "dataset":
            system, *path = names(DatasetRef, body, 2)
            return built(DatasetRef, kind, {"system": system, "path": path}, context)
        case "field":
            system, *path, field = names(FieldRef, body, 3)
            return built(FieldRef, kind, {"system": system, "path": path, "field": field}, context)
        case "process":
            home_key, separator, path = body.partition("/")
            match home_key.partition(":"):
                case ("system" | "codebase", ":", _) if separator:
                    home = exact_ref(home_key, context)
                case ("system" | "codebase", ":", _):
                    raise ValueError(
                        f"must be {ProcessRef.key_form}, {ProcessRef.key_words}: it needs a name after its home"
                    )
                case (home_kind, ":", _) if home_kind.casefold() in ("system", "codebase"):
                    raise ValueError(
                        f"must be {ProcessRef.key_form}, {ProcessRef.key_words}: the kind of its home is written in "
                        "lower case"
                    )
                case _:
                    raise ValueError(f"must be {ProcessRef.key_form}, {ProcessRef.key_words}")
            return built(ProcessRef, kind, {"home": home, "path": names(ProcessRef, path, 1)}, context)
        case "concept":
            return built(ConceptRef, kind, {"concept": unescaped_name(body)}, context)
        case "rule":
            (rule,) = names(RuleRef, body, 1, 1)
            return built(RuleRef, kind, {"rule": rule}, context)
        case "glossary":
            (glossary,) = names(GlossaryRef, body, 1, 1)
            return built(GlossaryRef, kind, {"glossary": glossary}, context)
        case "category":
            glossary, category = names(CategoryRef, body, 2, 2)
            return built(CategoryRef, kind, {"glossary": glossary, "category": category}, context)
        case "classification":
            (classification,) = names(ClassificationRef, body, 1, 1)
            return built(ClassificationRef, kind, {"classification": classification}, context)
        case "person":
            return built(PersonRef, kind, {"person": body}, context)
        case _:
            return built(OpenRef, "open", {"element_kind": unescaped_kind(kind), "name": unescaped_name(body)}, context)


def container_of(ref: Ref) -> SystemRef | CodebaseRef | NamespaceRef | DatasetRef | GlossaryRef | None:
    """The thing to declare first."""
    match ref:
        case PartRef() | NamespaceRef() | DatasetRef() | FieldRef() | CategoryRef():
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
        case PartRef():
            return ref.part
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


def path_containers(ref: Ref) -> tuple[SystemRef | NamespaceRef | DatasetRef, ...]:
    """
    The things that the key of the thing puts it in, nearest first: the dataset of a field, each namespace that the
    leading names of a dataset or namespace path name, the system of each of these, and the system that is the home
    of a process. A codebase, a glossary and the home of an open element are not on a key path of this kind.
    """
    match ref:
        case FieldRef():
            return (ref.container, *path_containers(ref.container))
        case DatasetRef(path=path) | NamespaceRef(path=path):
            namespaces = tuple(
                NamespaceRef(kind="namespace", system=ref.system, path=path[:end])
                for end in range(len(path) - 1, 0, -1)
            )
            return (*namespaces, SystemRef(kind="system", system=ref.system))
        case ProcessRef(home=SystemRef() as home):
            return (home,)
        case (
            SystemRef()
            | CodebaseRef()
            | PartRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | ClassificationRef()
            | PersonRef()
            | ProcessRef()
            | OpenRef()
        ):
            return ()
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
            | PartRef()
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
            return None
        case _:
            assert_never(ref)
