"""Session-scoped Telethon entity serialization for the persistent resolve cache."""

from __future__ import annotations

from typing import Any

from telethon.tl.types import Channel, User


def entity_from_cache(row: dict[str, Any]) -> User | Channel | None:
    """Restore an entity only within the session that originally resolved it."""
    kind = row.get("kind")
    if kind == "invalid":
        return None
    telegram_id = row.get("telegram_id")
    if telegram_id is None:
        return None
    username = row.get("username") or None
    access_hash = row.get("access_hash")
    access_hash = int(access_hash) if access_hash is not None else None
    if kind == "user":
        return User(
            id=int(telegram_id), first_name=username or "contact",
            username=username, access_hash=access_hash,
        )
    if kind == "channel":
        return Channel(
            id=int(telegram_id), title=username or "channel", photo=None, date=None,
            username=username, access_hash=access_hash,
            broadcast=bool(row.get("broadcast")),
            megagroup=not bool(row.get("broadcast")),
        )
    return None


def cache_session_entity(store: Any, session_name: str, handle: str, entity: Any) -> None:
    """Cache positive and negative resolutions, including session-specific hashes."""
    key = handle.lower()
    if entity is None:
        store.cache_session_entity(session_name, key, "invalid", None, None, None)
    elif isinstance(entity, User):
        store.cache_session_entity(
            session_name, key, "user", int(entity.id), entity.username, entity.access_hash,
        )
    elif isinstance(entity, Channel):
        store.cache_session_entity(
            session_name, key, "channel", int(entity.id), entity.username,
            entity.access_hash, broadcast=bool(entity.broadcast),
        )
