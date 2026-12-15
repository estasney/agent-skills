import argparse
import json
import sys
from pathlib import Path

from pydantic import TypeAdapter
from pydantic.config import JsonDict
from pydantic.fields import FieldInfo

from data_atlas import model


def prefixes() -> dict[str, str]:
    return {
        "prov": "http://www.w3.org/ns/prov#",
        "dcat": "http://www.w3.org/ns/dcat#",
        "skos": "http://www.w3.org/2004/02/skos/core#",
        "oa": "http://www.w3.org/ns/oa#",
        "adms": "http://www.w3.org/ns/adms#",
        "dct": "http://purl.org/dc/terms/",
        "schema": "https://schema.org/",
        "cr": "http://mlcommons.org/croissant/",
        "owl": "http://www.w3.org/2002/07/owl#",
        "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
        "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
        "xsd": "http://www.w3.org/2001/XMLSchema#",
        "atlas": "https://github.com/estasney/agent-skills/tree/main/data-atlas/vocab/",
    }


def coercion(field: FieldInfo) -> dict[str, str] | None:
    match field.annotation:
        case model.Refs | model.Motivations | model.ActionStatuses:
            return {"@type": "@id"}
        case model.RefList:
            return {"@type": "@id", "@container": "@list"}
        case model.Times:
            return {"@type": "xsd:dateTime"}
        case _:
            return None


def context() -> dict[str, dict[str, str | dict[str, str]]]:
    terms = {
        field.alias: rule
        for field in model.Terms.model_fields.values()
        if field.alias and (rule := coercion(field)) is not None
    }
    return {"@context": {**prefixes(), **terms}}


def schema() -> JsonDict:
    generated = TypeAdapter(model.Document).json_schema(mode="validation")
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **generated}


def outputs(root: Path) -> dict[Path, str]:
    return {
        root / "schema" / "data-atlas.schema.json": json.dumps(schema(), indent=2) + "\n",
        root / "schema" / "context.jsonld": json.dumps(context(), indent=2) + "\n",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    root: Path = args.root
    files = outputs(root)
    if args.check:
        stale = [path for path, text in files.items() if not path.exists() or path.read_text() != text]
        for path in stale:
            print(f"stale: {path}", file=sys.stderr)
        sys.exit(1 if stale else 0)
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
