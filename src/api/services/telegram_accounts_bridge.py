from __future__ import annotations

from typing import Any

import httpx

from src.api.services.telegram_accounts import TelegramAccountServiceError
from src.api.telegram_schemas import (
    TelegramAccountBulkResponse,
    TelegramAccountDeleteResponse,
    TelegramAccountResponse,
    TelegramProxyImportResponse,
    TelegramProxyPoolResponse,
)
from src.utils.url_security import is_allowed_destination


class TelegramAccountBridgeService:
    """Runs Telegram account operations on the German session host."""

    def __init__(
        self,
        settings: Any,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = str(getattr(settings, "media_bridge_url", "") or "").rstrip("/")
        self._secret = getattr(settings, "media_bridge_secret", None)
        self._allowed_hosts = getattr(settings, "media_bridge_allowed_hosts", [])
        self._transport = transport

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, int] | None = None,
    ) -> Any:
        if (
            not self._base_url
            or not self._secret
            or not is_allowed_destination(self._base_url, self._allowed_hosts)
        ):
            raise TelegramAccountServiceError(
                503,
                "telegram_bridge_not_configured",
                "Связь с сервером Telegram-сессий не настроена. Обратитесь к администратору",
            )
        try:
            async with httpx.AsyncClient(timeout=120.0, transport=self._transport) as client:
                response = await client.request(
                    method,
                    f"{self._base_url}/internal/telegram-accounts{path}",
                    headers={"X-Bridge-Secret": self._secret},
                    json=json,
                    params=params,
                )
        except httpx.HTTPError:
            raise TelegramAccountServiceError(
                503,
                "telegram_bridge_unavailable",
                "Сервер Telegram-сессий недоступен. Попробуйте позже",
            ) from None

        if response.is_error:
            try:
                detail = response.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            if isinstance(detail, dict) and detail.get("code") and detail.get("message"):
                raise TelegramAccountServiceError(
                    response.status_code,
                    str(detail["code"]),
                    str(detail["message"]),
                    str(detail["field"]) if detail.get("field") is not None else None,
                )
            raise TelegramAccountServiceError(
                502,
                "telegram_bridge_error",
                "Сервер Telegram-сессий вернул ошибку. Попробуйте позже",
            )
        try:
            return response.json()
        except ValueError:
            raise TelegramAccountServiceError(
                502,
                "telegram_bridge_invalid_response",
                "Сервер Telegram-сессий вернул некорректный ответ",
            ) from None

    async def list_accounts(self, user_id: int) -> list[TelegramAccountResponse]:
        payload = await self._request("GET", "", params={"user_id": user_id})
        return [TelegramAccountResponse.model_validate(item) for item in payload]

    async def get_account(self, user_id: int, account_id: int) -> TelegramAccountResponse:
        payload = await self._request("GET", f"/{account_id}", params={"user_id": user_id})
        return TelegramAccountResponse.model_validate(payload)

    async def add_account(
        self,
        user_id: int,
        phone: str,
        brand_id: int | None,
    ) -> TelegramAccountResponse:
        payload = await self._request(
            "POST",
            "",
            json={"user_id": user_id, "phone": phone, "brand_id": brand_id},
        )
        return TelegramAccountResponse.model_validate(payload)

    async def confirm_account(
        self,
        user_id: int,
        account_id: int,
        code: str | None,
        password: str | None,
    ) -> TelegramAccountResponse:
        payload = await self._request(
            "POST",
            f"/{account_id}/confirm",
            json={"user_id": user_id, "code": code, "password": password},
        )
        return TelegramAccountResponse.model_validate(payload)

    async def add_accounts(
        self,
        user_id: int,
        content: str,
        brand_id: int | None,
    ) -> TelegramAccountBulkResponse:
        payload = await self._request(
            "POST",
            "/bulk",
            json={"user_id": user_id, "content": content, "brand_id": brand_id},
        )
        return TelegramAccountBulkResponse.model_validate(payload)

    async def proxy_pool(self) -> TelegramProxyPoolResponse:
        payload = await self._request("GET", "/proxy-pool")
        return TelegramProxyPoolResponse.model_validate(payload)

    async def import_proxies(self, content: str) -> TelegramProxyImportResponse:
        payload = await self._request("POST", "/proxy-pool/import", json={"content": content})
        return TelegramProxyImportResponse.model_validate(payload)

    async def delete_account(self, user_id: int, account_id: int) -> TelegramAccountDeleteResponse:
        payload = await self._request(
            "DELETE",
            f"/{account_id}",
            params={"user_id": user_id},
        )
        return TelegramAccountDeleteResponse.model_validate(payload)
