from datetime import datetime
from pathlib import Path

from fastmcp import FastMCP
from pydantic import JsonValue

from data_atlas import model
from data_atlas.answer import Answer
from data_atlas.answer import answer as answered
from data_atlas.asking import Asked, described
from data_atlas.questions import surface
from data_atlas.report import Report
from data_atlas.report import report as reported
from data_atlas.settings import Settings, change, load
from data_atlas.sources import Added, add_source, add_words
from data_atlas.store import Workspace, export_document
from data_atlas.write import Written, write


def opened(workspace: str) -> Workspace:
    return Workspace(Path(workspace).expanduser())


def read_source(workspace: str, path: str, kind: str, identifier: str | None = None) -> Added:
    """Read a file into the workspace. Set identifier to the path as the person names it. Returns its version id (`source`), state and text."""
    return add_source(opened(workspace), Path(path).expanduser(), kind, identifier)


def read_words(
    workspace: str, words: str, who: str, when: datetime, name: str | None = None, kind: str = "user"
) -> Added:
    """Keep a person's words as a source, with who said them and when."""
    return add_words(opened(workspace), words, who, when, name, kind)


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
    return described(found, surface(found, asked=True))


def settings(workspace: str, key: str | None = None, value: JsonValue = None) -> Settings:
    """Read the workspace settings, or change one setting when key is given."""
    match key:
        case None:
            return load(opened(workspace))
        case found:
            return change(opened(workspace), found, value)


def export(workspace: str) -> model.Document:
    """Export the whole workspace as one JSON-LD document."""
    return export_document(opened(workspace))


def server() -> FastMCP:
    mcp = FastMCP("data-atlas")
    for tool in (read_source, read_words, write_graphs, ask, report, questions, settings, export):
        mcp.tool(tool)
    return mcp


def main() -> None:
    server().run(transport="stdio", show_banner=False)
