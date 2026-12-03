from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, Request

from src.api.routers.crm.telegram_accounts import get_telegram_account_service
from src.api.services.telegram_accounts_bridge import TelegramAccountBridgeService
from src.api.telegram_schemas import TelegramAccountResponse
from src.utils import media_bridge


def account_response() -> dict:
    now = datetime.now(timezone.utc).isoformat()
    return {
        "id": 9,
        "phone": "+79991234567",
        "login": "+79991234567",
        "username": None,
        "brand_id": 3,
        "status": "awaiting_code",
        "action_required": "code",
        "platform": "telegram",
        "provider": "telethon",
        "rotation_enabled": False,
        "created_at": now,
        "updated_at": now,
    }


class FakeLocalTelegramService:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def add_account(self, *args):
        self.calls.append(args)
        return TelegramAccountResponse.model_validate(account_response())


def test_api_selects_german_bridge_when_configured() -> None:
    app = FastAPI()
    app.state.settings = SimpleNamespace(media_bridge_url="http://100.0.0.2:8090")
    request = Request({"type": "http", "app": app})
    service = get_telegram_account_service(request, db=object())
    assert isinstance(service, TelegramAccountBridgeService)


@pytest.mark.asyncio
async def test_bridge_client_sends_account_authorization_to_german() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == "http://100.0.0.2:8090/internal/telegram-accounts"
        assert request.headers["X-Bridge-Secret"] == "bridge-secret"
        assert await request.aread() == b'{"user_id":11,"phone":"+79991234567","brand_id":3}'
        return httpx.Response(200, json=account_response())

    settings = SimpleNamespace(
        media_bridge_url="http://100.0.0.2:8090",
        media_bridge_secret="bridge-secret",
        media_bridge_allowed_hosts=["100.0.0.2"],
    )
    service = TelegramAccountBridgeService(settings, transport=httpx.MockTransport(handler))
    response = await service.add_account(11, "+79991234567", 3)
    assert response.id == 9
    assert response.action_required == "code"


@pytest.mark.asyncio
async def test_german_bridge_requires_secret_and_uses_local_service(monkeypatch) -> None:
    monkeypatch.setattr(
        media_bridge,
        "Settings",
        lambda: SimpleNamespace(media_bridge_secret="bridge-secret"),
    )
    service = FakeLocalTelegramService()
    media_bridge.app.state.telegram_account_service = service
    try:
        transport = httpx.ASGITransport(app=media_bridge.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://german") as client:
            forbidden = await client.post(
                "/internal/telegram-accounts",
                json={"user_id": 11, "phone": "+79991234567", "brand_id": 3},
            )
            accepted = await client.post(
                "/internal/telegram-accounts",
                headers={"X-Bridge-Secret": "bridge-secret"},
                json={"user_id": 11, "phone": "+79991234567", "brand_id": 3},
            )
    finally:
        del media_bridge.app.state.telegram_account_service

    assert forbidden.status_code == 403
    assert accepted.status_code == 200
    assert service.calls == [(11, "+79991234567", 3)]


@pytest.mark.asyncio
async def test_bridge_client_sends_bulk_authorization_to_german() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == "http://100.0.0.2:8090/internal/telegram-accounts/bulk"
        assert request.headers["X-Bridge-Secret"] == "bridge-secret"
        assert await request.aread() == b'{"user_id":11,"content":"79991234567","brand_id":3}'
        return httpx.Response(200, json={
            "accounts": [account_response()],
            "rejected": [],
            "available_proxies": 8,
        })

    settings = SimpleNamespace(
        media_bridge_url="http://100.0.0.2:8090",
        media_bridge_secret="bridge-secret",
        media_bridge_allowed_hosts=["100.0.0.2"],
    )
    service = TelegramAccountBridgeService(settings, transport=httpx.MockTransport(handler))
    response = await service.add_accounts(11, "79991234567", 3)
    assert response.accounts[0].id == 9
    assert response.available_proxies == 8
