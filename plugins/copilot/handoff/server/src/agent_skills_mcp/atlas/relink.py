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
class LinkSearch:
    """The candidates for a concept, and where the search looked."""

    candidates: tuple[LinkCandidate, ...]
    searched: int
    """Processed documents searched."""
    texts: tuple[str, ...]
    """The names that the search looked for."""
    not_extracted: tuple[str, ...]
    """Paths the user named that match no processed document."""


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


def names_document(document: str, named: str) -> bool:
    """A path the user named is the document's path, its end, or a folder that holds it."""
    path = document.partition(":")[2] or document
    wanted = named.strip().strip("/")
    return bool(wanted) and (
        document == named.strip()
        or path == wanted
        or path.endswith(f"/{wanted}")
        or path.startswith(f"{wanted}/")
        or f"/{wanted}/" in path
    )


def find_link_candidates(
    documents: Iterable[ProcessedDocument],
    names: Sequence[str],
    by_meaning: Mapping[str, Sequence[str]],
    shown_lines: int,
    named: Sequence[str] = (),
) -> LinkSearch:
    """
    Documents the user named, then documents whose lines name the concept, then dataset renderings whose dataset
    or fields a meaning search matched. `by_meaning` maps a dataset key to the field names that matched, empty when
    the dataset matched. `named` holds paths or folders the user named: their documents come first.
    """
    listed = list(documents)
    phrases = [words for words in (words_of(name.replace("-", " ")) for name in names) if words]
    found: list[tuple[bool, LinkCandidate]] = []
    for document in listed:
        by_user = any(names_document(document.document, path) for path in named)
        lines = list(enumerate(numbered_lines(document.text), start=1))
        matched = [(number, line) for number, line in lines if any(phrase_in(p, words_of(line)) for p in phrases)]
        fields = by_meaning.get(document.document)
        meant = (
            []
            if fields is None
            else [
                (number, line) for number, line in lines if any(phrase_in(words_of(f), words_of(line)) for f in fields)
            ]
        )
        reasons = [
            *(["named by the user"] if by_user else []),
            *(["names the concept"] if matched else []),
            *(
                [f"meaning match: {', '.join(fields)}" if fields else "meaning match: dataset"]
                if fields is not None
                else []
            ),
        ]
        if not reasons:
            continue
        shown = tuple(dict.fromkeys([*matched, *meant]))[:shown_lines]
        found.append((by_user, LinkCandidate(document.document, document.about, document.units, tuple(reasons), shown)))
    not_extracted = tuple(
        path for path in dict.fromkeys(named) if not any(names_document(d.document, path) for d in listed)
    )
    return LinkSearch(
        candidates=tuple(candidate for _, candidate in sorted(found, key=lambda pair: not pair[0])),
        searched=len(listed),
        texts=tuple(names),
        not_extracted=not_extracted,
    )
