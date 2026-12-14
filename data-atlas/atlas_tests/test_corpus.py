import json
from pathlib import Path

import jsonschema
import pytest
from rdflib import Dataset

from data_atlas import export, model

from . import compare
from .asks import load_asks
from .corpus import Loaded, load_cases, output_dir, produced
from .terms import governed_namespaces, official_checker


def cases() -> dict[str, Loaded]:
    return load_cases()


def case_params() -> list[str]:
    return list(cases())


def all_criteria() -> set[str]:
    return {f"AC{number}" for number in range(1, 37)}


def generic_checks() -> dict[str, set[str]]:
    return {
        "test_sources_unchanged": {"AC29"},
        "test_every_statement_has_evidence": {"AC1", "AC2", "AC24"},
        "test_no_number_on_statements": {"AC9"},
        "test_only_adopted_terms": {"AC31"},
        "test_output_loads_as_rdf": {"AC32"},
        "test_known_kinds_all_present": {"AC34"},
        "test_answer": {"AC9", "AC35"},
        "test_report": {"AC9", "AC35"},
    }


def deferred() -> dict[str, str]:
    criteria = json.loads((Path(__file__).resolve().parents[1] / "corpus" / "criteria.json").read_text())
    return criteria["deferred"]


@pytest.fixture(scope="module", params=case_params())
def loaded(request: pytest.FixtureRequest) -> Loaded:
    return cases()[request.param]


@pytest.fixture(scope="module")
def output(loaded: Loaded) -> Dataset:
    return produced(loaded)


def self_mode() -> bool:
    return output_dir() is None


def test_case_files_exist(loaded: Loaded) -> None:
    paths = [source.path for source in loaded.case.sources]
    missing = [path for path in paths if not (loaded.root / path).is_file()]
    missing += [entry.file for entry in loaded.expectations() if not (loaded.root / entry.file).is_file()]
    missing += [path for batch in loaded.case.reads for path in batch if path not in paths]
    assert missing == []
    assert set(loaded.case.criteria) <= all_criteria()
    assert all(len(group) > 1 for group in loaded.case.expect.alternatives)


def test_sources_unchanged(loaded: Loaded) -> None:
    changed = [source.path for source in loaded.case.sources if loaded.digest(source.path) != source.sha256]
    assert changed == []


def test_expected_validates(loaded: Loaded) -> None:
    validator = jsonschema.Draft202012Validator(export.schema())
    for entry in loaded.expectations():
        document = json.loads((loaded.root / entry.file).read_text())
        model.Document.model_validate(document)
        assert [error.message for error in validator.iter_errors(document)] == []


def test_expected_text_is_quoted_from_sources(loaded: Loaded) -> None:
    texts = [loaded.text(source.path) for source in loaded.case.sources]
    paths = [source.served_as or source.path for source in loaded.case.sources]
    for entry in loaded.expectations():
        found = compare.texts(compare.load(loaded.root / entry.file))
        unquoted = [
            text
            for text in found
            if not any(compare.normalized(text) in body for body in texts)
            and not any(compare.normalized(text) in path for path in paths)
        ]
        assert (entry.file, unquoted) == (entry.file, [])


def test_required(loaded: Loaded, output: Dataset) -> None:
    missing = [
        entry.file
        for entry in loaded.case.expect.required
        if not compare.entails(output, loaded.document(entry), entry.distinct)
    ]
    assert missing == []


def test_alternatives(loaded: Loaded, output: Dataset) -> None:
    unmet = [
        [entry.file for entry in group]
        for group in loaded.case.expect.alternatives
        if not any(compare.entails(output, loaded.document(entry), entry.distinct) for entry in group)
    ]
    assert unmet == []


def test_forbidden(loaded: Loaded, output: Dataset) -> None:
    present = [
        entry.file
        for entry in loaded.case.expect.forbidden
        if compare.entails(output, loaded.document(entry), entry.distinct)
    ]
    assert present == []


def test_once(loaded: Loaded, output: Dataset) -> None:
    counts = {
        entry.file: compare.matches(
            output if not self_mode() else compare.merge([loaded.document(entry)]),
            loaded.document(entry),
            entry.distinct,
            entry.count,
        )
        for entry in loaded.case.expect.once
    }
    assert {name: count for name, count in counts.items() if count != 1} == {}


def test_absent_literals(loaded: Loaded, output: Dataset) -> None:
    found = compare.literals(output)
    assert [value for value in loaded.case.absent_literals if any(value in text for text in found)] == []


def test_every_statement_has_evidence(loaded: Loaded, output: Dataset) -> None:
    problems: list[str] = []
    for graph in compare.named_graphs(output):
        if self_mode() and compare.is_wildcard(graph):
            continue
        quoted = compare.evidence(output, graph)
        if not quoted and not compare.made_by_software(output, graph):
            problems.append(f"{graph}: no evidence")
        for identifier, quote in quoted:
            paths = loaded.resolve(identifier)
            if not any(quote in loaded.text(path) for path in paths):
                problems.append(f"{graph}: {quote!r} not in {identifier}")
    assert problems == []


def test_no_number_on_statements(output: Dataset) -> None:
    assert compare.statement_numbers(output) == []


def test_only_adopted_terms(output: Dataset) -> None:
    is_official = official_checker(Path(__file__).resolve().parents[1])
    known = governed_namespaces()
    assert sorted(iri for iri in compare.used_terms(output) if iri.startswith(known) and not is_official(iri)) == []


def test_output_loads_as_rdf(output: Dataset) -> None:
    assert compare.named_graphs(output)


def test_expectations_have_teeth(loaded: Loaded) -> None:
    if not self_mode():
        pytest.skip("checks the corpus, not an output")
    baseline = loaded.baseline()
    toothless = [
        entry.file
        for index, entry in enumerate(baseline)
        if compare.entails(
            compare.merge(loaded.document(other) for position, other in enumerate(baseline) if position != index),
            loaded.document(entry),
            entry.distinct,
        )
    ]
    assert toothless == []


def test_every_expected_value_is_checked(loaded: Loaded) -> None:
    if not self_mode():
        pytest.skip("checks the corpus, not an output")
    baseline = compare.merge(loaded.document(entry) for entry in loaded.baseline())
    expect = loaded.case.expect

    def passes(output: Dataset) -> bool:
        required = all(compare.entails(output, loaded.document(entry), entry.distinct) for entry in expect.required)
        return required and all(
            any(compare.entails(output, loaded.document(entry), entry.distinct) for entry in group)
            for group in expect.alternatives
        )

    unchecked = [
        f"{predicate} {value}"
        for predicate, value in compare.checked_literals(baseline)
        if passes(
            compare.replace_literal(baseline, predicate, value, "2000-01-01T00:00:00Z" if value.datatype else "changed")
        )
    ]
    assert unchecked == []


def test_known_kinds_all_present() -> None:
    vocab = compare.load(Path(__file__).resolve().parents[1] / "vocab" / "source-kind.jsonld")
    known = compare.notations(vocab)
    used = {source.kind for loaded in cases().values() for source in loaded.case.sources}
    assert known <= used
    assert used - known
    assert len({source.language for loaded in cases().values() for source in loaded.case.sources}) > 1


def test_every_criterion_is_mapped() -> None:
    covered = {criterion for loaded in cases().values() for criterion in loaded.case.criteria}
    covered |= {criterion for found in generic_checks().values() for criterion in found}
    covered |= {
        criterion
        for loaded in cases().values()
        for asks in [load_asks(loaded)]
        if asks is not None
        for ask in [*asks.answers, *asks.reports]
        for criterion in ask.criteria
    }
    assert all_criteria() - covered - set(deferred()) == set()
    assert set(deferred()) <= all_criteria()


def parse(graph: list[dict[str, object]]) -> Dataset:
    document = {"@context": export.context()["@context"], "@graph": graph}
    return Dataset().parse(data=json.dumps(document), format="json-ld")


def test_compare_keeps_statements_apart() -> None:
    expected = parse(
        [
            {"@id": "_:a", "@graph": [{"@id": "_:x", "rdfs:label": "orders."}]},
            {"@id": "_:b", "@graph": [{"@id": "_:x", "skos:definition": "in 30 days"}]},
        ]
    )
    split = parse(
        [
            {"@id": "_:p", "@graph": [{"@id": "_:y", "skos:prefLabel": "orders"}]},
            {"@id": "_:q", "@graph": [{"@id": "_:y", "skos:definition": "No order in 30 days."}]},
        ]
    )
    joined = parse(
        [{"@id": "_:p", "@graph": [{"@id": "_:y", "rdfs:label": "orders", "skos:definition": "in 30 days"}]}]
    )
    assert compare.entails(split, expected, [])
    assert not compare.entails(joined, expected, [])


def test_compare_distinct_nodes() -> None:
    expected = parse(
        [
            {"@id": "_:any1", "@graph": [{"@id": "_:x", "rdfs:label": "orders"}]},
            {"@id": "_:any2", "@graph": [{"@id": "_:z", "rdfs:label": "orders"}]},
        ]
    )
    one = parse([{"@id": "_:p", "@graph": [{"@id": "_:y", "rdfs:label": "orders"}]}])
    assert compare.entails(one, expected, [])
    assert not compare.entails(one, expected, [["x", "z"]])
    with pytest.raises(KeyError):
        compare.entails(one, expected, [["x", "nothing"]])


def test_compare_label_is_exact_and_quote_is_contained() -> None:
    expected = parse([{"@id": "_:a", "@graph": [{"@id": "_:x", "rdfs:label": "orders", "skos:note": "30 days"}]}])
    longer_label = parse(
        [{"@id": "_:p", "@graph": [{"@id": "_:y", "rdfs:label": "orders_v2", "skos:definition": "in 30 days"}]}]
    )
    longer_note = parse(
        [{"@id": "_:p", "@graph": [{"@id": "_:y", "dct:title": "orders", "skos:scopeNote": "within 30 days."}]}]
    )
    assert not compare.entails(longer_label, expected, [])
    assert compare.entails(longer_note, expected, [])
