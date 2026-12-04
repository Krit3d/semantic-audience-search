from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from telethon import TelegramClient
from telethon.errors import (
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    RPCError,
    SessionPasswordNeededError,
)
from telethon.network.connection.tcpintermediate import ConnectionTcpIntermediate
from telethon.network.connection.tcpmtproxy import ConnectionTcpMTProxyRandomizedIntermediate

from src.api.admin_session_schemas import (
    AdminSessionAssignProxiesResponse,
    AdminSessionBulkCreateResponse,
    AdminSessionMutationResponse,
    AdminSessionRejectedPhone,
    AdminSessionResponse,
)
from src.api.services.admin_session_files import AdminSessionFileService, LOCATIONS, SESSION_ROOT
from src.api.services.admin_session_pool import AdminSessionError, session_response
from src.api.telegram_schemas import normalize_phone_input
from src.db.models import AdminTelegramProxy, AdminTelegramSession
from src.utils.proxy import build_telethon_proxy

logger = logging.getLogger(__name__)
UTC = timezone.utc


class AdminSessionAuthService(AdminSessionFileService):
    _code_task: asyncio.Task[Any] | None = None
    _code_concurrency = 4

    async def assign_proxies(self, session_ids: list[int], admin_id: int) -> AdminSessionAssignProxiesResponse:
        responses: list[AdminSessionResponse] = []
        rejected: list[dict[str, str]] = []
        for session_id in dict.fromkeys(session_ids):
            proxy: AdminTelegramProxy | None = None
            try:
                async with self._db.async_session() as session:
                    async with session.begin():
                        row = await session.scalar(
                            select(AdminTelegramSession)
                            .where(AdminTelegramSession.id == session_id)
                            .with_for_update(),
                        )
                        if row is None:
                            raise AdminSessionError(404, "session_not_found", "Сессия не найдена")
                        if row.telegram_proxy_id is not None:
                            proxy = await session.get(AdminTelegramProxy, row.telegram_proxy_id)
                        else:
                            proxy = (await session.execute(
                                select(AdminTelegramProxy)
                                .where(
                                    AdminTelegramProxy.enabled.is_(True),
                                    ~select(AdminTelegramSession.id).where(
                                        AdminTelegramSession.telegram_proxy_id == AdminTelegramProxy.id,
                                    ).exists(),
                                )
                                .order_by(AdminTelegramProxy.id.asc())
                                .limit(1)
                                .with_for_update(skip_locked=True),
                            )).scalar_one_or_none()
                            if proxy is None:
                                raise AdminSessionError(409, "no_free_proxy", "Нет свободного прокси")
                            row.telegram_proxy_id = proxy.id
                        if proxy is None or not proxy.enabled:
                            raise AdminSessionError(409, "proxy_unavailable", "Закреплённый прокси недоступен")
                        row.proxy_ciphertext = proxy.url_ciphertext
                        row.proxy_nonce = proxy.url_nonce
                        row.proxy_display = proxy.display
                        row.updated_by = admin_id
            except AdminSessionError as error:
                rejected.append({"session_id": str(session_id), "reason": error.message})
                continue
            if proxy is not None:
                await self._update_proxy_config(session_id, proxy)
            async with self._db.async_session() as session:
                row = await session.get(AdminTelegramSession, session_id)
                responses.append(session_response(row))
        return AdminSessionAssignProxiesResponse(sessions=responses, rejected=rejected)

    async def _update_proxy_config(self, session_id: int, proxy: AdminTelegramProxy) -> None:
        async with self._db.async_session() as session:
            row = await session.get(AdminTelegramSession, session_id)
            if row is None:
                return
            location = row.location
            storage_name = row.storage_name
        config_path = self._safe_path(location, storage_name, ".json")
        if not config_path.exists():
            return
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
            proxy_url = self._cipher().decrypt(proxy.url_ciphertext, proxy.url_nonce)
            config["proxy_url"] = proxy_url
            temporary = config_path.with_name(f".{config_path.name}.tmp")
            temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.chmod(0o600)
            temporary.replace(config_path)
        except (OSError, ValueError) as error:
            raise AdminSessionError(409, "proxy_config_failed", "Не удалось обновить прокси в JSON сессии") from error

    async def bulk_create(self, phones: str, location: str, admin_id: int, concurrency: int = 4) -> AdminSessionBulkCreateResponse:
        if location not in LOCATIONS or location == "pool":
            raise AdminSessionError(400, "invalid_location", "Для обработки выберите contact, crawler или parser")
        accounts: list[AdminSessionResponse] = []
        rejected: list[AdminSessionRejectedPhone] = []
        seen: set[str] = set()
        for raw in phones.splitlines():
            value = raw.strip()
            if not value:
                continue
            try:
                phone = normalize_phone_input(value)
                if phone in seen:
                    continue
                seen.add(phone)
                accounts.append(await self._create_pending(phone, location, admin_id))
            except AdminSessionError as error:
                rejected.append(AdminSessionRejectedPhone(value=value, reason=error.message))
            except ValueError:
                rejected.append(AdminSessionRejectedPhone(value=value, reason="Некорректный номер телефона"))
        self.start_code_queue(concurrency)
        return AdminSessionBulkCreateResponse(accounts=accounts, rejected=rejected)

    async def _create_pending(self, phone: str, location: str, admin_id: int) -> AdminSessionResponse:
        phone_fingerprint = self._phone_fingerprint(phone)
        async with self._db.async_session() as session:
            async with session.begin():
                await self._lock_keys(session, [phone_fingerprint])
                existing = await session.scalar(
                    select(AdminTelegramSession).where(
                        AdminTelegramSession.phone_fingerprint == phone_fingerprint,
                    ),
                )
                if existing is not None:
                    return session_response(existing)
                proxy = (await session.execute(
                    select(AdminTelegramProxy)
                    .where(
                        AdminTelegramProxy.enabled.is_(True),
                        ~select(AdminTelegramSession.id).where(
                            AdminTelegramSession.telegram_proxy_id == AdminTelegramProxy.id,
                        ).exists(),
                    )
                    .order_by(AdminTelegramProxy.id.asc())
                    .limit(1)
                    .with_for_update(skip_locked=True),
                )).scalar_one_or_none()
                if proxy is None:
                    raise AdminSessionError(409, "no_free_proxy", "Нет свободного прокси")
                row = AdminTelegramSession(
                    alias=f"Contact {phone[-4:]}",
                    storage_name=f"session_{uuid.uuid4().hex}.session",
                    **self._phone_fields(phone),
                    session_fingerprint=hashlib.sha256(f"{phone_fingerprint}:{uuid.uuid4().hex}".encode()).hexdigest(),
                    proxy_ciphertext=proxy.url_ciphertext,
                    proxy_nonce=proxy.url_nonce,
                    proxy_display=proxy.display,
                    telegram_proxy_id=proxy.id,
                    location=location,
                    status="available",
                    enabled=False,
                    restart_required=True,
                    auth_status="queued",
                    updated_by=admin_id,
                )
                session.add(row)
                await session.flush()
                return session_response(row)

    def start_code_queue(self, concurrency: int = 4) -> None:
        self._code_concurrency = max(1, min(8, concurrency))
        task = self._code_task
        if task is not None and not task.done():
            return
        self._code_task = asyncio.create_task(self._process_code_queue())
        self._code_task.add_done_callback(self._log_code_queue_result)

    @staticmethod
    def _log_code_queue_result(task: asyncio.Task[Any]) -> None:
        try:
            task.result()
        except Exception:
            logger.exception("Admin session code queue failed")

    async def request_new_code(self, session_id: int) -> AdminSessionResponse:
        async with self._db.async_session() as session:
            async with session.begin():
                row = await session.scalar(
                    select(AdminTelegramSession)
                    .where(AdminTelegramSession.id == session_id)
                    .with_for_update(),
                )
                if row is None:
                    raise AdminSessionError(404, "session_not_found", "Сессия не найдена")
                if row.auth_status == "ok":
                    raise AdminSessionError(409, "invalid_auth_state", "Сессия уже авторизована")
                row.auth_status = "queued"
                row.last_auth_error = None
                row.auth_retry_at = None
                row.auth_phone_code_hash_ciphertext = None
                row.auth_phone_code_hash_nonce = None
                row.auth_code_expires_at = None
                response = session_response(row)
        self.start_code_queue()
        return response

    async def _claim_next_code_session(self) -> int | None:
        now = datetime.now(UTC)
        async with self._db.async_session() as session:
            async with session.begin():
                row = (await session.execute(
                    select(AdminTelegramSession)
                    .where(
                        AdminTelegramSession.auth_status == "queued",
                        (AdminTelegramSession.auth_retry_at.is_(None))
                        | (AdminTelegramSession.auth_retry_at <= now),
                    )
                    .order_by(AdminTelegramSession.id.asc())
                    .limit(1)
                    .with_for_update(skip_locked=True),
                )).scalar_one_or_none()
                if row is None:
                    return None
                row.auth_status = "in_progress"
                return row.id

    async def _wait_for_next_retry(self) -> bool:
        async with self._db.async_session() as session:
            retry_at = await session.scalar(
                select(func.min(AdminTelegramSession.auth_retry_at)).where(
                    AdminTelegramSession.auth_status == "queued",
                    AdminTelegramSession.auth_retry_at.is_not(None),
                ),
            )
        if retry_at is None:
            return False
        delay = max(1.0, (retry_at - datetime.now(UTC)).total_seconds())
        await asyncio.sleep(min(delay, 30.0))
        return True

    async def _process_code_queue(self) -> None:
        pending: set[asyncio.Task[Any]] = set()
        try:
            while True:
                while len(pending) < self._code_concurrency:
                    session_id = await self._claim_next_code_session()
                    if session_id is None:
                        break
                    task = asyncio.create_task(self._request_code(session_id))
                    pending.add(task)
                if not pending:
                    if not await self._wait_for_next_retry():
                        return
                    continue
                done, pending = await asyncio.wait(
                    pending,
                    timeout=1.0,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in done:
                    try:
                        task.result()
                    except Exception:
                        logger.exception("Session code request task failed")
        finally:
            for task in pending:
                task.cancel()

    def _load_api_credentials(self) -> tuple[int, str]:
        path = SESSION_ROOT / "outreach" / "telegram_api_credentials.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            api_id = int(payload["api_id"])
            api_hash = str(payload["api_hash"]).strip()
            if api_id <= 0 or not api_hash:
                raise ValueError
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            raise AdminSessionError(503, "telegram_api_not_configured", "Telegram API не настроен на german") from None
        return api_id, api_hash

    def _client(self, row: AdminTelegramSession, proxy_url: str) -> TelegramClient:
        proxy = build_telethon_proxy(proxy_url)
        if proxy is None:
            raise AdminSessionError(409, "proxy_required", "Для авторизации требуется прокси")
        api_id, api_hash = self._load_api_credentials()
        session_path = self._safe_path(row.location, row.storage_name)
        session_path.parent.mkdir(parents=True, exist_ok=True)
        kwargs: dict[str, Any] = {
            "device_model": "PC 64bit",
            "system_version": "Windows 10",
            "app_version": "4.16.8",
            "lang_code": "en",
            "system_lang_code": "en-US",
            "timeout": 45,
            "connection": ConnectionTcpIntermediate,
        }
        if proxy.pop("is_mtproxy", False):
            kwargs["connection"] = ConnectionTcpMTProxyRandomizedIntermediate
            kwargs["proxy"] = (proxy["addr"], proxy["port"], proxy["secret"])
        else:
            kwargs["proxy"] = proxy
        return TelegramClient(str(session_path.with_suffix("")), api_id, api_hash, **kwargs)

    def _write_auth_config(self, row: AdminTelegramSession, proxy_url: str) -> None:
        api_id, api_hash = self._load_api_credentials()
        path = self._safe_path(row.location, row.storage_name, ".json")
        config = {
            "api_id": api_id,
            "api_hash": api_hash,
            "proxy_url": proxy_url,
            "device_model": "PC 64bit",
            "system_version": "Windows 10",
            "app_version": "4.16.8",
            "lang_code": "en",
            "system_lang_code": "en-US",
        }
        temporary = path.with_name(f".{path.name}.tmp")
        temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.chmod(0o600)
        temporary.replace(path)
        try:
            self._safe_path(row.location, row.storage_name).chmod(0o600)
        except OSError:
            pass

    def _proxy_url(self, row: AdminTelegramSession, proxy: AdminTelegramProxy) -> str:
        try:
            return self._cipher().decrypt(proxy.url_ciphertext, proxy.url_nonce)
        except ValueError:
            raise AdminSessionError(503, "proxy_config_invalid", "Не удалось расшифровать прокси") from None

    async def _request_code(self, session_id: int) -> None:
        async with self._db.async_session() as session:
            row = await session.get(AdminTelegramSession, session_id)
            if row is None:
                return
            proxy = await session.get(AdminTelegramProxy, row.telegram_proxy_id)
            if proxy is None:
                raise AdminSessionError(409, "proxy_unavailable", "Закреплённый прокси недоступен")
            proxy_url = self._proxy_url(row, proxy)
        client = self._client(row, proxy_url)
        try:
            await client.connect()
            if await client.is_user_authorized():
                await self._finalize(row, proxy_url)
            else:
                sent = await client.send_code_request(self._cipher().decrypt(row.phone_ciphertext, row.phone_nonce))
                ciphertext, nonce = self._cipher().encrypt(sent.phone_code_hash)
                async with self._db.async_session() as session:
                    current = await session.get(AdminTelegramSession, session_id)
                    current.auth_status = "awaiting_code"
                    current.auth_phone_code_hash_ciphertext = ciphertext
                    current.auth_phone_code_hash_nonce = nonce
                    current.auth_code_expires_at = datetime.now(UTC) + timedelta(minutes=10)
                    current.auth_retry_at = None
                    current.last_auth_error = None
                    await session.commit()
                self._write_auth_config(row, proxy_url)
        except FloodWaitError as error:
            await self._set_auth_error(session_id, "queued", "flood_wait", datetime.now(UTC) + timedelta(seconds=error.seconds))
        except RPCError as error:
            await self._set_auth_error(session_id, "error", type(error).__name__)
        except (ConnectionError, TimeoutError, OSError):
            await self._set_auth_error(session_id, "error", "connection_failed")
        finally:
            await client.disconnect()

    async def _set_auth_error(self, session_id: int, status: str, code: str | None, retry_at: datetime | None = None) -> None:
        async with self._db.async_session() as session:
            row = await session.get(AdminTelegramSession, session_id)
            if row is not None:
                row.auth_status = status
                row.last_auth_error = code[:100] if code else None
                row.auth_retry_at = retry_at
                await session.commit()

    async def _finalize(self, row: AdminTelegramSession, proxy_url: str) -> None:
        self._write_auth_config(row, proxy_url)
        async with self._db.async_session() as session:
            current = await session.get(AdminTelegramSession, row.id)
            current.auth_status = "ok"
            current.status = "assigned"
            current.enabled = True
            current.restart_required = True
            current.last_auth_error = None
            current.auth_phone_code_hash_ciphertext = None
            current.auth_phone_code_hash_nonce = None
            current.auth_code_expires_at = None
            current.auth_retry_at = None
            await session.commit()

    async def confirm(self, session_id: int, code: str | None, password: str | None) -> AdminSessionMutationResponse:
        async with self._db.async_session() as session:
            row = await session.get(AdminTelegramSession, session_id)
            if row is None:
                raise AdminSessionError(404, "session_not_found", "Сессия не найдена")
            if row.auth_status not in {"awaiting_code", "awaiting_password"}:
                raise AdminSessionError(409, "invalid_auth_state", "Сессия не ожидает подтверждения")
            if row.auth_code_expires_at is not None and row.auth_code_expires_at <= datetime.now(UTC):
                raise AdminSessionError(400, "expired_code", "Срок действия кода истёк")
            if row.auth_phone_code_hash_ciphertext is None or row.auth_phone_code_hash_nonce is None:
                raise AdminSessionError(409, "authorization_restart_required", "Данные входа устарели. Запросите новый код")
            proxy = await session.get(AdminTelegramProxy, row.telegram_proxy_id)
            if proxy is None:
                raise AdminSessionError(409, "proxy_unavailable", "Закреплённый прокси недоступен")
            proxy_url = self._proxy_url(row, proxy)
            phone = self._cipher().decrypt(row.phone_ciphertext, row.phone_nonce)
            phone_code_hash = self._cipher().decrypt(row.auth_phone_code_hash_ciphertext, row.auth_phone_code_hash_nonce)
        client = self._client(row, proxy_url)
        try:
            await client.connect()
            if row.auth_status == "awaiting_code":
                if not code:
                    raise AdminSessionError(400, "code_required", "Введите код из Telegram")
                try:
                    await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
                except SessionPasswordNeededError:
                    await self._set_auth_error(session_id, "awaiting_password", None)
                    return AdminSessionMutationResponse(session=session_response(row), duplicate=False)
            if not await client.is_user_authorized():
                if not password:
                    raise AdminSessionError(400, "password_required", "Введите облачный пароль Telegram")
                await client.sign_in(password=password)
            await self._finalize(row, proxy_url)
        except PhoneCodeInvalidError:
            raise AdminSessionError(400, "invalid_code", "Код неверен") from None
        except PhoneCodeExpiredError:
            raise AdminSessionError(400, "expired_code", "Срок действия кода истёк") from None
        except PasswordHashInvalidError:
            raise AdminSessionError(400, "invalid_password", "Неверный облачный пароль") from None
        except RPCError as error:
            raise AdminSessionError(502, "telegram_error", f"Telegram не смог подтвердить вход: {type(error).__name__}") from None
        except (ConnectionError, TimeoutError, OSError):
            raise AdminSessionError(502, "telegram_unavailable", "Не удалось подключиться к Telegram через прокси") from None
        finally:
            await client.disconnect()
        async with self._db.async_session() as session:
            current = await session.get(AdminTelegramSession, session_id)
            return AdminSessionMutationResponse(session=session_response(current), duplicate=False)
