from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import func, select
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

from src.api.services.communication_domain import handle_sender_unavailable, lock_user
from src.api.telegram_schemas import (
    TelegramAccountDeleteResponse,
    TelegramAccountResponse,
    normalize_phone,
)
from src.config.config import Settings
from src.db.database import Database
from src.db.models import Brand, SenderAccount

logger = logging.getLogger(__name__)

DEVICE_MODEL = "PC 64bit"
SYSTEM_VERSION = "Windows 10"
APP_VERSION = "4.16.8"
LANG_CODE = "en"
SYSTEM_LANG_CODE = "en-US"
_PENDING_STATUSES = {"awaiting_code", "awaiting_password"}
_ACTION_BY_STATUS = {"awaiting_code": "code", "awaiting_password": "password"}


class TelegramAccountServiceError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.field = field


@dataclass(frozen=True)
class PendingTelegramAuthorization:
    phone: str
    phone_code_hash: str
    api_id: int
    api_hash: str


class TelegramAccountService:
    def __init__(self, db: Database, settings: Settings) -> None:
        self._db = db
        self._settings = settings
        self._pending: dict[int, PendingTelegramAuthorization] = {}
        self._locks: dict[int, asyncio.Lock] = {}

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

    def _client(self, account_id: int, api_id: int, api_hash: str) -> TelegramClient:
        session_path, _ = self.session_paths(account_id)
        session_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(session_path.parent, 0o700)
        except OSError:
            pass
        return TelegramClient(
            str(session_path.with_suffix("")),
            api_id,
            api_hash,
            device_model=DEVICE_MODEL,
            system_version=SYSTEM_VERSION,
            app_version=APP_VERSION,
            lang_code=LANG_CODE,
            system_lang_code=SYSTEM_LANG_CODE,
            timeout=60,
            connection=ConnectionTcpIntermediate,
        )

    def _write_config(self, account_id: int, *, api_id: int, api_hash: str) -> None:
        _, json_path = self.session_paths(account_id)
        config = {
            "api_id": api_id,
            "api_hash": api_hash,
            "proxy_url": None,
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
            return TelegramAccountServiceError(
                503,
                "invalid_api_credentials",
                "Серверные API ID и API Hash отклонены Telegram. Обратитесь к администратору",
            )
        if isinstance(error, PhoneCodeInvalidError):
            return TelegramAccountServiceError(400, "invalid_code", "Код неверен. Проверьте его и повторите", "code")
        if isinstance(error, PhoneCodeExpiredError):
            return TelegramAccountServiceError(400, "expired_code", "Срок действия кода истёк. Запросите новый код", "code")
        if isinstance(error, PasswordHashInvalidError):
            return TelegramAccountServiceError(400, "invalid_password", "Неверный облачный пароль Telegram", "password")
        if isinstance(error, FloodWaitError):
            return TelegramAccountServiceError(
                429,
                "flood_wait",
                f"Telegram временно ограничил запросы. Повторите через {error.seconds} сек.",
            )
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
            return [self._response(account) for account in accounts]

    async def get_account(self, user_id: int, account_id: int) -> TelegramAccountResponse:
        async with self._db.async_session() as session:
            return self._response(await self._owned_account(session, user_id, account_id))

    async def add_account(
        self,
        user_id: int,
        phone: str,
        brand_id: int | None,
    ) -> TelegramAccountResponse:
        normalized_phone = normalize_phone(phone)
        # Read shared server credentials before creating a database record or session file.
        api_id, api_hash = self._load_api_credentials()
        try:
            async with self._db.async_session() as session:
                async with session.begin():
                    await lock_user(session, user_id)
                    await self._owned_brand(session, user_id, brand_id)
                    existing = await session.scalar(
                        select(SenderAccount).where(
                            SenderAccount.platform == "telegram",
                            SenderAccount.normalized_login == normalized_phone,
                        ).order_by(SenderAccount.deleted_at.is_(None).desc(), SenderAccount.id.desc()),
                    )
                    if existing is not None and existing.user_id != user_id:
                        if existing.deleted_at is None:
                            raise TelegramAccountServiceError(409, "already2", "Этот Telegram-аккаунт уже используется другим пользователем", "phone")
                        existing = None
                    if existing is not None and existing.deleted_at is None and existing.status not in {*_PENDING_STATUSES, "error"}:
                        raise TelegramAccountServiceError(409, "already1", "Этот Telegram-аккаунт уже добавлен", "phone")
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
                    account.login = normalized_phone
                    account.normalized_login = normalized_phone
                    account.country = None
                    account.password_ciphertext = None
                    account.password_nonce = None
                    account.status = "awaiting_code"
                    account.rotation_enabled = False
                    account.last_error_code = None
                    account.remote_status = None
                    account.deleted_at = None
                    account.next_poll_at = None
                    account.lease_owner = None
                    account.lease_expires_at = None
                    session.add(account)
                    await session.flush()
                    account_id = account.id
                    async with self._lock(account_id):
                        client = self._client(account_id, api_id, api_hash)
                        try:
                            await client.connect()
                            if await client.is_user_authorized():
                                me = await client.get_me()
                                username = getattr(me, "username", None)
                                account.login = f"@{username}" if username else normalized_phone
                                account.status = "ok"
                                account.rotation_enabled = True
                                account.remote_status = "authorized"
                                account.last_synced_at = datetime.now(timezone.utc)
                                self._pending.pop(account_id, None)
                            else:
                                sent_code = await client.send_code_request(normalized_phone)
                                self._pending[account_id] = PendingTelegramAuthorization(
                                    phone=normalized_phone,
                                    phone_code_hash=sent_code.phone_code_hash,
                                    api_id=api_id,
                                    api_hash=api_hash,
                                )
                            self._write_config(account_id, api_id=api_id, api_hash=api_hash)
                        finally:
                            await client.disconnect()
                    await session.flush()
                    await session.refresh(account)
                    response = self._response(account)
            logger.info("Telegram authorization started user_id=%s account_id=%s status=%s", user_id, response.id, response.status)
            return response
        except RPCError as error:
            raise self._translate_rpc_error(error) from None
        except (ConnectionError, TimeoutError, OSError):
            logger.exception("Telegram connection failed during authorization")
            raise TelegramAccountServiceError(502, "telegram_unavailable", "Не удалось подключиться к Telegram. Повторите попытку") from None

    async def confirm_account(
        self,
        user_id: int,
        account_id: int,
        code: str | None,
        password: str | None,
    ) -> TelegramAccountResponse:
        try:
            async with self._db.async_session() as session:
                async with session.begin():
                    account = await self._owned_account(session, user_id, account_id, for_update=True)
                    if account.status not in _PENDING_STATUSES:
                        raise TelegramAccountServiceError(409, "invalid_state", "Этот аккаунт не ожидает подтверждения")
                    pending = self._pending.get(account_id)
                    if pending is None:
                        raise TelegramAccountServiceError(
                            409,
                            "authorization_restart_required",
                            "Данные входа устарели. Нажмите «Добавить аккаунт» и повторите отправку кода",
                        )
                    async with self._lock(account_id):
                        client = self._client(account_id, pending.api_id, pending.api_hash)
                        try:
                            await client.connect()
                            if account.status == "awaiting_code":
                                if not code:
                                    raise TelegramAccountServiceError(400, "code_required", "Введите код из Telegram", "code")
                                try:
                                    await client.sign_in(
                                        phone=pending.phone,
                                        code=code,
                                        phone_code_hash=pending.phone_code_hash,
                                    )
                                except SessionPasswordNeededError:
                                    account.status = "awaiting_password"
                                    account.rotation_enabled = False
                                    await session.flush()
                                    await session.refresh(account)
                                    return self._response(account)
                            if not await client.is_user_authorized():
                                if not password:
                                    raise TelegramAccountServiceError(400, "password_required", "Введите облачный пароль Telegram", "password")
                                await client.sign_in(password=password)
                            me = await client.get_me()
                            username = getattr(me, "username", None)
                            account.login = f"@{username}" if username else pending.phone
                            account.status = "ok"
                            account.rotation_enabled = True
                            account.last_error_code = None
                            account.remote_status = "authorized"
                            account.last_synced_at = datetime.now(timezone.utc)
                            self._write_config(account_id, api_id=pending.api_id, api_hash=pending.api_hash)
                        finally:
                            await client.disconnect()
                    await session.flush()
                    await session.refresh(account)
                    response = self._response(account)
            self._pending.pop(account_id, None)
            logger.info("Telegram account authorized user_id=%s account_id=%s", user_id, account_id)
            return response
        except RPCError as error:
            raise self._translate_rpc_error(error) from None
        except (ConnectionError, TimeoutError, OSError):
            logger.exception("Telegram connection failed during confirmation")
            raise TelegramAccountServiceError(502, "telegram_unavailable", "Не удалось подключиться к Telegram. Повторите попытку") from None

    async def delete_account(self, user_id: int, account_id: int) -> TelegramAccountDeleteResponse:
        async with self._db.async_session() as session:
            async with session.begin():
                account = await self._owned_account(session, user_id, account_id, for_update=True)
                active_count = await session.scalar(
                    select(func.count(SenderAccount.id)).where(
                        SenderAccount.user_id == user_id,
                        SenderAccount.platform == "telegram",
                        SenderAccount.deleted_at.is_(None),
                    ),
                )
                account.status = "deleted"
                account.deleted_at = datetime.now(timezone.utc)
                account.rotation_enabled = False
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
        self._pending.pop(account_id, None)
        self._locks.pop(account_id, None)
        session_path, json_path = self.session_paths(account_id)
        self._remove_session_files(session_path, json_path)
        logger.info("Telegram account deleted user_id=%s account_id=%s", user_id, account_id)
        return response
