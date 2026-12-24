from collections.abc import AsyncGenerator, Generator
from contextlib import contextmanager

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import Lifespan, lifespan

from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings


def build_server_lifespan(settings: ServerSettings, user: UserSettings, store: HandoffStore) -> Lifespan:

    @lifespan
    async def provide_context(server: object) -> AsyncGenerator[dict[str, object]]:
        yield {"server_settings": settings, "user_settings": user, "handoff_store": store}

    return provide_context


@contextmanager
def borrow_handoff_store() -> Generator[HandoffStore]:
    yield get_context().lifespan_context["handoff_store"]


@contextmanager
def borrow_server_settings() -> Generator[ServerSettings]:
    yield get_context().lifespan_context["server_settings"]


@contextmanager
def borrow_user_settings() -> Generator[UserSettings]:
    yield get_context().lifespan_context["user_settings"]


GetStoreDep = Depends(borrow_handoff_store)
GetServerSettingsDep = Depends(borrow_server_settings)
GetUserSettingsDep = Depends(borrow_user_settings)
