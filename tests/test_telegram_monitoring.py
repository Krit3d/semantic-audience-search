from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from src.api.dependencies import get_current_user
from src.api.routers.crm.telegram_accounts import (
    get_telegram_account_service,
    get_telegram_monitoring_service,
    router,
)
from src.api.services.telegram_monitoring import TelegramMonitoringService
from src.api.telegram_schemas import (
    TelegramMonitoringProxyPool,
    TelegramMonitoringResponse,
    TelegramMonitoringTotals,
)
from src.db.models import User

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


class FakeMonitoringService:
    def __init__(self) -> None:
        self.calls: list[int] = []

    async def profile(self, user_id: int) -> TelegramMonitoringResponse:
        self.calls.append(user_id)
        return TelegramMonitoringResponse(
            profile_id=user_id,
            generated_at=NOW,
            health_stale_after_seconds=120,
            hour_start=NOW - timedelta(hours=1),
            day_start=NOW.replace(hour=0, minute=0),
            totals=TelegramMonitoringTotals(
                accounts_total=1,
                authorized=1,
                working=1,
                needs_attention=0,
                with_proxy=1,
                messages_total=5,
                messages_last_hour=2,
                messages_today=3,
                authors_total=4,
                authors_last_hour=1,
                authors_today=2,
            ),
            proxies=TelegramMonitoringProxyPool(
                total=10,
                available=8,
                assigned=2,
                assigned_to_profile=1,
                disabled=0,
            ),
            accounts=[],
        )


class FakeAccountService:
    def __init__(self) -> None:
        self.pool_calls = 0

    async def proxy_pool(self):
        self.pool_calls += 1
        return {"total": 10, "available": 8, "assigned": 2, "disabled": 0}


def make_app(*, is_admin: bool, monitoring: FakeMonitoringService, accounts: FakeAccountService) -> FastAPI:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/crm")

    async def user() -> User:
        return User(
            id=11,
            email="admin@example.invalid",
            password_hash="",
            is_active=True,
            is_admin=is_admin,
        )

    app.dependency_overrides[get_current_user] = user
    app.dependency_overrides[get_telegram_monitoring_service] = lambda: monitoring
    app.dependency_overrides[get_telegram_account_service] = lambda: accounts
    return app


@pytest.mark.asyncio
async def test_monitoring_is_admin_only_and_profile_scoped() -> None:
    monitoring = FakeMonitoringService()
    accounts = FakeAccountService()
    app = make_app(is_admin=False, monitoring=monitoring, accounts=accounts)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        forbidden = await client.get("/api/v1/crm/telegram-accounts/monitoring")
        pool_forbidden = await client.get("/api/v1/crm/telegram-accounts/proxy-pool")

    assert forbidden.status_code == 403
    assert pool_forbidden.status_code == 403
    assert monitoring.calls == []
    assert accounts.pool_calls == 0

    app.dependency_overrides[get_current_user] = lambda: User(
        id=11,
        email="admin@example.invalid",
        password_hash="",
        is_active=True,
        is_admin=True,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/api/v1/crm/telegram-accounts/monitoring")
        pool = await client.get("/api/v1/crm/telegram-accounts/proxy-pool")

    assert response.status_code == 200
    assert response.json()["profile_id"] == 11
    assert response.json()["totals"]["messages_last_hour"] == 2
    assert "url_ciphertext" not in response.text
    assert monitoring.calls == [11]
    assert pool.status_code == 200
    assert accounts.pool_calls == 1


def test_working_requires_fresh_heartbeat_and_enabled_proxy() -> None:
    account = SimpleNamespace(
        id=9,
        normalized_login="+79991234567",
        login="@sender",
        status="ok",
        rotation_enabled=True,
        telegram_proxy_id=5,
        remote_status="authorized",
        last_polled_at=NOW,
        last_error_code=None,
    )
    working = TelegramMonitoringService._account(account, True, {}, NOW - timedelta(seconds=120))
    stale = TelegramMonitoringService._account(account, True, {}, NOW + timedelta(seconds=1))
    disabled_proxy = TelegramMonitoringService._account(account, False, {}, NOW - timedelta(seconds=120))

    assert working.working is True
    assert working.authorized is True
    assert stale.working is False
    assert stale.authorized is True
    assert disabled_proxy.working is False

