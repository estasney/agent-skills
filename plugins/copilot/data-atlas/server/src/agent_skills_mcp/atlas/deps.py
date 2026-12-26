import asyncio
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_context
from sqlalchemy.orm import Session, sessionmaker
from uncalled_for import CallArgument, without_dependencies

from agent_skills_mcp.atlas.models import EntityId, RangeId
from agent_skills_mcp.atlas.queries.entities import select_merge_targets
from agent_skills_mcp.atlas.settings import Settings, get_settings
from agent_skills_mcp.atlas.tables import Entity, Range

GetSettingsDep = Depends(get_settings)

# A tool takes its session from what the lifespan of `build_atlas_server` made.


@contextmanager
def open_tool_session() -> Generator[Session]:
    make_session: sessionmaker[Session] = get_context().lifespan_context["sessionmaker"]
    with make_session() as session:
        yield session


ToolSessionDep = Depends(open_tool_session)
sent_entities = CallArgument("entities")


def get_known_entities(entities: Sequence[EntityId] = sent_entities, session: Session = ToolSessionDep) -> list[Entity]:
    """The entity that each sent id leads to after merges, in the order of the ids."""
    targets = dict(session.execute(select_merge_targets(entities)).all())
    if unknown := [each for each in entities if each not in targets]:
        raise ToolError(f"{', '.join(unknown)} is not an entity")
    return [targets[each] for each in entities]


KnownEntitiesDep = Depends(get_known_entities)
sent_range = CallArgument("range")


def get_known_range(sent: RangeId = sent_range, session: Session = ToolSessionDep) -> Range:
    """The range of the sent id. It is part of the work of the last survey."""
    match session.get(Range, sent):
        case Range(is_current=True) as known:
            return known
        case _:
            raise ToolError(f"{sent} is not a range of the inventory")


KnownRangeDep = Depends(get_known_range)

# A command has no server, so it opens its own session.


@contextmanager
def open_command_session(settings: Settings = GetSettingsDep) -> Generator[Session]:
    engine = settings.get_engine()
    with Session(engine) as session:
        yield session
    engine.dispose()


OpenCommandSessionDep = Depends(open_command_session)


def run_command(command: Callable[..., None]) -> None:
    """Call a function that is not a tool with its dependencies resolved, as the server does for a tool."""
    asyncio.run(without_dependencies(command)())
