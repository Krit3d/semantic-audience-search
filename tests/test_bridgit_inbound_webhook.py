from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.api.routers.crm.webhooks import (
    _normalize_inbound_payload,
    process_inbound_event,
)
from src.db.models import Account, ChannelIdentity, SenderAccount, Thread

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)


class Result:
    def __init__(self, items: list[Any]) -> None:
        self.items = items

    def scalar_one_or_none(self) -> Any | None:
        return self.items[0] if self.items else None

    def scalars(self) -> "Result":
        return self

    def all(self) -> list[Any]:
        return self.items


def make_db(session: AsyncMock) -> Any:
    session.__aenter__.return_value = session
    session.__aexit__.return_value = None
    session.add = MagicMock()
    return SimpleNamespace(async_session=lambda: session)


def make_sender() -> SenderAccount:
    return SenderAccount(
        id=7,
        user_id=11,
        legacy_account_id=5,
        platform="instagram",
        provider="bridgit",
        login="sender",
        normalized_login="sender",
        status="ok",
        rotation_enabled=True,
        created_at=NOW,
        updated_at=NOW,
    )


def make_channel() -> ChannelIdentity:
    return ChannelIdentity(
        id=41,
        user_id=11,
        sender_account_id=7,
        author_account_id=31,
        platform="instagram",
        status="active",
        created_at=NOW,
        updated_at=NOW,
    )


def make_thread() -> Thread:
    return Thread(
        id=51,
        user_id=11,
        channel_identity_id=41,
        author_account_id=31,
        deal_id=None,
        is_read_only=False,
        created_at=NOW,
        updated_at=NOW,
    )


def test_nested_webhook_payload_is_normalized() -> None:
    payload = {
        "event": "message.received",
        "data": {
            "message": {
                "id": "ig-1",
                "text": "Здравствуйте",
                "username": "Author",
            },
            "account_login": "Sender",
        },
    }
    normalized = _normalize_inbound_payload(payload)
    assert normalized["id"] == "ig-1"
    assert normalized["text"] == "Здравствуйте"
    assert normalized["username"] == "Author"
    assert normalized["account_login"] == "Sender"


@pytest.mark.asyncio
async def test_inbound_message_uses_recipient_sender_and_existing_thread() -> None:
    account = Account(id=31, username="author", platform="Instagram")
    sender = make_sender()
    channel = make_channel()
    thread = make_thread()
    session = AsyncMock()
    session.execute.side_effect = [
        Result([account]),
        Result([11]),
        Result([]),
    ]
    session.scalar.side_effect = [sender, None, channel, thread]
    db = make_db(session)

    await process_inbound_event(
        db,
        {
            "data": {
                "message_id": "ig-100",
                "username": "@Author",
                "account_login": "@Sender",
                "text": "  Готова обсудить сотрудничество  ",
                "timestamp": "1795000001000000",
            },
        },
        SimpleNamespace(),
    )

    message = session.add.call_args.args[0]
    assert message.user_id == 11
    assert message.account_id == 31
    assert message.sender_type == "creator"
    assert message.text == "Готова обсудить сотрудничество"
    assert message.external_message_id == "ig-100"
    assert message.created_at == datetime.fromtimestamp(1795000001, tz=timezone.utc)
    assert message.thread_id == 51
    assert message.sender_account_id == 7
    assert message.sender_instagram_account_id == 5
    assert message.is_read is False
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_outgoing_inbox_message_is_saved_as_own_message() -> None:
    account = Account(id=31, username="author", platform="Instagram")
    session = AsyncMock()
    session.execute.side_effect = [
        Result([account]),
        Result([11]),
        Result([]),
        Result([]),
    ]
    session.scalar.side_effect = [make_sender(), None, make_channel(), make_thread()]
    db = make_db(session)

    await process_inbound_event(
        db,
        {
            "message_id": "ig-own-1",
            "username": "author",
            "account_login": "sender",
            "direction": "outbound",
            "text": "Наш ответ",
            "timestamp": "1795000002000000",
        },
        SimpleNamespace(),
        allow_outgoing=True,
    )

    message = session.add.call_args.args[0]
    assert message.sender_type == "user"
    assert message.account_id == 31
    assert message.thread_id == 51
    assert message.sender_account_id == 7
    assert message.external_message_id == "ig-own-1"
    assert message.is_read is True
    assert message.delivery_status == "sent"
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_outgoing_inbox_message_reconciles_existing_crm_message() -> None:
    account = Account(id=31, username="author", platform="Instagram")
    existing = SimpleNamespace(
        external_message_id="bridgit:queued:91:1795000000",
        delivery_status="queued",
        is_read=False,
    )
    session = AsyncMock()
    session.execute.side_effect = [
        Result([account]),
        Result([11]),
        Result([]),
        Result([existing]),
    ]
    session.scalar.return_value = make_sender()
    db = make_db(session)

    await process_inbound_event(
        db,
        {
            "message_id": "ig-own-1",
            "username": "author",
            "account_login": "sender",
            "direction": "outbound",
            "text": "Наш ответ",
            "timestamp": "1795000002000000",
        },
        SimpleNamespace(),
        allow_outgoing=True,
    )

    assert existing.external_message_id == "ig-own-1"
    assert existing.delivery_status == "sent"
    assert existing.is_read is True
    session.add.assert_not_called()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_unknown_recipient_does_not_fallback_to_another_user() -> None:
    account = Account(id=31, username="author", platform="Instagram")
    session = AsyncMock()
    session.execute.return_value = Result([account])
    session.scalar.return_value = None
    db = make_db(session)

    await process_inbound_event(
        db,
        {
            "message_id": "ig-101",
            "username": "author",
            "account_login": "unknown-sender",
            "text": "Ответ",
        },
        SimpleNamespace(),
    )

    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_ambiguous_author_without_recipient_is_not_assigned() -> None:
    account = Account(id=31, username="author", platform="Instagram")
    session = AsyncMock()
    session.execute.side_effect = [Result([account]), Result([11, 22])]
    db = make_db(session)

    await process_inbound_event(
        db,
        {"message_id": "ig-102", "username": "author", "text": "Ответ"},
        SimpleNamespace(),
    )

    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_duplicate_external_message_is_ignored() -> None:
    account = Account(id=31, username="author", platform="Instagram")
    session = AsyncMock()
    session.execute.side_effect = [
        Result([account]),
        Result([11]),
        Result([91]),
    ]
    session.scalar.return_value = make_sender()
    db = make_db(session)

    await process_inbound_event(
        db,
        {
            "message_id": "ig-100",
            "username": "author",
            "account_login": "sender",
            "text": "Повторный ответ",
        },
        SimpleNamespace(),
    )

    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"message_id": "ig-103", "username": "author", "text": "   "},
        {
            "message_id": "ig-104",
            "username": "sender",
            "direction": "outbound",
            "text": "Наше сообщение",
        },
    ],
)
async def test_empty_and_outbound_events_are_ignored(payload: dict[str, Any]) -> None:
    session = AsyncMock()
    db = make_db(session)
    await process_inbound_event(db, payload, SimpleNamespace())
    session.execute.assert_not_awaited()
    session.add.assert_not_called()
