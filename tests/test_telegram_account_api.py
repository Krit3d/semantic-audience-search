from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from src.api.dependencies import get_current_user
from src.api.routers.crm.telegram_accounts import get_telegram_account_service, router
from src.api.services.telegram_accounts import TelegramAccountService, TelegramAccountServiceError
from src.api.telegram_schemas import TelegramAccountResponse
from src.db.models import User


class FakeTelegramService:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    @staticmethod
    def response(account_id: int = 9, status: str = "awaiting_code") -> TelegramAccountResponse:
        now = datetime.now(timezone.utc)
        return TelegramAccountResponse(
            id=account_id,
            phone="+79991234567",
            login="+79991234567",
            username=None,
            brand_id=3,
            status=status,
            action_required="code" if status == "awaiting_code" else None,
            platform="telegram",
            provider="telethon",
            rotation_enabled=False,
            created_at=now,
            updated_at=now,
        )

    async def list_accounts(self, user_id: int):
        return [self.response()]

    async def get_account(self, user_id: int, account_id: int):
        if user_id != 11:
            raise TelegramAccountServiceError(404, "account_not_found", "Telegram-аккаунт не найден")
        return self.response(account_id)

    async def add_account(self, *args):
        self.calls.append(args)
        return self.response()

    async def add_accounts(self, *args):
        self.calls.append(args)
        return {"accounts": [self.response()], "rejected": [], "available_proxies": 9}

    async def proxy_pool(self):
        return {"total": 10, "available": 9, "assigned": 1, "disabled": 0}

    async def import_proxies(self, *args):
        self.calls.append(args)
        return {"imported": 1, "duplicates": 0, "rejected": 0, "available": 9}

    async def confirm_account(self, *args):
        self.calls.append(args)
        status = "awaiting_password" if args[-1] is None else "ok"
        return self.response(status=status)

    async def delete_account(self, user_id: int, account_id: int):
        self.calls.append((user_id, account_id))
        return {"status": "deleted", "id": account_id, "login": "+79991234567", "was_last_account": True}


def make_app(service: FakeTelegramService) -> FastAPI:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/crm")

    async def user() -> User:
        return User(id=11, email="owner@example.invalid", password_hash="")

    app.dependency_overrides[get_current_user] = user
    app.dependency_overrides[get_telegram_account_service] = lambda: service

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request, exc):
        return JSONResponse(
            status_code=400,
            content={"detail": {"code": "validation_error", "message": "invalid", "field": str(exc.errors()[0]["loc"][-1])}},
        )

    return app


@pytest.mark.asyncio
async def test_add_account_accepts_only_phone_and_brand() -> None:
    service = FakeTelegramService()
    transport = httpx.ASGITransport(app=make_app(service))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/crm/telegram-accounts",
            json={"phone": "+7 (999) 123-45-67", "brand_id": 3},
        )
    assert response.status_code == 201
    assert service.calls[0] == (11, "+79991234567", 3)
    assert response.json()["platform"] == "telegram"
    assert response.json()["provider"] == "telethon"
    assert response.json()["action_required"] == "code"


@pytest.mark.asyncio
async def test_bulk_add_accepts_phone_list_content() -> None:
    service = FakeTelegramService()
    transport = httpx.ASGITransport(app=make_app(service))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/crm/telegram-accounts/bulk",
            json={"content": "79991234567\n8 (999) 123-45-68", "brand_id": 3},
        )
    assert response.status_code == 201
    assert service.calls[0] == (11, "79991234567\n8 (999) 123-45-68", 3)
    assert response.json()["available_proxies"] == 9


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"phone": "not-a-phone"}, "phone"),
        ({"phone": "+79991234567", "api_id": 1}, "api_id"),
        ({"phone": "+79991234567", "api_hash": "hash"}, "api_hash"),
        ({"phone": "+79991234567", "proxy_url": "socks5://proxy.invalid"}, "proxy_url"),
        ({"phone": "+79991234567", "unknown": True}, "unknown"),
    ],
)
async def test_invalid_add_payload_returns_400(payload: dict, field: str) -> None:
    transport = httpx.ASGITransport(app=make_app(FakeTelegramService()))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/api/v1/crm/telegram-accounts", json=payload)
    assert response.status_code == 400
    assert response.json()["detail"]["field"] == field


@pytest.mark.asyncio
async def test_confirm_accepts_code_and_cloud_password() -> None:
    service = FakeTelegramService()
    transport = httpx.ASGITransport(app=make_app(service))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        code_response = await client.post(
            "/api/v1/crm/telegram-accounts/9/confirm",
            json={"code": " 12-345 "},
        )
        password_response = await client.post(
            "/api/v1/crm/telegram-accounts/9/confirm",
            json={"password": "cloud-password"},
        )
    assert code_response.status_code == 200
    assert password_response.status_code == 200
    assert service.calls[0] == (11, 9, "12345", None)
    assert service.calls[1] == (11, 9, None, "cloud-password")
    assert "cloud-password" not in password_response.text


@pytest.mark.asyncio
async def test_confirm_requires_code_or_password() -> None:
    transport = httpx.ASGITransport(app=make_app(FakeTelegramService()))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/api/v1/crm/telegram-accounts/9/confirm", json={})
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_foreign_account_returns_404() -> None:
    app = make_app(FakeTelegramService())

    async def stranger() -> User:
        return User(id=12, email="stranger@example.invalid", password_hash="")

    app.dependency_overrides[get_current_user] = stranger
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/crm/telegram-accounts/9")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "account_not_found"


def test_session_files_use_account_id_template(tmp_path: Path) -> None:
    settings = SimpleNamespace(
        session_dir=tmp_path / "sessions",
        telegram_outreach_session_dir=tmp_path / "persistent" / "outreach",
    )
    service = TelegramAccountService(object(), settings)
    session_path, config_path = service.session_paths(42)
    assert session_path == tmp_path / "persistent" / "outreach" / "telegram_42.session"
    assert config_path == tmp_path / "persistent" / "outreach" / "telegram_42.json"


def test_shared_api_credentials_are_loaded_from_persistent_session_dir(tmp_path: Path) -> None:
    settings = SimpleNamespace(
        session_dir=tmp_path / "sessions",
        telegram_outreach_session_dir=tmp_path / "outreach",
    )
    (tmp_path / "outreach").mkdir()
    (tmp_path / "outreach" / "telegram_api_credentials.json").write_text(
        '{"api_id": 12345, "api_hash": "server-hash"}',
        encoding="utf-8",
    )
    service = TelegramAccountService(object(), settings)
    assert service._load_api_credentials() == (12345, "server-hash")


@pytest.mark.asyncio
@pytest.mark.parametrize("credentials", [None, '{"api_id": 0, "api_hash": ""}', '{}'])
async def test_unconfigured_shared_api_credentials_fail_before_db_or_network(
    tmp_path: Path,
    credentials: str | None,
) -> None:
    settings = SimpleNamespace(
        session_dir=tmp_path / "sessions",
        telegram_outreach_session_dir=tmp_path / "outreach",
    )
    if credentials is not None:
        (tmp_path / "outreach").mkdir()
        (tmp_path / "outreach" / "telegram_api_credentials.json").write_text(credentials, encoding="utf-8")
    service = TelegramAccountService(object(), settings)
    with pytest.raises(TelegramAccountServiceError) as error:
        await service.add_account(11, "+79991234567", None)
    assert error.value.status_code == 503
    assert error.value.code == "telegram_api_not_configured"
