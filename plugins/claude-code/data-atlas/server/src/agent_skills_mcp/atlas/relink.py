"""Find the processed documents that a concept added or changed after a build can relate to."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy import Connection, func, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.index import words_of
from agent_skills_mcp.atlas.ledger import TaskKind, TaskState, latest_revisions
from agent_skills_mcp.atlas.units import Reader, numbered_lines


@dataclass(frozen=True)
class LinkCandidate:
    """A processed document that may relate to a concept."""

    document: str
    about: str
    units: int
    """Done extract units on the latest revision."""
    reasons: tuple[str, ...]
    lines: tuple[tuple[int, str], ...]
    """Numbered lines that show a match, the first few only."""


@dataclass(frozen=True)
class ProcessedDocument:
    document: str
    about: str
    text: str
    units: int


def read_processed_documents(connection: Connection) -> list[ProcessedDocument]:
    """Latest revisions that an agent reads and that have done extract units."""
    latest = latest_revisions()
    rows = connection.execute(
        select(orm.Document.document, orm.Document.about, orm.Document.text, func.count(orm.Task.id))
        .join(latest, (latest.c.document == orm.Document.document) & (latest.c.revision == orm.Document.revision))
        .join(orm.Task, (orm.Task.document == orm.Document.document) & (orm.Task.revision == orm.Document.revision))
        .where(
            orm.Document.reader == Reader.agent,
            orm.Document.text != "",
            orm.Task.kind == TaskKind.extract,
            orm.Task.state == TaskState.done,
        )
        .group_by(orm.Document.document, orm.Document.about, orm.Document.text)
        .order_by(orm.Document.document)
    )
    return [ProcessedDocument(document, about, text, units) for document, about, text, units in rows]


def read_concept_names(connection: Connection, concept: str) -> list[str]:
    """The concept's last name, then the other names that claims give it."""
    own = connection.scalars(select(orm.Thing.name).where(orm.Thing.key == concept))
    given = connection.scalars(select(orm.Name.name).where(orm.Name.subject == concept).order_by(orm.Name.name))
    return list(dict.fromkeys([*own, *given]))


def read_rendering_names(connection: Connection, keys: Iterable[str]) -> dict[str, list[str]]:
    """For each dataset or field key, its dataset's key and the names to find in that dataset's rendering."""
    rows = connection.execute(
        select(orm.Thing.key, orm.Thing.kind, orm.Thing.container, orm.Thing.name).where(
            orm.Thing.key.in_(sorted(set(keys))), orm.Thing.kind.in_(("dataset", "field"))
        )
    )
    found: dict[str, list[str]] = {}
    for key, kind, container, name in rows:
        match kind, container:
            case "field", str() as dataset:
                found.setdefault(dataset, []).append(name)
            case "dataset", _:
                found.setdefault(key, [])
            case _:
                pass
    return found


def phrase_in(phrase: Sequence[str], words: Sequence[str]) -> bool:
    """The words hold the phrase as consecutive words."""
    size = len(phrase)
    return size > 0 and any(tuple(words[start : start + size]) == tuple(phrase) for start in range(len(words)))


def find_link_candidates(
    documents: Iterable[ProcessedDocument],
    names: Sequence[str],
    by_meaning: Mapping[str, Sequence[str]],
    shown_lines: int,
) -> list[LinkCandidate]:
    """
    Documents whose lines name the concept, then dataset renderings whose dataset or fields a meaning search
    matched. `by_meaning` maps a dataset key to the field names that matched, empty when the dataset matched.
    """
    phrases = [words for words in (words_of(name.replace("-", " ")) for name in names) if words]
    found: list[LinkCandidate] = []
    for document in documents:
        lines = list(enumerate(numbered_lines(document.text), start=1))
        named = [(number, line) for number, line in lines if any(phrase_in(p, words_of(line)) for p in phrases)]
        fields = by_meaning.get(document.document)
        meant = (
            []
            if fields is None
            else [
                (number, line) for number, line in lines if any(phrase_in(words_of(f), words_of(line)) for f in fields)
            ]
        )
        reasons = [
            *(["names the concept"] if named else []),
            *(
                [f"meaning match: {', '.join(fields)}" if fields else "meaning match: dataset"]
                if fields is not None
                else []
            ),
        ]
        if not reasons:
            continue
        shown = tuple(dict.fromkeys([*named, *meant]))[:shown_lines]
        found.append(LinkCandidate(document.document, document.about, document.units, tuple(reasons), shown))
    return found
