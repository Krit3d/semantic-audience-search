from dataclasses import dataclass
from enum import Enum
from typing import Any

from telethon.tl.types import Channel, Chat, User


class TelegramEntityKind(str, Enum):
    USER = "user"
    BOT = "bot"
    CHANNEL = "channel"
    GROUP = "group"
    DELETED = "deleted"
    UNKNOWN = "unknown"


@dataclass(slots=True, frozen=True)
class TelegramEntityClassification:
    kind: TelegramEntityKind
    telegram_id: int | None
    access_hash: int | None
    username: str | None
    can_message: bool


def classify_telethon_entity(entity: Any) -> TelegramEntityClassification:
    """Classify a resolved entity without sending messages or joining chats."""
    entity_id = getattr(entity, "id", None)
    telegram_id = int(entity_id) if isinstance(entity_id, int) else None
    raw_access_hash = getattr(entity, "access_hash", None)
    access_hash = int(raw_access_hash) if isinstance(raw_access_hash, int) else None
    raw_username = getattr(entity, "username", None)
    username = raw_username.lower() if isinstance(raw_username, str) and raw_username else None

    if isinstance(entity, User):
        if bool(getattr(entity, "deleted", False)):
            kind = TelegramEntityKind.DELETED
        elif bool(getattr(entity, "bot", False)):
            kind = TelegramEntityKind.BOT
        else:
            kind = TelegramEntityKind.USER
    elif isinstance(entity, Channel):
        kind = TelegramEntityKind.CHANNEL if bool(getattr(entity, "broadcast", False)) else TelegramEntityKind.GROUP
    elif isinstance(entity, Chat):
        kind = TelegramEntityKind.GROUP
    else:
        kind = TelegramEntityKind.UNKNOWN

    return TelegramEntityClassification(
        kind=kind,
        telegram_id=telegram_id,
        access_hash=access_hash,
        username=username,
        can_message=kind is TelegramEntityKind.USER and telegram_id is not None,
    )
