import pytest
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID
from rdflib.namespace import PROV

from . import compare
from .corpus import load_cases, output_dir, produced


@pytest.mark.parametrize("name", list(load_cases()))
def test_every_ending_names_its_cause(name: str) -> None:
    if output_dir() is None:
        pytest.skip("checks an output, not the corpus")
    output = produced(load_cases()[name])
    quads = compare.quads(output)
    ended = {s for s, p, _, g in quads if p == PROV.invalidatedAtTime and g == DATASET_DEFAULT_GRAPH_ID}
    caused = {s for s, p, _, g in quads if p == PROV.wasInvalidatedBy and g == DATASET_DEFAULT_GRAPH_ID}
    assert sorted(str(node) for node in ended - caused) == []
