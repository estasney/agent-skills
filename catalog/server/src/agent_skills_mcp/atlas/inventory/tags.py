from collections import Counter
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from sqlalchemy import Connection, bindparam, insert, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.errors import NotSurveyed
from agent_skills_mcp.atlas.models.changes import Tagged, build_worker_agent
from agent_skills_mcp.atlas.models.inventory import Checked, Kind, State, Tag
from agent_skills_mcp.atlas.queries.locations import build_location_condition


def tag_files(connection: Connection, location: Path, tags: list[Tag], now: datetime) -> Checked:
    if connection.scalar(select(orm.Survey.location).where(orm.Survey.location == str(location))) is None:
        raise NotSurveyed(location)
    blank = find_blank(connection, location, State)
    sent = Counter(each.entry for each in tags)
    chosen = [each for each in tags if each.entry in blank and sent[each.entry] == 1]
    execute_each(
        connection,
        update(orm.File).where(orm.File.entity == bindparam("tagged")).values(reason=bindparam("given")),
        [{"tagged": blank[each.entry], "given": each.reason.value} for each in chosen],
    )
    execute_each(
        connection,
        insert(orm.Change),
        [
            {
                "entity": blank[each.entry],
                "agent": build_worker_agent(),
                "at": now.isoformat(),
                "body": Tagged(reason=each.reason),
            }
            for each in chosen
        ],
    )
    missing = list_untagged(connection, location)
    return Checked(
        done=not missing,
        missing=missing,
        extra=sorted(sent.keys() - blank.keys()),
        repeated=sorted(entry for entry, count in sent.items() if count > 1),
        unopened=[
            Path(path).relative_to(location).as_posix()
            for path in connection.scalars(
                select(orm.Unopened.path).where(orm.Unopened.location == str(location)).order_by(orm.Unopened.path)
            )
        ],
    )


def list_untagged(connection: Connection, location: Path) -> list[str]:
    return list(find_blank(connection, location, (State.LISTED, State.CHANGED)))


def find_blank(connection: Connection, location: Path, states: Iterable[State]) -> dict[str, int]:
    return {
        Path(path).relative_to(location).as_posix(): entity
        for path, entity in connection.execute(
            select(orm.File.path, orm.File.entity)
            .where(
                build_location_condition(location),
                orm.File.kind == Kind.FILE.value,
                orm.File.reason.is_(None),
                orm.File.state.in_([each.value for each in states]),
            )
            .order_by(orm.File.path)
        )
    }
