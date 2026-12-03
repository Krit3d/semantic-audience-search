from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon.errors import (
    ApiIdInvalidError,
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    RPCError,
    SessionPasswordNeededError,
)
from telethon.network.connection.tcpintermediate import ConnectionTcpIntermediate
from telethon.network.connection.tcpmtproxy import ConnectionTcpMTProxyRandomizedIntermediate

from src.api.services.communication_domain import handle_sender_unavailable, lock_user
from src.api.services.instagram_password_cipher import InstagramPasswordCipher
from src.api.telegram_schemas import (
    TelegramAccountBulkResponse,
    TelegramAccountDeleteResponse,
    TelegramAccountResponse,
    TelegramProxyImportResponse,
    TelegramProxyPoolResponse,
    TelegramRejectedPhone,
    normalize_phone_input,
)
from src.config.config import Settings
from src.db.database import Database
from src.db.models import Brand, SenderAccount, TelegramProxyEndpoint
from src.utils.proxy import build_telethon_proxy, normalize_proxy_url

logger = logging.getLogger(__name__)

DEVICE_MODEL = "PC 64bit"
SYSTEM_VERSION = "Windows 10"
APP_VERSION = "4.16.8"
LANG_CODE = "en"
SYSTEM_LANG_CODE = "en-US"
_PENDING_STATUSES = {"awaiting_code", "awaiting_password"}
_ACTION_BY_STATUS = {"awaiting_code": "code", "awaiting_password": "password"}
_CODE_TTL = timedelta(minutes=10)


class TelegramAccountServiceError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.field = field


class TelegramAccountService:
    def __init__(self, db: Database, settings: Settings) -> None:
        self._db = db
        self._settings = settings
        self._locks: dict[int, asyncio.Lock] = {}
        self._queue_users: set[int] = set()
        self._queue_tasks: set[asyncio.Task[Any]] = set()
        self._queue_timers: dict[int, asyncio.TimerHandle] = {}

    @property
    def session_dir(self) -> Path:
        configured = getattr(self._settings, "telegram_outreach_session_dir", None)
        return Path(configured) if configured is not None else self._settings.session_dir / "outreach"

    def session_paths(self, account_id: int) -> tuple[Path, Path]:
        if account_id <= 0:
            raise ValueError("account_id must be positive")
        stem = self.session_dir / f"telegram_{account_id}"
        return stem.with_suffix(".session"), stem.with_suffix(".json")

    def _lock(self, account_id: int) -> asyncio.Lock:
        return self._locks.setdefault(account_id, asyncio.Lock())

    def _cipher(self) -> InstagramPasswordCipher:
        key = (
            getattr(self._settings, "telegram_encryption_key", None)
            or getattr(self._settings, "bridgit_encryption_key", None)
        )
        if not key:
            raise TelegramAccountServiceError(503, "encryption_not_configured", "Шифрование Telegram не настроено на сервере")
        try:
            return InstagramPasswordCipher.from_base64(key)
        except ValueError:
            raise TelegramAccountServiceError(503, "encryption_not_configured", "Шифрование Telegram не настроено на сервере") from None

    @staticmethod
    def _response(account: SenderAccount) -> TelegramAccountResponse:
        username = account.login.lstrip("@") if account.login != account.normalized_login else None
        return TelegramAccountResponse(
            id=account.id,
            phone=account.normalized_login,
            login=account.login,
            username=username,
            brand_id=account.brand_id,
            status=account.status,
            action_required=_ACTION_BY_STATUS.get(account.status),
            platform=account.platform,
            provider=account.provider,
            rotation_enabled=account.rotation_enabled,
            created_at=account.created_at,
            updated_at=account.updated_at,
            proxy_assigned=getattr(account, "telegram_proxy_id", None) is not None,
            retry_at=getattr(account, "auth_retry_at", None),
        )

    @staticmethod
    async def _owned_brand(session: AsyncSession, user_id: int, brand_id: int | None) -> None:
        if brand_id is None:
            return
        brand = await session.get(Brand, brand_id)
        if brand is None or brand.user_id != user_id:
            raise TelegramAccountServiceError(404, "brand_not_found", "Бренд не найден", "brand_id")

    @staticmethod
    async def _owned_account(
        session: AsyncSession,
        user_id: int,
        account_id: int,
        *,
        for_update: bool = False,
        include_deleted: bool = False,
    ) -> SenderAccount:
        conditions = [
            SenderAccount.id == account_id,
            SenderAccount.user_id == user_id,
            SenderAccount.platform == "telegram",
            SenderAccount.provider == "telethon",
        ]
        if not include_deleted:
            conditions.append(SenderAccount.deleted_at.is_(None))
        stmt = select(SenderAccount).where(*conditions)
        if for_update:
            stmt = stmt.with_for_update()
        account = (await session.execute(stmt)).scalar_one_or_none()
        if account is None:
            raise TelegramAccountServiceError(404, "account_not_found", "Telegram-аккаунт не найден")
        return account

    def _load_api_credentials(self) -> tuple[int, str]:
        credentials_path = self.session_dir / "telegram_api_credentials.json"
        try:
            payload = json.loads(credentials_path.read_text(encoding="utf-8"))
            api_id = int(payload["api_id"])
            raw_api_hash = payload["api_hash"]
            if not isinstance(raw_api_hash, str):
                raise ValueError("Telegram api_hash must be a string")
            api_hash = raw_api_hash.strip()
            if api_id <= 0 or not api_hash:
                raise ValueError("empty Telegram API credentials")
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            logger.error("Telegram API credentials are not configured: %s", credentials_path.name)
            raise TelegramAccountServiceError(
                503,
                "telegram_api_not_configured",
                "Telegram API не настроен на сервере. Обратитесь к администратору",
            ) from None
        return api_id, api_hash

    def _client(self, account_id: int, api_id: int, api_hash: str, proxy_url: str) -> TelegramClient:
        session_path, _ = self.session_paths(account_id)
        session_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(session_path.parent, 0o700)
        except OSError:
            pass
        try:
            proxy = build_telethon_proxy(proxy_url)
        except ValueError:
            raise TelegramAccountServiceError(409, "invalid_proxy", "Закреплённый прокси имеет неверный формат") from None
        if proxy is None:
            raise TelegramAccountServiceError(409, "proxy_required", "Авторизация без закреплённого прокси запрещена")
        kwargs: dict[str, Any] = {
            "device_model": DEVICE_MODEL,
            "system_version": SYSTEM_VERSION,
            "app_version": APP_VERSION,
            "lang_code": LANG_CODE,
            "system_lang_code": SYSTEM_LANG_CODE,
            "timeout": 60,
            "connection": ConnectionTcpIntermediate,
        }
        if proxy.pop("is_mtproxy", False):
            kwargs["connection"] = ConnectionTcpMTProxyRandomizedIntermediate
            kwargs["proxy"] = (proxy["addr"], proxy["port"], proxy["secret"])
        else:
            kwargs["proxy"] = proxy
        return TelegramClient(str(session_path.with_suffix("")), api_id, api_hash, **kwargs)

    def _write_config(self, account_id: int, *, api_id: int, api_hash: str, proxy_url: str) -> None:
        if not proxy_url.strip():
            raise TelegramAccountServiceError(409, "proxy_required", "Сохранение сессии без прокси запрещено")
        _, json_path = self.session_paths(account_id)
        config = {
            "api_id": api_id,
            "api_hash": api_hash,
            "proxy_url": proxy_url,
            "device_model": DEVICE_MODEL,
            "system_version": SYSTEM_VERSION,
            "app_version": APP_VERSION,
            "lang_code": LANG_CODE,
            "system_lang_code": SYSTEM_LANG_CODE,
        }
        temporary = json_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        temporary.replace(json_path)
        session_path, _ = self.session_paths(account_id)
        try:
            os.chmod(session_path, 0o600)
        except OSError:
            pass

    @staticmethod
    def _remove_session_files(session_path: Path, json_path: Path) -> None:
        for path in (
            session_path,
            Path(f"{session_path}-journal"),
            Path(f"{session_path}-wal"),
            Path(f"{session_path}-shm"),
            json_path,
            session_path.with_suffix(".safety.json"),
            session_path.with_suffix(".safety.lock"),
        ):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove Telegram session artifact: %s", path.name)

    @staticmethod
    def _translate_rpc_error(error: RPCError) -> TelegramAccountServiceError:
        if isinstance(error, PhoneNumberInvalidError):
            return TelegramAccountServiceError(400, "invalid_phone", "Telegram не распознал номер телефона", "phone")
        if isinstance(error, ApiIdInvalidError):
            return TelegramAccountServiceError(503, "invalid_api_credentials", "Серверные API ID и API Hash отклонены Telegram. Обратитесь к администратору")
        if isinstance(error, PhoneCodeInvalidError):
            return TelegramAccountServiceError(400, "invalid_code", "Код неверен. Проверьте его и повторите", "code")
        if isinstance(error, PhoneCodeExpiredError):
            return TelegramAccountServiceError(400, "expired_code", "Срок действия кода истёк. Запросите новый код", "code")
        if isinstance(error, PasswordHashInvalidError):
            return TelegramAccountServiceError(400, "invalid_password", "Неверный облачный пароль Telegram", "password")
        if isinstance(error, FloodWaitError):
            return TelegramAccountServiceError(429, "flood_wait", f"Telegram временно ограничил запросы. Повторите через {error.seconds} сек.")
        logger.warning("Telegram authorization RPC failed: %s", type(error).__name__)
        return TelegramAccountServiceError(502, "telegram_error", "Telegram не смог выполнить авторизацию. Попробуйте позже")

    async def list_accounts(self, user_id: int) -> list[TelegramAccountResponse]:
        async with self._db.async_session() as session:
            accounts = list((await session.execute(
                select(SenderAccount)
                .where(
                    SenderAccount.user_id == user_id,
                    SenderAccount.platform == "telegram",
                    SenderAccount.provider == "telethon",
                    SenderAccount.deleted_at.is_(None),
                )
                .order_by(SenderAccount.created_at.asc(), SenderAccount.id.asc()),
            )).scalars().all())
            response = [self._response(account) for account in accounts]
        if any(item.status == "code_request_queued" for item in response):
            self._schedule_code_queue(user_id)
        return response

    async def get_account(self, user_id: int, account_id: int) -> TelegramAccountResponse:
        async with self._db.async_session() as session:
            return self._response(await self._owned_account(session, user_id, account_id))

    async def proxy_pool(self) -> TelegramProxyPoolResponse:
        async with self._db.async_session() as session:
            total = await session.scalar(select(func.count(TelegramProxyEndpoint.id))) or 0
            disabled = await session.scalar(
                select(func.count(TelegramProxyEndpoint.id)).where(TelegramProxyEndpoint.enabled.is_(False))
            ) or 0
            assigned = await session.scalar(
                select(func.count(SenderAccount.id)).where(SenderAccount.telegram_proxy_id.is_not(None))
            ) or 0
            available = await session.scalar(
                select(func.count(TelegramProxyEndpoint.id)).where(
                    TelegramProxyEndpoint.enabled.is_(True),
                    ~select(SenderAccount.id).where(
                        SenderAccount.telegram_proxy_id == TelegramProxyEndpoint.id
                    ).exists(),
                )
            ) or 0
        return TelegramProxyPoolResponse(
            total=int(total), available=int(available), assigned=int(assigned), disabled=int(disabled),
        )

    async def import_proxies(self, content: str) -> TelegramProxyImportResponse:
        cipher = self._cipher()
        imported = 0
        duplicates = 0
        rejected = 0
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in content.splitlines():
            proxy_url = normalize_proxy_url(raw)
            if not proxy_url:
                continue
            try:
                if build_telethon_proxy(proxy_url) is None:
                    raise ValueError("empty proxy")
            except ValueError:
                rejected += 1
                continue
            fingerprint = hashlib.sha256(proxy_url.encode("utf-8")).hexdigest()
            if fingerprint in seen:
                duplicates += 1
                continue
            seen.add(fingerprint)
            ciphertext, nonce = cipher.encrypt(proxy_url)
            rows.append({
                "url_ciphertext": ciphertext,
                "url_nonce": nonce,
                "fingerprint": fingerprint,
                "enabled": True,
            })
        if rows:
            async with self._db.async_session() as session:
                result = await session.execute(
                    pg_insert(TelegramProxyEndpoint).values(rows).on_conflict_do_nothing(
                        index_elements=["fingerprint"]
                    )
                )
                imported = max(0, int(result.rowcount or 0))
                duplicates += len(rows) - imported
                await session.commit()
        available = (await self.proxy_pool()).available
        logger.info("Telegram proxies imported count=%s duplicates=%s rejected=%s", imported, duplicates, rejected)
        return TelegramProxyImportResponse(
            imported=imported, duplicates=duplicates, rejected=rejected, available=available,
        )

    @staticmethod
    def _parse_phone_content(content: str) -> list[str]:
        rows = list(csv.reader(io.StringIO(content), delimiter="\t"))
        values: list[str] = []
        for row in rows:
            if not row:
                continue
            line = row[0]
            try:
                dialect = csv.Sniffer().sniff(line, delimiters=",;\t")
                cells = next(csv.reader([line], dialect=dialect))
            except csv.Error:
                cells = [line]
            if cells:
                values.append(cells[0].strip())
        if values and values[0].casefold() in {"phone", "телефон", "phone_number", "номер"}:
            values = values[1:]
        return [value for value in values if value]

    async def _allocate_proxy(self, session: AsyncSession) -> TelegramProxyEndpoint:
        proxy = (await session.execute(
            select(TelegramProxyEndpoint)
            .where(
                TelegramProxyEndpoint.enabled.is_(True),
                ~select(SenderAccount.id).where(
                    SenderAccount.telegram_proxy_id == TelegramProxyEndpoint.id
                ).exists(),
            )
            .order_by(TelegramProxyEndpoint.id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )).scalar_one_or_none()
        if proxy is None:
            raise TelegramAccountServiceError(409, "no_free_proxy", "Нет свободного прокси. Аккаунт не был отправлен на авторизацию")
        return proxy

    def _decrypt_proxy(self, proxy: TelegramProxyEndpoint) -> str:
        try:
            return self._cipher().decrypt(proxy.url_ciphertext, proxy.url_nonce)
        except ValueError:
            raise TelegramAccountServiceError(503, "proxy_config_invalid", "Не удалось расшифровать настройки прокси") from None

    async def _prepare_account(self, user_id: int, phone: str, brand_id: int | None) -> TelegramAccountResponse:
        normalized_phone = normalize_phone_input(phone)
        api_id, api_hash = self._load_api_credentials()
        async with self._db.async_session() as session:
            async with session.begin():
                await lock_user(session, user_id)
                await self._owned_brand(session, user_id, brand_id)
                existing = await session.scalar(
                    select(SenderAccount).where(
                        SenderAccount.platform == "telegram",
                        SenderAccount.normalized_login == normalized_phone,
                    ).order_by(SenderAccount.deleted_at.is_(None).desc(), SenderAccount.id.desc())
                )
                if existing is not None and existing.user_id != user_id and existing.deleted_at is None:
                    raise TelegramAccountServiceError(409, "already2", "Этот Telegram-аккаунт уже используется другим пользователем", "phone")
                if existing is not None and existing.user_id != user_id:
                    existing = None
                account = existing or SenderAccount(
                    user_id=user_id,
                    platform="telegram",
                    provider="telethon",
                    normalized_login=normalized_phone,
                )
                account.user_id = user_id
                account.platform = "telegram"
                account.provider = "telethon"
                account.brand_id = brand_id
                if account.status != "ok":
                    account.login = normalized_phone
                account.normalized_login = normalized_phone
                account.country = None
                account.password_ciphertext = None
                account.password_nonce = None
                account.deleted_at = None
                account.next_poll_at = None
                account.lease_owner = None
                account.lease_expires_at = None

                if account.telegram_proxy_id is None:
                    proxy = await self._allocate_proxy(session)
                    account.telegram_proxy_id = proxy.id
                else:
                    proxy = await session.get(TelegramProxyEndpoint, account.telegram_proxy_id)
                    if proxy is None or not proxy.enabled:
                        raise TelegramAccountServiceError(409, "proxy_unavailable", "Закреплённый прокси недоступен. Автоматическая замена запрещена")
                proxy_url = self._decrypt_proxy(proxy)
                session.add(account)
                await session.flush()

                already_ready = account.status == "ok"
                already_pending = (
                    account.status in {*_PENDING_STATUSES, "code_request_queued", "code_request_in_progress"}
                    and (
                        account.status not in _PENDING_STATUSES
                        or account.auth_phone_code_hash_ciphertext is not None
                    )
                )
                if not already_ready and not already_pending:
                    account.status = "code_request_queued"
                    account.rotation_enabled = False
                    account.last_error_code = None
                    account.remote_status = None
                    account.auth_retry_at = None
                    account.auth_phone_code_hash_ciphertext = None
                    account.auth_phone_code_hash_nonce = None
                    account.auth_code_expires_at = None
                elif already_ready:
                    account.rotation_enabled = True
                self._write_config(account.id, api_id=api_id, api_hash=api_hash, proxy_url=proxy_url)
                await session.flush()
                await session.refresh(account)
                return self._response(account)

    async def add_account(self, user_id: int, phone: str, brand_id: int | None) -> TelegramAccountResponse:
        prepared = await self._prepare_account(user_id, phone, brand_id)
        if prepared.status == "code_request_queued":
            await self._request_code(prepared.id)
            return await self.get_account(user_id, prepared.id)
        return prepared

    async def add_accounts(self, user_id: int, content: str, brand_id: int | None) -> TelegramAccountBulkResponse:
        values = self._parse_phone_content(content)
        if not values:
            raise TelegramAccountServiceError(400, "empty_bulk", "Добавьте хотя бы один номер телефона", "content")
        accounts: list[TelegramAccountResponse] = []
        rejected: list[TelegramRejectedPhone] = []
        seen: set[str] = set()
        for raw in values:
            try:
                normalized = normalize_phone_input(raw)
                if normalized in seen:
                    continue
                seen.add(normalized)
                accounts.append(await self._prepare_account(user_id, normalized, brand_id))
            except TelegramAccountServiceError as error:
                rejected.append(TelegramRejectedPhone(value=raw, reason=error.message))
            except ValueError:
                rejected.append(TelegramRejectedPhone(value=raw, reason="Некорректный номер телефона"))
        self._schedule_code_queue(user_id)
        return TelegramAccountBulkResponse(
            accounts=accounts,
            rejected=rejected,
            available_proxies=(await self.proxy_pool()).available,
        )

    def _schedule_code_queue(self, user_id: int) -> None:
        timer = self._queue_timers.pop(user_id, None)
        if timer is not None:
            timer.cancel()
        if user_id in self._queue_users:
            return
        self._queue_users.add(user_id)
        task = asyncio.create_task(self._process_code_queue(user_id))
        self._queue_tasks.add(task)

        def finished(completed: asyncio.Task[Any]) -> None:
            self._queue_users.discard(user_id)
            self._queue_tasks.discard(completed)
            try:
                completed.result()
            except Exception:
                logger.exception("Telegram code queue failed user_id=%s", user_id)

        task.add_done_callback(finished)

    async def _pause_code_queue(self, user_id: int) -> None:
        async with self._db.async_session() as session:
            retry_at = await session.scalar(
                select(func.min(SenderAccount.auth_retry_at)).where(
                    SenderAccount.user_id == user_id,
                    SenderAccount.status == "code_request_queued",
                    SenderAccount.auth_retry_at.is_not(None),
                )
            )
        if retry_at is None or user_id in self._queue_timers:
            return
        delay = max(1.0, (retry_at - datetime.now(timezone.utc)).total_seconds())

        def restart() -> None:
            self._queue_timers.pop(user_id, None)
            self._schedule_code_queue(user_id)

        self._queue_timers[user_id] = asyncio.get_running_loop().call_later(delay, restart)

    async def _process_code_queue(self, user_id: int) -> None:
        concurrency = int(getattr(self._settings, "telegram_code_concurrency", 2))
        while True:
            async with self._db.async_session() as session:
                async with session.begin():
                    now = datetime.now(timezone.utc)
                    active = await session.scalar(
                        select(func.count(SenderAccount.id)).where(
                            SenderAccount.user_id == user_id,
                            SenderAccount.status.in_(_PENDING_STATUSES),
                            SenderAccount.deleted_at.is_(None),
                            (
                                SenderAccount.auth_code_expires_at.is_(None)
                                | (SenderAccount.auth_code_expires_at > now)
                            ),
                        )
                    ) or 0
                    if int(active) >= concurrency:
                        return
                    account = (await session.execute(
                        select(SenderAccount)
                        .where(
                            SenderAccount.user_id == user_id,
                            SenderAccount.platform == "telegram",
                            SenderAccount.status == "code_request_queued",
                            SenderAccount.deleted_at.is_(None),
                            (SenderAccount.auth_retry_at.is_(None) | (SenderAccount.auth_retry_at <= now)),
                        )
                        .order_by(SenderAccount.id.asc())
                        .limit(1)
                        .with_for_update(skip_locked=True)
                    )).scalar_one_or_none()
                    if account is None:
                        return
                    account.status = "code_request_in_progress"
                    account_id = account.id
            if not await self._request_code(account_id):
                await self._pause_code_queue(user_id)
                return

    async def _set_auth_state(self, account_id: int, **values: Any) -> None:
        async with self._db.async_session() as session:
            await session.execute(
                update(SenderAccount).where(SenderAccount.id == account_id).values(**values)
            )
            await session.commit()

    async def _request_code(self, account_id: int) -> bool:
        """Return False when the whole batch must pause for Telegram."""
        async with self._lock(account_id):
            async with self._db.async_session() as session:
                account = await session.get(SenderAccount, account_id)
                if account is None or account.deleted_at is not None:
                    return True
                if account.status not in {"code_request_queued", "code_request_in_progress"}:
                    return True
                proxy = await session.get(TelegramProxyEndpoint, account.telegram_proxy_id)
                if proxy is None or not proxy.enabled:
                    account.status = "proxy_error"
                    account.last_error_code = "proxy_unavailable"
                    await session.commit()
                    return True
                proxy_url = self._decrypt_proxy(proxy)
                phone = account.normalized_login
            api_id, api_hash = self._load_api_credentials()
            client = self._client(account_id, api_id, api_hash, proxy_url)
            try:
                await client.connect()
                if await client.is_user_authorized():
                    me = await client.get_me()
                    username = getattr(me, "username", None)
                    self._write_config(account_id, api_id=api_id, api_hash=api_hash, proxy_url=proxy_url)
                    await self._set_auth_state(
                        account_id,
                        login=f"@{username}" if username else phone,
                        status="ok",
                        rotation_enabled=True,
                        remote_status="authorized",
                        last_error_code=None,
                        last_synced_at=datetime.now(timezone.utc),
                        auth_phone_code_hash_ciphertext=None,
                        auth_phone_code_hash_nonce=None,
                        auth_code_expires_at=None,
                        auth_retry_at=None,
                    )
                else:
                    sent_code = await client.send_code_request(phone)
                    ciphertext, nonce = self._cipher().encrypt(sent_code.phone_code_hash)
                    self._write_config(account_id, api_id=api_id, api_hash=api_hash, proxy_url=proxy_url)
                    await self._set_auth_state(
                        account_id,
                        status="awaiting_code",
                        rotation_enabled=False,
                        remote_status=None,
                        last_error_code=None,
                        auth_phone_code_hash_ciphertext=ciphertext,
                        auth_phone_code_hash_nonce=nonce,
                        auth_code_expires_at=datetime.now(timezone.utc) + _CODE_TTL,
                        auth_retry_at=None,
                    )
                return True
            except FloodWaitError as error:
                await self._set_auth_state(
                    account_id,
                    status="code_request_queued",
                    last_error_code="flood_wait",
                    auth_retry_at=datetime.now(timezone.utc) + timedelta(seconds=error.seconds),
                )
                logger.warning("Telegram code queue paused account_id=%s seconds=%s", account_id, error.seconds)
                return False
            except RPCError as error:
                translated = self._translate_rpc_error(error)
                await self._set_auth_state(account_id, status="auth_error", last_error_code=translated.code)
                return True
            except (ConnectionError, TimeoutError, OSError):
                logger.warning("Telegram proxy connection failed account_id=%s", account_id)
                await self._set_auth_state(account_id, status="proxy_error", last_error_code="connection_failed")
                return True
            finally:
                await client.disconnect()

    async def confirm_account(
        self,
        user_id: int,
        account_id: int,
        code: str | None,
        password: str | None,
    ) -> TelegramAccountResponse:
        async with self._lock(account_id):
            try:
                async with self._db.async_session() as session:
                    account = await self._owned_account(session, user_id, account_id)
                    if account.status not in _PENDING_STATUSES:
                        raise TelegramAccountServiceError(409, "invalid_state", "Этот аккаунт не ожидает подтверждения")
                    if (
                        account.auth_phone_code_hash_ciphertext is None
                        or account.auth_phone_code_hash_nonce is None
                    ):
                        raise TelegramAccountServiceError(409, "authorization_restart_required", "Данные входа устарели. Запросите новый код")
                    if account.auth_code_expires_at is not None and account.auth_code_expires_at <= datetime.now(timezone.utc):
                        raise TelegramAccountServiceError(400, "expired_code", "Срок действия кода истёк. Запросите новый код", "code")
                    try:
                        phone_code_hash = self._cipher().decrypt(
                            account.auth_phone_code_hash_ciphertext,
                            account.auth_phone_code_hash_nonce,
                        )
                    except ValueError:
                        raise TelegramAccountServiceError(409, "authorization_restart_required", "Данные входа устарели. Запросите новый код") from None
                    proxy = await session.get(TelegramProxyEndpoint, account.telegram_proxy_id)
                    if proxy is None or not proxy.enabled:
                        raise TelegramAccountServiceError(409, "proxy_unavailable", "Закреплённый прокси недоступен. Автоматическая замена запрещена")
                    proxy_url = self._decrypt_proxy(proxy)
                    phone = account.normalized_login
                    needs_code = account.status == "awaiting_code"
                api_id, api_hash = self._load_api_credentials()
                client = self._client(account_id, api_id, api_hash, proxy_url)
                try:
                    await client.connect()
                    if needs_code:
                        if not code:
                            raise TelegramAccountServiceError(400, "code_required", "Введите код из Telegram", "code")
                        try:
                            await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
                        except SessionPasswordNeededError:
                            await self._set_auth_state(account_id, status="awaiting_password", rotation_enabled=False)
                            return await self.get_account(user_id, account_id)
                    if not await client.is_user_authorized():
                        if not password:
                            raise TelegramAccountServiceError(400, "password_required", "Введите облачный пароль Telegram", "password")
                        await client.sign_in(password=password)
                    me = await client.get_me()
                    username = getattr(me, "username", None)
                    self._write_config(account_id, api_id=api_id, api_hash=api_hash, proxy_url=proxy_url)
                finally:
                    await client.disconnect()
                await self._set_auth_state(
                    account_id,
                    login=f"@{username}" if username else phone,
                    status="ok",
                    rotation_enabled=True,
                    last_error_code=None,
                    remote_status="authorized",
                    last_synced_at=datetime.now(timezone.utc),
                    auth_phone_code_hash_ciphertext=None,
                    auth_phone_code_hash_nonce=None,
                    auth_code_expires_at=None,
                    auth_retry_at=None,
                )
            except RPCError as error:
                raise self._translate_rpc_error(error) from None
            except (ConnectionError, TimeoutError, OSError):
                logger.warning("Telegram confirmation connection failed account_id=%s", account_id)
                raise TelegramAccountServiceError(502, "telegram_unavailable", "Не удалось подключиться к Telegram через закреплённый прокси") from None
        logger.info("Telegram account authorized account_id=%s", account_id)
        self._schedule_code_queue(user_id)
        return await self.get_account(user_id, account_id)

    async def delete_account(self, user_id: int, account_id: int) -> TelegramAccountDeleteResponse:
        async with self._lock(account_id):
            async with self._db.async_session() as session:
                async with session.begin():
                    account = await self._owned_account(session, user_id, account_id, for_update=True)
                    active_count = await session.scalar(
                        select(func.count(SenderAccount.id)).where(
                            SenderAccount.user_id == user_id,
                            SenderAccount.platform == "telegram",
                            SenderAccount.deleted_at.is_(None),
                        )
                    )
                    account.status = "deleted"
                    account.deleted_at = datetime.now(timezone.utc)
                    account.rotation_enabled = False
                    account.telegram_proxy_id = None
                    account.auth_phone_code_hash_ciphertext = None
                    account.auth_phone_code_hash_nonce = None
                    account.auth_code_expires_at = None
                    account.auth_retry_at = None
                    account.next_poll_at = None
                    account.lease_owner = None
                    account.lease_expires_at = None
                    await handle_sender_unavailable(session, account, "deleted")
                    response = TelegramAccountDeleteResponse(
                        status="deleted",
                        id=account.id,
                        login=account.login,
                        was_last_account=active_count == 1,
                    )
            self._locks.pop(account_id, None)
            session_path, json_path = self.session_paths(account_id)
            self._remove_session_files(session_path, json_path)
            logger.info("Telegram account deleted account_id=%s", account_id)
            self._schedule_code_queue(user_id)
            return response
