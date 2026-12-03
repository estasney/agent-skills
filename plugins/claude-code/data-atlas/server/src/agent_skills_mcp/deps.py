from collections.abc import AsyncGenerator, Generator
from contextlib import contextmanager
from typing import assert_never

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import Lifespan, lifespan

from agent_skills_mcp.atlas.db import Atlas
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.settings import ServerSettings


def server_lifespan(settings: ServerSettings, store: HandoffStore, atlas: Atlas | None) -> Lifespan:
    """`atlas` is None when the atlas tools are off."""

    @lifespan
    async def run(server: object) -> AsyncGenerator[dict[str, object]]:
        context: dict[str, object] = {"server_settings": settings, "handoff_store": store}
        match atlas:
            case None:
                yield context
            case Atlas():
                with atlas:
                    yield {**context, "atlas": atlas}
            case _:
                assert_never(atlas)

    return run


@contextmanager
def borrow_handoff_store() -> Generator[HandoffStore]:
    yield get_context().lifespan_context["handoff_store"]


@contextmanager
def borrow_server_settings() -> Generator[ServerSettings]:
    yield get_context().lifespan_context["server_settings"]


@contextmanager
def borrow_atlas() -> Generator[Atlas]:
    """Not closed when the call ends."""
    yield get_context().lifespan_context["atlas"]


GetStoreDep = Depends(borrow_handoff_store)
GetServerSettingsDep = Depends(borrow_server_settings)
GetAtlasDep = Depends(borrow_atlas)
