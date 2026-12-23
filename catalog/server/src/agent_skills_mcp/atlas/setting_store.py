from sqlalchemy import Connection, insert, select

from agent_skills_mcp.atlas import orm


class NoSetting(LookupError):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def read_setting(connection: Connection, name: str) -> str | None:
    return connection.scalar(select(orm.Setting.value).where(orm.Setting.name == name))


def require_setting(connection: Connection, name: str) -> str:
    match read_setting(connection, name):
        case None:
            raise NoSetting(name)
        case found:
            return found


def save_setting(connection: Connection, name: str, value: str) -> None:
    connection.execute(insert(orm.Setting).prefix_with("OR REPLACE"), {"name": name, "value": value})
