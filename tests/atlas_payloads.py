from pydantic import TypeAdapter

from agent_skills_mcp.atlas.statements import AnyStatement, Statement

type Payload = dict[str, object]


def system(name: str) -> Payload:
    return {"kind": "system", "system": name}


def dataset(name: str, *path: str) -> Payload:
    return {"kind": "dataset", "system": name, "path": list(path)}


def field(name: str, *path: str) -> Payload:
    return {"kind": "field", "system": name, "path": list(path[:-1]), "field": path[-1]}


def process(home: Payload, *path: str) -> Payload:
    return {"kind": "process", "home": home, "path": list(path)}


def concept(name: str) -> Payload:
    return {"kind": "concept", "concept": name}


def rule(name: str) -> Payload:
    return {"kind": "rule", "rule": name}


def glossary(name: str) -> Payload:
    return {"kind": "glossary", "glossary": name}


def category(glossary: str, name: str) -> Payload:
    return {"kind": "category", "glossary": glossary, "category": name}


def parse(payload: Payload) -> AnyStatement:
    return TypeAdapter[AnyStatement](Statement).validate_python(payload)


def rule_scope(name: str, scope: Payload, status: str) -> Payload:
    return {"kind": "rule_scope", "rule": rule(name), "scope": scope, "status": status}
