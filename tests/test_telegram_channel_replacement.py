from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from src.api.routers.crm import deals as deals_module
from src.api.routers.crm.deals import replace_deal_channel
from src.api.schemas import ChannelReplaceRequest


def async_context(value: object) -> AsyncMock:
    context = AsyncMock()
    context.__aenter__.return_value = value
    return context


def route_setup() -> tuple[AsyncMock, AsyncMock, SimpleNamespace]:
    deal = SimpleNamespace(
        id=21,
        user_id=11,
        account_id=31,
        account=SimpleNamespace(),
        instagram_account_id=99,
    )
    session = AsyncMock()
    session.scalar.return_value = deal
    db = AsyncMock()
    db.async_session = MagicMock(return_value=async_context(session))
    return db, session, deal


@pytest.mark.asyncio
async def test_replace_channel_rotates_telegram_sender(monkeypatch: pytest.MonkeyPatch) -> None:
    db, session, deal = route_setup()
    current = SimpleNamespace(sender_account_id=7, status="active")
    new_sender = SimpleNamespace(id=8)
    get_current = AsyncMock(return_value=current)
    select_sender = AsyncMock(return_value=new_sender)
    replace = AsyncMock()
    expected = object()
    monkeypatch.setattr(deals_module, "lock_user", AsyncMock())
    monkeypatch.setattr(deals_module, "get_current_channel", get_current)
    monkeypatch.setattr(deals_module, "select_available_sender", select_sender)
    monkeypatch.setattr(deals_module, "replace_channel", replace)
    monkeypatch.setattr(deals_module, "_deal_item", lambda *args, **kwargs: expected)

    result = await replace_deal_channel(
        21,
        ChannelReplaceRequest(),
        current_user=SimpleNamespace(id=11),
        db=db,
    )

    assert result is expected
    get_current.assert_awaited_once_with(session, 11, 31, "telegram")
    select_sender.assert_awaited_once_with(session, 11, "telegram", frozenset({7}))
    replace.assert_awaited_once_with(session, old_channel=current, new_sender=new_sender, deal=deal)
    assert deal.instagram_account_id == 99
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_replace_channel_rejects_instagram_sender(monkeypatch: pytest.MonkeyPatch) -> None:
    db, _, _ = route_setup()
    session = db.async_session.return_value.__aenter__.return_value
    session.get.return_value = SimpleNamespace(
        id=7,
        user_id=11,
        platform="instagram",
        provider="bridgit",
        status="ok",
        deleted_at=None,
    )
    monkeypatch.setattr(deals_module, "lock_user", AsyncMock())
    monkeypatch.setattr(deals_module, "get_current_channel", AsyncMock(return_value=None))

    with pytest.raises(HTTPException) as error:
        await replace_deal_channel(
            21,
            ChannelReplaceRequest(sender_account_id=7),
            current_user=SimpleNamespace(id=11),
            db=db,
        )

    assert error.value.status_code == 409
    assert error.value.detail == "Выбранный Telegram-аккаунт недоступен"
