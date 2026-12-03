from collections.abc import AsyncGenerator, Generator
from contextlib import contextmanager
from typing import assert_never

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import Lifespan, lifespan

from agent_skills_mcp.atlas.db import AtlasDatabases
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.settings import ServerSettings


def server_lifespan(settings: ServerSettings, store: HandoffStore, atlas_databases: AtlasDatabases | None) -> Lifespan:
    """`atlas_databases` is None when the atlas tools are off. The lifespan disposes its engines at the end."""

    @lifespan
    async def run(server: object) -> AsyncGenerator[dict[str, object]]:
        context: dict[str, object] = {"server_settings": settings, "handoff_store": store}
        match atlas_databases:
            case None:
                yield context
            case AtlasDatabases():
                with atlas_databases:
                    yield {**context, "atlas_databases": atlas_databases}
            case _:
                assert_never(atlas_databases)

    return run


@contextmanager
def borrow_handoff_store() -> Generator[HandoffStore]:
    yield get_context().lifespan_context["handoff_store"]


@contextmanager
def borrow_server_settings() -> Generator[ServerSettings]:
    yield get_context().lifespan_context["server_settings"]


@contextmanager
def borrow_atlas_databases() -> Generator[AtlasDatabases]:
    """Provides the server's registry to a tool without closing it when the call ends."""
    yield get_context().lifespan_context["atlas_databases"]


GetStoreDep = Depends(borrow_handoff_store)
GetServerSettingsDep = Depends(borrow_server_settings)
GetAtlasDatabasesDep = Depends(borrow_atlas_databases)
