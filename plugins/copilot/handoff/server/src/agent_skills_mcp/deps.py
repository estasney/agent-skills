from collections.abc import AsyncGenerator, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import assert_never

import mcp.types as mt
from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from fastmcp.server.context import Context
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import Lifespan, lifespan
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from sqlalchemy import Engine

from agent_skills_mcp.atlas.db import open_engines
from agent_skills_mcp.atlas.index import read_earlier_keys
from agent_skills_mcp.atlas.refs import earlier_keys
from agent_skills_mcp.atlas.search import ThingIndex, ThingSearch
from agent_skills_mcp.atlas.store import read_tracked_paths, refuse_inside_source
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.settings import ServerSettings, ToolGroup


def build_server_lifespan(
    settings: ServerSettings, store_path: Path, store: HandoffStore, thing_search: ThingSearch | None
) -> Lifespan:

    @lifespan
    async def run(server: object) -> AsyncGenerator[dict[str, object]]:
        context: dict[str, object] = {"server_settings": settings, "handoff_store": store}
        if ToolGroup.atlas not in settings.tool_groups:
            yield context
            return
        with open_engines(store_path) as (writer, reader):
            inside = refuse_inside_source(store_path, read_tracked_paths(store_path))
            index = None if thing_search is None else ThingIndex(thing_search, reader, settings.atlas.search_time)
            try:
                yield {
                    **context,
                    "writer": writer,
                    "reader": reader,
                    "thing_index": index,
                    "store_path": store_path,
                    "store_refusal": None
                    if inside is None
                    else f"{inside} To use a store elsewhere, name its absolute path in the user setting atlas_store "
                    f"in {settings.settings_file}. The change takes effect at the next start of the server.",
                }
            finally:
                if index is not None:
                    await index.aclose()

    return run


class EarlierKeys(Middleware):
    """
    Each atlas tool call reads the keys that an earlier version stored once, so that a name of an earlier form that
    its arguments write means that element (`bare_name`).
    """

    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        match context.fastmcp_context:
            case Context() as fastmcp_context:
                reader: Engine = fastmcp_context.lifespan_context["reader"]
                with reader.connect() as connection:
                    token = earlier_keys.set(read_earlier_keys(connection))
                try:
                    return await call_next(context)
                finally:
                    earlier_keys.reset(token)
            case None:
                return await call_next(context)
            case _ as unknown:
                assert_never(unknown)


@contextmanager
def borrow_handoff_store() -> Generator[HandoffStore]:
    yield get_context().lifespan_context["handoff_store"]


@contextmanager
def borrow_server_settings() -> Generator[ServerSettings]:
    yield get_context().lifespan_context["server_settings"]


def refuse_store_inside_source() -> None:
    """Raises the refusal of a store inside a source that it tracks, so that no tool uses it."""
    match get_context().lifespan_context["store_refusal"]:
        case None:
            pass
        case str() as refusal:
            raise ToolError(refusal)
        case _ as unknown:
            raise TypeError(f"expected a refusal text or None, got {type(unknown).__name__}")


@contextmanager
def borrow_writer() -> Generator[Engine]:
    refuse_store_inside_source()
    yield get_context().lifespan_context["writer"]


@contextmanager
def borrow_reader() -> Generator[Engine]:
    refuse_store_inside_source()
    yield get_context().lifespan_context["reader"]


@contextmanager
def borrow_store_path() -> Generator[Path]:
    refuse_store_inside_source()
    yield get_context().lifespan_context["store_path"]


@contextmanager
def borrow_thing_index() -> Generator[ThingIndex | None]:
    """None when search by meaning is off."""
    yield get_context().lifespan_context["thing_index"]


GetStoreDep = Depends(borrow_handoff_store)
GetServerSettingsDep = Depends(borrow_server_settings)
GetWriterDep = Depends(borrow_writer)
GetReaderDep = Depends(borrow_reader)
GetStorePathDep = Depends(borrow_store_path)
GetThingIndexDep = Depends(borrow_thing_index)
