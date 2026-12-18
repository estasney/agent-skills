from typing import Literal

from data_atlas.config import settings
from data_atlas.store import Store
from data_atlas.work import Closed

Held = Literal["free", "leased", "failed"]


class Lease[T](Closed):
    id: str
    items: T


class Counts(Closed):
    open: int = 0
    leased: int = 0
    failed: int = 0


class LeaseRefused(ValueError):
    pass


def issue(store: Store, step: str, keys: list[str], now: float) -> str:
    made = store.connection.execute(
        "INSERT INTO lease (step, issued, until) VALUES (?, ?, ?)", (step, now, now + settings().lease_seconds)
    ).lastrowid
    store.connection.executemany(
        "INSERT INTO lease_item (lease, step, key) VALUES (?, ?, ?)", [(made, step, key) for key in keys]
    )
    return str(made)


def history(store: Store, step: str, key: str) -> list[tuple[int, float, int]]:
    return [
        (lease, until, completed)
        for lease, until, completed in store.connection.execute(
            "SELECT l.id, l.until, i.completed FROM lease_item i JOIN lease l ON l.id = i.lease "
            "WHERE i.step = ? AND i.key = ? ORDER BY l.id",
            (step, key),
        )
    ]


def held(store: Store, step: str, key: str, now: float) -> Held:
    found = history(store, step, key)
    last_done = max((lease for lease, _, completed in found if completed), default=0)
    if any(until > now and not completed for lease, until, completed in found if lease > last_done):
        return "leased"
    expired = sum(1 for lease, until, completed in found if lease > last_done and until <= now and not completed)
    return "failed" if expired >= settings().max_attempts else "free"


def checked(store: Store, step: str, lease: str, now: float) -> list[str]:
    match (
        lease.isdigit()
        and store.connection.execute("SELECT step, until FROM lease WHERE id = ?", (int(lease),)).fetchall()
    ):
        case [(found_step, until)] if found_step == step:
            pass
        case _:
            raise LeaseRefused(f"no {step} lease {lease!r}")
    if until <= now:
        raise LeaseRefused(f"lease {lease} has expired")
    keys = [key for (key,) in store.connection.execute("SELECT key FROM lease_item WHERE lease = ?", (int(lease),))]
    for key in keys:
        if any(other > int(lease) for other, _, _ in history(store, step, key)):
            raise LeaseRefused(f"lease {lease} was replaced by a newer lease of {key}")
    return keys


def complete(store: Store, lease: str, key: str) -> None:
    store.connection.execute("UPDATE lease_item SET completed = 1 WHERE lease = ? AND key = ?", (int(lease), key))


def released(store: Store, step: str, key: str) -> None:
    store.connection.execute("UPDATE lease_item SET completed = 1 WHERE step = ? AND key = ?", (step, key))


def earliest(store: Store, now: float) -> float | None:
    found = store.connection.execute(
        "SELECT min(l.until) FROM lease l WHERE l.until > ? "
        "AND EXISTS (SELECT 1 FROM lease_item i WHERE i.lease = l.id AND i.completed = 0)",
        (now,),
    ).fetchone()
    return None if found is None else found[0]


def taken_since(store: Store, step: str, since: float) -> bool:
    return (
        store.connection.execute("SELECT 1 FROM lease WHERE step = ? AND issued >= ? LIMIT 1", (step, since)).fetchone()
        is not None
    )
