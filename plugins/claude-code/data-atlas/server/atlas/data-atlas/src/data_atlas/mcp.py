from datetime import datetime
from pathlib import Path

from fastmcp import FastMCP
from pydantic import Field, JsonValue

from data_atlas import model
from data_atlas.answer import Answer, topic_questions, unmatched
from data_atlas.answer import answer as answered
from data_atlas.asking import Asked, described
from data_atlas.questions import surface
from data_atlas.report import Report
from data_atlas.report import report as reported
from data_atlas.settings import Settings, change, load
from data_atlas.sources import Added, add_source, add_words, refuse_pattern
from data_atlas.sources import offer_sources as offered
from data_atlas.store import Workspace, export_document
from data_atlas.write import Written, write


def opened(workspace: str) -> Workspace:
    return Workspace(Path(workspace).expanduser())


def read_source(
    workspace: str, path: str, kind: str, identifier: str | None = None, when: datetime | None = None
) -> Added:
    """Read a file into the workspace. Set identifier to the path as the person names it. Set when to the file's own date, if it gives one. Returns its version id (`source`), state and text."""
    file = Path(path).expanduser()
    refuse_pattern(file)
    return add_source(opened(workspace), file, kind, identifier, when)


def read_words(
    workspace: str, words: str, who: str, when: datetime, name: str | None = None, kind: str = "user"
) -> Added:
    """Keep a person's words as a source, with who said them and when."""
    return add_words(opened(workspace), words, who, when, name, kind)


def offer_sources(workspace: str, identifiers: list[str], reason: str | None = None) -> list[str]:
    """Register sources the person offers or lists that you do not read now, with the reason if known. The read report lists them as skipped until they are read."""
    return offered(opened(workspace), identifiers, reason)


def write_graphs(
    workspace: str, document: dict[str, JsonValue], *, dry_run: bool = False, labels: dict[str, str] | None = None
) -> Written:
    """Store JSON-LD statements. Each graph is stored, unchanged, refused with causes, or checked on a dry run."""
    return write(opened(workspace), model.Document.model_validate(document).graph, dry_run=dry_run, labels=labels)


def ask(
    workspace: str, subject: str, view: str, as_of: datetime | None = None, policy: list[str] | None = None
) -> Answer:
    """Answer a question about a subject through one view, with each value's sources and what is missing."""
    return answered(opened(workspace), subject, view, as_of=as_of, policy=policy)


def report(workspace: str, view: str, as_of: datetime | None = None) -> Report:
    """Report on the whole workspace through one view, such as missing, failures or withdrawn."""
    return reported(opened(workspace), view, as_of=as_of)


def questions(workspace: str) -> list[Asked]:
    """List the open questions, grouped by what they are about, with each question's kind, ask and competing values."""
    found = opened(workspace)
    topic_questions(found)
    return described(found, surface(found, asked=True))


class Shown(Settings):
    unmatched_people: list[str] = Field(default_factory=list)
    unmatched_topics: list[str] = Field(default_factory=list)


def settings(workspace: str, key: str | None = None, value: JsonValue = None) -> Shown:
    """Read the workspace settings, or change one setting when key is given. Authority people and topics that match nothing in the atlas are listed as unmatched."""
    found = opened(workspace)
    current = load(found) if key is None else change(found, key, value)
    people, topics = unmatched(found, current.authority)
    return Shown(**current.model_dump(), unmatched_people=people, unmatched_topics=topics)


def export(workspace: str) -> dict[str, JsonValue]:
    """Export the whole workspace as one JSON-LD document. Keys with no value are left out."""
    return export_document(opened(workspace)).model_dump(mode="json", by_alias=True, exclude_none=True)


def server() -> FastMCP:
    mcp = FastMCP("data-atlas")
    for tool in (read_source, read_words, offer_sources, write_graphs, ask, report, questions, settings, export):
        mcp.tool(tool)
    return mcp


def main() -> None:
    server().run(transport="stdio", show_banner=False)
