import sqlite3

from agent_skills_mcp.atlas.rows import fetch_rows, require_text


class NoSetting(LookupError):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


class SettingStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def get_schema(self) -> str:
        return """
    CREATE TABLE IF NOT EXISTS setting (name TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT;
    """

    def read_setting(self, name: str) -> str | None:
        found = fetch_rows(self.connection, "SELECT value FROM setting WHERE name = ?", name)
        return require_text(found[0][0]) if found else None

    def require_setting(self, name: str) -> str:
        match self.read_setting(name):
            case None:
                raise NoSetting(name)
            case found:
                return found

    def save_setting(self, name: str, value: str) -> None:
        self.connection.execute("INSERT OR REPLACE INTO setting VALUES (?, ?)", (name, value))
