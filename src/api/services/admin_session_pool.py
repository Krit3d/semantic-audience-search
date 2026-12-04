from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.api.admin_session_schemas import (
    AdminProxyImportResponse,
    AdminProxyListResponse,
    AdminProxyResponse,
    AdminProxySummary,
    AdminSessionAssignProxiesResponse,
    AdminSessionBulkCreateResponse,
    AdminSessionImportResponse,
    AdminSessionListResponse,
    AdminSessionMutationResponse,
    AdminSessionResponse,
    AdminSessionSummary,
)
from src.api.services.instagram_password_cipher import InstagramPasswordCipher
from src.db.database import Database
from src.db.models import AdminTelegramProxy, AdminTelegramSession
from src.utils.proxy import build_telethon_proxy, normalize_proxy_url
from src.utils.url_security import is_allowed_destination

UTC = timezone.utc
ONLINE_AFTER = timedelta(seconds=120)


class AdminSessionError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def phone_mask(session: AdminTelegramSession) -> str:
    if not session.phone_prefix or not session.phone_last4:
        return "Номер скрыт"
    return f"{session.phone_prefix} ••• ••• •• {session.phone_last4[:2]} {session.phone_last4[2:]}"


def session_response(session: AdminTelegramSession, *, now: datetime | None = None) -> AdminSessionResponse:
    current = _as_utc(now or datetime.now(UTC))
    if not session.enabled:
        health = "paused"
    elif session.last_error_code:
        health = "error"
    elif session.last_heartbeat_at is None:
        health = "unknown"
    elif _as_utc(session.last_heartbeat_at) >= current - ONLINE_AFTER:
        health = "online"
    else:
        health = "offline"
    return AdminSessionResponse(
        id=session.id,
        alias=session.alias,
        phone_mask=phone_mask(session),
        proxy_display=session.proxy_display,
        location=session.location,
        status=session.status,
        enabled=session.enabled,
        health=health,
        restart_required=session.restart_required,
        last_heartbeat_at=session.last_heartbeat_at,
        last_error_code=session.last_error_code,
        processed_total=session.processed_total,
        validations_total=session.validations_total,
        auth_status=session.auth_status,
        last_auth_error=session.last_auth_error,
    )


class AdminSessionPoolService:
    def __init__(self, db: Database, settings: Any) -> None:
        self._db = db
        self._settings = settings
        self._bridge = SessionPoolBridgeClient(settings)

    async def list(self) -> AdminSessionListResponse:
        async with self._db.async_session() as session:
            rows = list((await session.execute(
                select(AdminTelegramSession).order_by(AdminTelegramSession.id.asc()),
            )).scalars().all())
        responses = [session_response(row) for row in rows]
        return AdminSessionListResponse(
            summary=AdminSessionSummary(
                total=len(rows),
                available=sum(row.status == "available" for row in rows),
                assigned=sum(row.status == "assigned" for row in rows),
                paused=sum(row.status == "paused" for row in rows),
                errors=sum(row.health == "error" for row in responses),
                online=sum(row.health == "online" for row in responses),
                restart_required=sum(row.restart_required for row in rows),
            ),
            sessions=responses,
        )

    async def get(self, session_id: int) -> AdminSessionResponse:
        async with self._db.async_session() as session:
            row = await session.get(AdminTelegramSession, session_id)
        if row is None:
            raise AdminSessionError(404, "session_not_found", "Сессия не найдена")
        return session_response(row)

    async def register_existing(self, admin_id: int) -> AdminSessionImportResponse:
        payload = await self._bridge.request("POST", "/register-existing", json={"admin_id": admin_id})
        return AdminSessionImportResponse.model_validate(payload)

    async def move(self, session_id: int, destination: str, admin_id: int, key: str) -> AdminSessionMutationResponse:
        payload = await self._bridge.request(
            "POST",
            f"/{session_id}/move",
            json={"destination": destination, "admin_id": admin_id},
            idempotency_key=key,
        )
        return AdminSessionMutationResponse.model_validate(payload)

    async def set_enabled(self, session_id: int, enabled: bool, admin_id: int, key: str) -> AdminSessionMutationResponse:
        payload = await self._bridge.request(
            "POST",
            f"/{session_id}/enabled",
            json={"enabled": enabled, "admin_id": admin_id},
            idempotency_key=key,
        )
        return AdminSessionMutationResponse.model_validate(payload)

    async def upload(
        self,
        *,
        metadata: dict[str, Any],
        session_content: bytes,
        session_filename: str,
        config_content: bytes,
        config_filename: str,
        admin_id: int,
        key: str,
    ) -> AdminSessionMutationResponse:
        payload = await self._bridge.request(
            "POST",
            "/upload",
            data={"metadata": json.dumps(metadata, ensure_ascii=False), "admin_id": str(admin_id)},
            files={
                "session_file": (session_filename, session_content, "application/octet-stream"),
                "config_file": (config_filename, config_content, "application/json"),
            },
            idempotency_key=key,
        )
        return AdminSessionMutationResponse.model_validate(payload)

    async def assign_proxies(self, session_ids: list[int], admin_id: int) -> AdminSessionAssignProxiesResponse:
        payload = await self._bridge.request(
            "POST",
            "/assign-proxies",
            json={"session_ids": session_ids, "admin_id": admin_id},
        )
        return AdminSessionAssignProxiesResponse.model_validate(payload)

    async def bulk_create(self, phones: str, location: str, admin_id: int, concurrency: int = 4) -> AdminSessionBulkCreateResponse:
        payload = await self._bridge.request(
            "POST",
            "/bulk",
            json={"phones": phones, "location": location, "admin_id": admin_id, "concurrency": concurrency},
        )
        return AdminSessionBulkCreateResponse.model_validate(payload)

    async def confirm(self, session_id: int, code: str | None, password: str | None, admin_id: int) -> AdminSessionMutationResponse:
        payload = await self._bridge.request(
            "POST",
            f"/{session_id}/confirm",
            json={"code": code, "password": password, "admin_id": admin_id},
        )
        return AdminSessionMutationResponse.model_validate(payload)

    async def request_new_code(self, session_id: int, admin_id: int) -> AdminSessionResponse:
        payload = await self._bridge.request(
            "POST",
            f"/{session_id}/request-code",
            json={"admin_id": admin_id},
        )
        return AdminSessionResponse.model_validate(payload)


class SessionPoolBridgeClient:
    def __init__(self, settings: Any) -> None:
        self._base_url = str(getattr(settings, "media_bridge_url", "") or "").rstrip("/")
        self._secret = getattr(settings, "media_bridge_secret", None)
        self._allowed_hosts = getattr(settings, "media_bridge_allowed_hosts", [])

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> Any:
        if not self._base_url or not self._secret or not is_allowed_destination(self._base_url, self._allowed_hosts):
            raise AdminSessionError(503, "session_bridge_not_configured", "Связь с сервером сессий не настроена")
        headers = {"X-Bridge-Secret": self._secret}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                response = await client.request(
                    method,
                    f"{self._base_url}/internal/session-pool{path}",
                    headers=headers,
                    json=json,
                    data=data,
                    files=files,
                )
        except httpx.HTTPError:
            raise AdminSessionError(503, "session_bridge_unavailable", "Сервер сессий недоступен") from None
        if response.is_error:
            try:
                detail = response.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            if isinstance(detail, dict) and detail.get("code") and detail.get("message"):
                raise AdminSessionError(response.status_code, str(detail["code"]), str(detail["message"])) from None
            raise AdminSessionError(502, "session_bridge_error", "Сервер сессий вернул ошибку") from None
        try:
            return response.json()
        except ValueError:
            raise AdminSessionError(502, "session_bridge_invalid_response", "Сервер сессий вернул некорректный ответ") from None


class AdminProxyService:
    def __init__(self, db: Database, settings: Any) -> None:
        self._db = db
        self._settings = settings

    def _cipher(self) -> InstagramPasswordCipher:
        key = (
            getattr(self._settings, "telegram_encryption_key", None)
            or getattr(self._settings, "bridgit_encryption_key", None)
        )
        if not key:
            raise AdminSessionError(503, "encryption_not_configured", "Шифрование прокси не настроено")
        try:
            return InstagramPasswordCipher.from_base64(key)
        except ValueError:
            raise AdminSessionError(503, "encryption_not_configured", "Шифрование прокси не настроено") from None

    async def import_proxies(self, content: str) -> AdminProxyImportResponse:
        cipher = self._cipher()
        imported = 0
        duplicates = 0
        rejected = 0
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in content.splitlines():
            value = normalize_proxy_url(raw)
            if not value:
                continue
            try:
                if build_telethon_proxy(value) is None:
                    raise ValueError("empty proxy")
                parsed = urlparse(value)
                if not parsed.hostname or not parsed.port:
                    raise ValueError("invalid proxy")
            except ValueError:
                rejected += 1
                continue
            fingerprint = hashlib.sha256(value.encode("utf-8")).hexdigest()
            if fingerprint in seen:
                duplicates += 1
                continue
            seen.add(fingerprint)
            ciphertext, nonce = cipher.encrypt(value)
            rows.append({
                "url_ciphertext": ciphertext,
                "url_nonce": nonce,
                "fingerprint": fingerprint,
                "display": f"{parsed.hostname}:{parsed.port}",
                "enabled": True,
            })
        if rows:
            async with self._db.async_session() as session:
                result = await session.execute(
                    pg_insert(AdminTelegramProxy).values(rows).on_conflict_do_nothing(
                        index_elements=["fingerprint"],
                    ),
                )
                imported = max(0, int(result.rowcount or 0))
                duplicates += len(rows) - imported
                await session.commit()
        counts = await self._counts()
        return AdminProxyImportResponse(
            imported=imported,
            duplicates=duplicates,
            rejected=rejected,
            total=counts[0],
            available=counts[1],
        )

    async def _counts(self) -> tuple[int, int]:
        async with self._db.async_session() as session:
            total = len((await session.execute(select(AdminTelegramProxy.id))).scalars().all())
            enabled = len((await session.execute(
                select(AdminTelegramProxy.id).where(AdminTelegramProxy.enabled.is_(True)),
            )).scalars().all())
            assigned_enabled = len((await session.execute(
                select(AdminTelegramSession.telegram_proxy_id)
                .where(AdminTelegramSession.telegram_proxy_id.is_not(None))
                .join(AdminTelegramProxy, AdminTelegramProxy.id == AdminTelegramSession.telegram_proxy_id)
                .where(AdminTelegramProxy.enabled.is_(True)),
            )).scalars().all())
        return total, enabled - assigned_enabled

    async def list(self) -> AdminProxyListResponse:
        async with self._db.async_session() as session:
            rows = (await session.execute(
                select(AdminTelegramProxy, AdminTelegramSession)
                .outerjoin(
                    AdminTelegramSession,
                    AdminTelegramSession.telegram_proxy_id == AdminTelegramProxy.id,
                )
                .order_by(AdminTelegramProxy.id.asc()),
            )).all()
        now = datetime.now(UTC)
        responses = [self._response(proxy, assigned, now) for proxy, assigned in rows]
        return AdminProxyListResponse(
            summary=AdminProxySummary(
                total=len(rows),
                available=sum(assigned is None and proxy.enabled for proxy, assigned in rows),
                assigned=sum(assigned is not None for _, assigned in rows),
                disabled=sum(not proxy.enabled for proxy, _ in rows),
                online=sum(response.health == "online" for response in responses),
            ),
            proxies=responses,
        )

    @staticmethod
    def _response(proxy: AdminTelegramProxy, assigned: AdminTelegramSession | None, now: datetime) -> AdminProxyResponse:
        if not proxy.enabled:
            health = "disabled"
        elif proxy.last_error_code:
            health = "error"
        elif proxy.last_check_at is None:
            health = "unknown"
        elif _as_utc(proxy.last_check_at) >= now - ONLINE_AFTER:
            health = "online"
        else:
            health = "offline"
        return AdminProxyResponse(
            id=proxy.id,
            display=proxy.display,
            enabled=proxy.enabled,
            health=health,
            assigned_session_id=assigned.id if assigned else None,
            assigned_alias=assigned.alias if assigned else None,
            assigned_location=assigned.location if assigned else None,
            last_check_at=proxy.last_check_at,
            last_error_code=proxy.last_error_code,
        )
