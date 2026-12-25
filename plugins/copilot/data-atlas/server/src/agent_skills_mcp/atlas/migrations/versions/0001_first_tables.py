"""
The tables as `tables.py` first made them.

`Settings.get_engine` makes a new database from `tables.py` and marks it with the newest revision, so this one
changes nothing. A later revision names this one in `down_revision` and changes the tables of an older database.
"""

revision = "0001"
down_revision = None


def upgrade() -> None:
    pass
