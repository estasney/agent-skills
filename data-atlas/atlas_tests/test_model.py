import json
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path

import jsonschema
import pytest
from pydantic import JsonValue, ValidationError
from rdflib import RDF, Dataset, Graph, URIRef, namespace
from rdflib.namespace import DefinedNamespaceMeta

from data_atlas import export, model

type Checker = Callable[[str], bool]
type Documents = dict[str, dict[str, JsonValue]]


@pytest.fixture(scope="module")
def root() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def documents(root: Path) -> Documents:
    paths = [*sorted((root / "examples").glob("*.jsonld")), *sorted((root / "vocab").glob("*.jsonld"))]
    return {f"{path.parent.name}/{path.name}": json.loads(path.read_text()) for path in paths}


@pytest.fixture(scope="module")
def parsed_terms(root: Path) -> set[str]:
    graph = Graph()
    for name in ("dcat3.ttl", "oa.ttl", "croissant.ttl", "adms.ttl"):
        graph.parse(root / "sources" / name)
    return {str(subject) for subject in graph.subjects() if isinstance(subject, URIRef)}


@pytest.fixture(scope="module")
def is_official(parsed_terms: set[str]) -> Checker:
    closed: list[DefinedNamespaceMeta] = [
        namespace.PROV,
        namespace.SKOS,
        namespace.DCTERMS,
        namespace.OWL,
        namespace.RDFS,
        namespace.RDF,
        namespace.SDO,
    ]

    def check(iri: str) -> bool:
        return iri in parsed_terms or any(URIRef(iri) in vocabulary for vocabulary in closed)

    return check


def expand(term: str) -> str:
    prefix, _, local = term.partition(":")
    match export.prefixes().get(prefix):
        case None:
            return term
        case namespace:
            return namespace + local


def to_rdf(document: dict[str, JsonValue]) -> Dataset:
    inline = {**document, "@context": export.context()["@context"]}
    return Dataset().parse(data=json.dumps(inline), format="json-ld")


def test_committed_export_is_current(root: Path) -> None:
    stale = [path.name for path, text in export.outputs(root).items() if path.read_text() != text]
    assert stale == []


def test_every_model_term_is_official(is_official: Checker) -> None:
    aliases = [field.alias for field in model.Terms.model_fields.values() if field.alias and ":" in field.alias]
    assert [alias for alias in aliases if not is_official(expand(alias))] == []


@pytest.mark.parametrize(
    "enum",
    [
        model.ProvClass,
        model.DcatClass,
        model.SkosClass,
        model.OaClass,
        model.OaMotivation,
        model.CroissantClass,
        model.SchemaClass,
        model.SchemaActionStatus,
    ],
)
def test_every_enum_term_is_official(enum: type[StrEnum], is_official: Checker) -> None:
    assert [member.value for member in enum if not is_official(expand(member.value))] == []


def test_documents_validate_with_model(documents: Documents) -> None:
    for document in documents.values():
        model.Document.model_validate(document)


def test_documents_validate_with_json_schema(documents: Documents) -> None:
    validator = jsonschema.Draft202012Validator(export.schema())
    errors = {
        name: [error.message for error in validator.iter_errors(document)] for name, document in documents.items()
    }
    assert {name: found for name, found in errors.items() if found} == {}


def test_documents_use_only_official_terms(documents: Documents, is_official: Checker) -> None:
    known = tuple(export.prefixes()[prefix] for prefix in ("prov", "dcat", "skos", "oa", "adms", "dct", "schema", "cr"))
    for document in documents.values():
        dataset = to_rdf(document)
        used = {str(predicate) for _, predicate, _, _ in dataset.quads()}
        used |= {str(kind) for _, _, kind, _ in dataset.quads((None, RDF.type, None, None))}
        assert sorted(iri for iri in used if iri.startswith(known) and not is_official(iri)) == []


def test_named_graphs_survive_expansion(documents: Documents) -> None:
    for document in documents.values():
        dataset = to_rdf(document)
        names = {str(graph.identifier) for graph in dataset.graphs() if len(graph)}
        expected = {graph.node_id for graph in model.Document.model_validate(document).graph}
        assert {expand(name) for name in expected} <= names


@pytest.mark.parametrize("value", ["https://example.org/a", ["https://example.org/a", "https://example.org/b"], []])
def test_any_count_of_values(value: object) -> None:
    node = model.Node.model_validate({"prov:wasDerivedFrom": value})
    assert node.prov_was_derived_from == value


def test_open_types_and_properties() -> None:
    node = model.Node.model_validate({"@type": "https://example.org/type/Other", "https://example.org/p": 1})
    assert node.model_extra == {"https://example.org/p": 1}


@pytest.mark.parametrize(
    "types",
    ["dcat:Dataset", ["dcat:Dataset"], ["schema:Dataset", "prov:Entity"], "https://schema.org/Dataset"],
)
def test_dataset_types_come_together(types: object) -> None:
    payload = {"@type": types}
    with pytest.raises(ValidationError):
        model.Node.model_validate(payload)
    graph = {"@context": "x", "@graph": [{"@id": "https://example.org/g", "@graph": [payload]}]}
    assert not jsonschema.Draft202012Validator(export.schema()).is_valid(graph)


def test_named_graph_needs_name_and_graph() -> None:
    with pytest.raises(ValidationError):
        model.Document.model_validate({"@context": "x", "@graph": [{"@graph": []}]})
    with pytest.raises(ValidationError):
        model.Document.model_validate({"@context": "x", "@graph": [{"@id": "https://example.org/g"}]})
