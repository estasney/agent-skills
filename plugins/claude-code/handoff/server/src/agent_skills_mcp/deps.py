from collections.abc import AsyncGenerator, Generator
from contextlib import contextmanager

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import Lifespan, lifespan
from sqlalchemy import Engine

from agent_skills_mcp.atlas.db import open_engines
from agent_skills_mcp.atlas.search import ThingIndex, ThingSearch
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.settings import ServerSettings, ToolGroup


def server_lifespan(settings: ServerSettings, store: HandoffStore, thing_search: ThingSearch | None) -> Lifespan:
    """`thing_search`, when given, serves the atlas tools as a ThingIndex and is closed at the end."""

    @lifespan
    async def run(server: object) -> AsyncGenerator[dict[str, object]]:
        context: dict[str, object] = {"server_settings": settings, "handoff_store": store}
        if ToolGroup.atlas not in settings.tool_groups:
            yield context
            return
        with open_engines(settings.atlas_path) as (writer, reader):
            index = None if thing_search is None else ThingIndex(thing_search, reader, settings.atlas.search_time)
            try:
                yield {**context, "writer": writer, "reader": reader, "thing_index": index}
            finally:
                if index is not None:
                    await index.aclose()

    return run


@contextmanager
def borrow_handoff_store() -> Generator[HandoffStore]:
    yield get_context().lifespan_context["handoff_store"]


@contextmanager
def borrow_server_settings() -> Generator[ServerSettings]:
    yield get_context().lifespan_context["server_settings"]


@contextmanager
def borrow_writer() -> Generator[Engine]:
    yield get_context().lifespan_context["writer"]


@contextmanager
def borrow_reader() -> Generator[Engine]:
    yield get_context().lifespan_context["reader"]


@contextmanager
def borrow_thing_index() -> Generator[ThingIndex | None]:
    """None when search by meaning is off."""
    yield get_context().lifespan_context["thing_index"]


GetStoreDep = Depends(borrow_handoff_store)
GetServerSettingsDep = Depends(borrow_server_settings)
GetWriterDep = Depends(borrow_writer)
GetReaderDep = Depends(borrow_reader)
GetThingIndexDep = Depends(borrow_thing_index)
