from collections.abc import AsyncGenerator, Generator
from contextlib import contextmanager

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import Lifespan, lifespan

from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.settings import ServerSettings


def build_server_lifespan(settings: ServerSettings, store: HandoffStore) -> Lifespan:

    @lifespan
    async def provide_context(server: object) -> AsyncGenerator[dict[str, object]]:
        yield {"server_settings": settings, "handoff_store": store}

    return provide_context


@contextmanager
def borrow_handoff_store() -> Generator[HandoffStore]:
    yield get_context().lifespan_context["handoff_store"]


@contextmanager
def borrow_server_settings() -> Generator[ServerSettings]:
    yield get_context().lifespan_context["server_settings"]


GetStoreDep = Depends(borrow_handoff_store)
GetServerSettingsDep = Depends(borrow_server_settings)
