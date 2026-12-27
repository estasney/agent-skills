import asyncio
from collections.abc import Callable, Sequence

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy.orm import Session
from uncalled_for import CallArgument, without_dependencies

from agent_skills_mcp.atlas.models import EntityId, RangeId, Stage
from agent_skills_mcp.atlas.queries.entities import select_merge_targets
from agent_skills_mcp.atlas.sessions import open_session
from agent_skills_mcp.atlas.settings import get_settings
from agent_skills_mcp.atlas.tables import Entity, Range

GetSettingsDep = Depends(get_settings)

SessionDep = Depends(open_session)
sent_entities = CallArgument("entities")


def get_known_entities(entities: Sequence[EntityId] = sent_entities, session: Session = SessionDep) -> list[Entity]:
    """The entity that each sent id leads to after merges, in the order of the ids."""
    targets = dict(session.execute(select_merge_targets(entities)).all())
    if unknown := [each for each in entities if each not in targets]:
        raise ToolError(f"{', '.join(unknown)} is not an entity")
    return [targets[each] for each in entities]


KnownEntitiesDep = Depends(get_known_entities)
sent_range = CallArgument("range")


def get_known_range(sent: RangeId = sent_range, session: Session = SessionDep) -> Range:
    """The range of the sent id. It is part of the work of the last survey."""
    match session.get(Range, sent):
        case Range(is_current=True) as known:
            return known
        case _:
            raise ToolError(f"{sent} is not a range of the inventory")


KnownRangeDep = Depends(get_known_range)


def get_range_to_mark(known: Range = KnownRangeDep) -> Range:
    if known.stage is not Stage.mark:
        raise ToolError(f"{known.id} is at stage {known.stage}. It takes marks at stage {Stage.mark} only")
    return known


def get_range_to_resolve(known: Range = KnownRangeDep) -> Range:
    if known.stage is not Stage.resolve:
        raise ToolError(f"{known.id} is at stage {known.stage}. It takes decisions at stage {Stage.resolve} only")
    return known


RangeToMarkDep = Depends(get_range_to_mark)
RangeToResolveDep = Depends(get_range_to_resolve)


def run_command(command: Callable[..., None]) -> None:
    """Call a function that is not a tool with its dependencies resolved, as the server does for a tool."""
    asyncio.run(without_dependencies(command)())
