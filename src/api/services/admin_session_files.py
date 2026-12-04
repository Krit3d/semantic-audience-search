from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import func, select

from src.api.admin_session_schemas import (
    AdminSessionImportResponse,
    AdminSessionMutationResponse,
    AdminSessionResponse,
)
from src.api.services.admin_session_pool import AdminSessionError, session_response
from src.api.services.instagram_password_cipher import InstagramPasswordCipher
from src.api.telegram_schemas import normalize_phone_input
from src.db.database import Database
from src.db.models import AdminTelegramProxy, AdminTelegramSession, AdminTelegramSessionOperation
from src.utils.proxy import build_telethon_proxy, normalize_proxy_url

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SESSION_ROOT = PROJECT_ROOT / "sessions"
LOCATIONS = {
    "pool": SESSION_ROOT / "session_pool",
    "contact": SESSION_ROOT / "telegram_outreach_pool",
    "crawler": SESSION_ROOT / "crawler",
    "parser": SESSION_ROOT / "parser",
}
MAX_SESSION_BYTES = 10 * 1024 * 1024
MAX_CONFIG_BYTES = 1024 * 1024
PHONE_FILE_RE = re.compile(r"^(\+\d{7,15})\.session$")
logger = logging.getLogger(__name__)


class AdminSessionFileService:
    def __init__(self, db: Database, settings: Any) -> None:
        self._db = db
        self._settings = settings

    def _cipher(self) -> InstagramPasswordCipher:
        key = (
            getattr(self._settings, "telegram_encryption_key", None)
            or getattr(self._settings, "bridgit_encryption_key", None)
        )
        if not key:
            raise AdminSessionError(503, "encryption_not_configured", "Шифрование пула сессий не настроено")
        try:
            return InstagramPasswordCipher.from_base64(key)
        except ValueError:
            raise AdminSessionError(503, "encryption_not_configured", "Шифрование пула сессий не настроено") from None

    def _phone_fingerprint(self, phone: str) -> str:
        key = (
            getattr(self._settings, "telegram_encryption_key", None)
            or getattr(self._settings, "bridgit_encryption_key", None)
        )
        if not key:
            raise AdminSessionError(503, "encryption_not_configured", "Шифрование пула сессий не настроено")
        return hmac.new(str(key).encode("utf-8"), phone.encode("utf-8"), hashlib.sha256).hexdigest()

    @staticmethod
    def _session_fingerprint(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()

    @staticmethod
    async def _lock_keys(session: Any, keys: list[str]) -> None:
        for key in sorted(set(keys)):
            await session.execute(select(func.pg_advisory_xact_lock(func.hashtext(key))))

    def _phone_fields(self, phone: str | None) -> dict[str, Any]:
        if not phone:
            return {
                "phone_ciphertext": None,
                "phone_nonce": None,
                "phone_prefix": None,
                "phone_last4": None,
            }
        normalized = normalize_phone_input(phone)
        ciphertext, nonce = self._cipher().encrypt(normalized)
        return {
            "phone_ciphertext": ciphertext,
            "phone_nonce": nonce,
            "phone_prefix": normalized[:2],
            "phone_last4": normalized[-4:],
            "phone_fingerprint": self._phone_fingerprint(normalized),
        }

    def _proxy_fields(self, proxy_url: str | None) -> dict[str, Any]:
        if not proxy_url or not proxy_url.strip():
            return {"proxy_ciphertext": None, "proxy_nonce": None, "proxy_display": None}
        normalized = normalize_proxy_url(proxy_url)
        try:
            if build_telethon_proxy(normalized) is None:
                raise ValueError("empty proxy")
        except ValueError:
            raise AdminSessionError(400, "invalid_proxy", "Некорректный прокси") from None
        parsed = urlparse(normalized)
        ciphertext, nonce = self._cipher().encrypt(normalized)
        return {
            "proxy_ciphertext": ciphertext,
            "proxy_nonce": nonce,
            "proxy_display": f"{parsed.hostname}:{parsed.port}",
        }

    @staticmethod
    def _safe_path(location: str, storage_name: str, suffix: str = "") -> Path:
        root = LOCATIONS.get(location)
        if root is None:
            raise AdminSessionError(400, "invalid_location", "Неизвестное назначение сессии")
        if Path(storage_name).name != storage_name or not storage_name.endswith(".session"):
            raise AdminSessionError(400, "invalid_storage_name", "Некорректное имя файла сессии")
        base = storage_name[:-len(".session")]
        path = root / storage_name if not suffix else root / f"{base}{suffix}"
        if path.parent != root or path.is_symlink():
            raise AdminSessionError(400, "unsafe_path", "Небезопасный путь к файлу сессии")
        return path

    def _paths(self, location: str, storage_name: str) -> list[tuple[Path, bool]]:
        return [
            (self._safe_path(location, storage_name), True),
            (self._safe_path(location, storage_name, ".json"), True),
            (self._safe_path(location, storage_name, ".safety.json"), False),
            (self._safe_path(location, storage_name, ".safety.lock"), False),
            (self._safe_path(location, storage_name, ".session-journal"), False),
            (self._safe_path(location, storage_name, ".session-wal"), False),
            (self._safe_path(location, storage_name, ".session-shm"), False),
        ]

    @staticmethod
    def _validate_session_content(content: bytes) -> None:
        if len(content) < 16 or len(content) > MAX_SESSION_BYTES:
            raise AdminSessionError(400, "invalid_session_file", "Размер .session должен быть от 16 байт до 10 МБ")
        if not content.startswith(b"SQLite format 3\x00"):
            raise AdminSessionError(400, "invalid_session_file", "Файл не является SQLite-сессией Telethon")

    @staticmethod
    def _validate_config(content: bytes) -> dict[str, Any]:
        if not content or len(content) > MAX_CONFIG_BYTES:
            raise AdminSessionError(400, "invalid_config_file", "Размер JSON-конфига не должен превышать 1 МБ")
        try:
            config = json.loads(content.decode("utf-8"))
            if not isinstance(config, dict):
                raise ValueError
            api_id = int(config.get("api_id") or config.get("app_id"))
            api_hash = config.get("api_hash") or config.get("app_hash")
            if api_id <= 0 or not isinstance(api_hash, str) or not api_hash.strip():
                raise ValueError
        except (ValueError, TypeError, KeyError, AttributeError, UnicodeDecodeError, json.JSONDecodeError):
            raise AdminSessionError(400, "invalid_config_file", "JSON должен содержать корректные api_id и api_hash") from None
        return config

    @staticmethod
    def _phone_from_storage(storage_name: str) -> str | None:
        match = PHONE_FILE_RE.fullmatch(storage_name)
        return match.group(1) if match else None

    @staticmethod
    def _config_public(config: dict[str, Any], proxy_url: str | None, phone: str | None) -> dict[str, Any]:
        return {
            "api_id": int(config.get("api_id") or config.get("app_id")),
            "api_hash": str(config.get("api_hash") or config.get("app_hash")),
            "proxy_url": normalize_proxy_url(proxy_url) if proxy_url else None,
            "phone": phone,
            "device_model": str(config.get("device_model") or "PC 64bit"),
            "system_version": str(config.get("system_version") or "Windows 10"),
            "app_version": str(config.get("app_version") or "4.16.8"),
            "lang_code": str(config.get("lang_code") or "en"),
            "system_lang_code": str(config.get("system_lang_code") or "en-US"),
        }

    async def register_existing(self, admin_id: int) -> AdminSessionImportResponse:
        imported = 0
        duplicates = 0
        rejected = 0
        responses: list[AdminSessionResponse] = []
        for location in LOCATIONS:
            root = LOCATIONS[location]
            if not root.is_dir():
                continue
            for session_path in sorted(root.glob("*.session")):
                try:
                    response, duplicate = await self._register_file(session_path, location, admin_id)
                    responses.append(response)
                    if duplicate:
                        duplicates += 1
                    else:
                        imported += 1
                except AdminSessionError as error:
                    rejected += 1
                    logger.warning("Session registration rejected location=%s code=%s", location, error.code)
                except (OSError, ValueError) as error:
                    rejected += 1
                    logger.warning("Session registration rejected location=%s error=%s", location, type(error).__name__)
        return AdminSessionImportResponse(
            imported=imported,
            duplicates=duplicates,
            rejected=rejected,
            sessions=responses,
        )

    async def _register_file(self, session_path: Path, location: str, admin_id: int) -> tuple[AdminSessionResponse, bool]:
        storage_name = session_path.name
        content = session_path.read_bytes()
        self._validate_session_content(content)
        config_path = session_path.with_suffix(".json")
        config = self._validate_config(config_path.read_bytes()) if config_path.is_file() else {}
        phone = config.get("phone") or config.get("phone_number") or self._phone_from_storage(storage_name)
        phone = normalize_phone_input(phone) if isinstance(phone, str) and phone.strip() else None
        proxy_url = config.get("proxy_url") if isinstance(config.get("proxy_url"), str) else None
        session_fingerprint = self._session_fingerprint(content)
        phone_fingerprint = self._phone_fingerprint(phone) if phone else f"session:{session_fingerprint}"[:64]
        async with self._db.async_session() as session:
            async with session.begin():
                await self._lock_keys(session, [session_fingerprint, phone_fingerprint])
                existing = await session.scalar(
                    select(AdminTelegramSession).where(
                        (AdminTelegramSession.location == location)
                        & (AdminTelegramSession.storage_name == storage_name)
                        | (AdminTelegramSession.session_fingerprint == session_fingerprint)
                        | (AdminTelegramSession.phone_fingerprint == phone_fingerprint),
                    ),
                )
                if existing is not None:
                    return session_response(existing), True
                phone_fields = self._phone_fields(phone) if phone else self._phone_fields(None)
                phone_fields["phone_fingerprint"] = phone_fingerprint
                proxy_fields = self._proxy_fields(proxy_url)
                row = AdminTelegramSession(
                    alias=str(config.get("alias") or session_path.stem)[:100],
                    storage_name=storage_name,
                    **phone_fields,
                    session_fingerprint=session_fingerprint,
                    **proxy_fields,
                    location=location,
                    status="available" if location == "pool" else "assigned",
                    enabled=location != "pool",
                    restart_required=False,
                    updated_by=admin_id,
                )
                session.add(row)
                await session.flush()
                return session_response(row), False

    async def upload(
        self,
        *,
        metadata: dict[str, Any],
        session_content: bytes,
        config_content: bytes,
        admin_id: int,
        key: str,
    ) -> AdminSessionMutationResponse:
        self._validate_session_content(session_content)
        config = self._validate_config(config_content)
        try:
            phone = normalize_phone_input(str(metadata["phone"]))
        except ValueError:
            raise AdminSessionError(400, "invalid_phone", "Некорректный номер телефона") from None
        alias = str(metadata["alias"]).strip()
        if not alias:
            raise AdminSessionError(400, "invalid_alias", "Укажите понятное имя сессии")
        location = str(metadata.get("location") or "pool")
        if location not in LOCATIONS:
            raise AdminSessionError(400, "invalid_location", "Неизвестное назначение сессии")
        proxy_url = metadata.get("proxy_url") or config.get("proxy_url")
        if not isinstance(proxy_url, str) or not proxy_url.strip():
            raise AdminSessionError(400, "proxy_required", "Для сессии требуется прокси")
        session_fingerprint = self._session_fingerprint(session_content)
        phone_fingerprint = self._phone_fingerprint(phone)
        operation, row, duplicate = await self._begin_upload(
            key=key,
            admin_id=admin_id,
            alias=alias,
            phone=phone,
            phone_fingerprint=phone_fingerprint,
            session_fingerprint=session_fingerprint,
            proxy_url=proxy_url,
            location=location,
        )
        if duplicate:
            return AdminSessionMutationResponse(session=session_response(row), duplicate=True)
        try:
            public_config = self._config_public(config, proxy_url, phone)
            self._write_new_files(
                location,
                row.storage_name,
                session_content,
                json.dumps(public_config, ensure_ascii=False, indent=2).encode("utf-8"),
            )
        except AdminSessionError as error:
            await self._fail(operation, error)
            raise
        return await self._complete(operation, row)

    async def _begin_upload(self, **values: Any) -> tuple[AdminTelegramSessionOperation, AdminTelegramSession, bool]:
        key = values["key"]
        async with self._db.async_session() as session:
            async with session.begin():
                await self._lock_keys(session, [key, values["phone_fingerprint"], values["session_fingerprint"]])
                operation = await session.scalar(
                    select(AdminTelegramSessionOperation).where(
                        AdminTelegramSessionOperation.idempotency_key == key,
                    ),
                )
                if operation is not None:
                    if operation.type != "upload":
                        raise AdminSessionError(409, "idempotency_conflict", "Ключ уже использован для другой операции")
                    row = await session.get(AdminTelegramSession, operation.session_id)
                    if row is None:
                        raise AdminSessionError(409, "operation_broken", "Операция ссылается на отсутствующую сессию")
                    if operation.status == "done":
                        return operation, row, True
                    operation.status = "running"
                    operation.error_code = None
                    return operation, row, False
                duplicate = await session.scalar(
                    select(AdminTelegramSession).where(
                        (AdminTelegramSession.phone_fingerprint == values["phone_fingerprint"])
                        | (AdminTelegramSession.session_fingerprint == values["session_fingerprint"]),
                    ),
                )
                if duplicate is not None:
                    operation = AdminTelegramSessionOperation(
                        idempotency_key=key,
                        session_id=duplicate.id,
                        type="upload",
                        destination=duplicate.location,
                        status="done",
                        updated_by=values["admin_id"],
                    )
                    session.add(operation)
                    return operation, duplicate, True
                storage_name = f"session_{uuid.uuid4().hex}.session"
                phone_fields = self._phone_fields(values["phone"])
                proxy_fields = self._proxy_fields(values["proxy_url"])
                row = AdminTelegramSession(
                    alias=values["alias"],
                    storage_name=storage_name,
                    **phone_fields,
                    session_fingerprint=values["session_fingerprint"],
                    **proxy_fields,
                    location=values["location"],
                    status="available" if values["location"] == "pool" else "assigned",
                    enabled=False,
                    restart_required=values["location"] != "pool",
                    updated_by=values["admin_id"],
                )
                session.add(row)
                await session.flush()
                operation = AdminTelegramSessionOperation(
                    idempotency_key=key,
                    session_id=row.id,
                    type="upload",
                    destination=values["location"],
                    status="running",
                    updated_by=values["admin_id"],
                )
                session.add(operation)
                await session.flush()
                return operation, row, False

    def _write_new_files(self, location: str, storage_name: str, session_content: bytes, config_content: bytes) -> None:
        root = LOCATIONS[location]
        root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
        for path, content in (
            (self._safe_path(location, storage_name), session_content),
            (self._safe_path(location, storage_name, ".json"), config_content),
        ):
            if path.exists() or path.is_symlink():
                if path.is_file() and path.read_bytes() == content:
                    continue
                raise AdminSessionError(409, "destination_exists", "Файл уже существует в назначении")
            temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
            try:
                temporary.write_bytes(content)
                os.chmod(temporary, 0o600)
                with temporary.open("rb") as handle:
                    os.fsync(handle.fileno())
                if path.exists():
                    raise AdminSessionError(409, "destination_exists", "Файл уже существует в назначении")
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)

    async def move(self, session_id: int, destination: str, admin_id: int, key: str) -> AdminSessionMutationResponse:
        if destination not in LOCATIONS:
            raise AdminSessionError(400, "invalid_location", "Неизвестное назначение сессии")
        operation, row, duplicate = await self._begin_move(session_id, destination, admin_id, key)
        if duplicate:
            return AdminSessionMutationResponse(session=session_response(row), duplicate=True)
        lock_handle = None
        try:
            if row.location != destination:
                lock_handle = self._acquire_safety_lock(row.location, row.storage_name)
                self._move_files(row.location, destination, row.storage_name)
        except AdminSessionError as error:
            await self._fail(operation, error)
            raise
        finally:
            if lock_handle is not None:
                lock_handle.close()
        row.location = destination
        row.status = "available" if destination == "pool" else "assigned"
        row.enabled = False
        row.restart_required = True
        row.updated_by = admin_id
        return await self._complete(operation, row)

    async def _begin_move(self, session_id: int, destination: str, admin_id: int, key: str) -> tuple[AdminTelegramSessionOperation, AdminTelegramSession, bool]:
        async with self._db.async_session() as session:
            async with session.begin():
                row = await session.scalar(
                    select(AdminTelegramSession)
                    .where(AdminTelegramSession.id == session_id)
                    .with_for_update(),
                )
                if row is None:
                    raise AdminSessionError(404, "session_not_found", "Сессия не найдена")
                operation = await session.scalar(
                    select(AdminTelegramSessionOperation).where(
                        AdminTelegramSessionOperation.idempotency_key == key,
                    ),
                )
                if operation is not None:
                    if operation.session_id != session_id or operation.type != "move" or operation.destination != destination:
                        raise AdminSessionError(409, "idempotency_conflict", "Ключ уже использован для другой операции")
                    if operation.status == "done":
                        return operation, row, True
                    if row.enabled or row.status not in {"available", "paused", "maintenance"}:
                        raise AdminSessionError(409, "session_in_use", "Сессия была снова активирована. Приостановите её перед повтором операции")
                    operation.status = "running"
                    operation.error_code = None
                    return operation, row, False
                if row.enabled or row.status not in {"available", "paused", "maintenance"}:
                    raise AdminSessionError(409, "session_in_use", "Сначала приостановите сессию и остановите её процесс")
                operation = AdminTelegramSessionOperation(
                    idempotency_key=key,
                    session_id=session_id,
                    type="move",
                    destination=destination,
                    status="running",
                    updated_by=admin_id,
                )
                session.add(operation)
                await session.flush()
                return operation, row, False

    def _acquire_safety_lock(self, location: str, storage_name: str) -> Any:
        path = self._safe_path(location, storage_name, ".safety.lock")
        if not path.exists():
            return None
        handle = path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except (BlockingIOError, OSError):
            handle.close()
            raise AdminSessionError(409, "session_in_use", "Файл сессии занят работающим процессом") from None

    def _move_files(self, source: str, destination: str, storage_name: str) -> None:
        source_root = LOCATIONS[source]
        destination_root = LOCATIONS[destination]
        if source_root == destination_root:
            return
        destination_root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(destination_root, 0o700)
        except OSError:
            pass
        if source_root.exists() and destination_root.exists() and source_root.stat().st_dev != destination_root.stat().st_dev:
            raise AdminSessionError(409, "cross_device_unsupported", "Перемещение поддерживается только внутри одной файловой системы")
        for source_path, required in self._paths(source, storage_name):
            destination_path = destination_root / source_path.name
            if destination_path.parent != destination_root:
                raise AdminSessionError(400, "unsafe_path", "Небезопасный путь к файлу сессии")
            if destination_path.exists() or destination_path.is_symlink():
                if destination_path.is_file() and not source_path.exists():
                    continue
                if destination_path.is_file() and source_path.is_file() and self._hash_file(source_path) == self._hash_file(destination_path):
                    source_path.unlink(missing_ok=True)
                    continue
                raise AdminSessionError(409, "destination_exists", "Файл уже существует в назначении")
            if not source_path.exists():
                if required:
                    raise AdminSessionError(400, "session_files_missing", "Не найдены обязательные файлы сессии")
                continue
            os.replace(source_path, destination_path)

    @staticmethod
    def _hash_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    async def set_enabled(self, session_id: int, enabled: bool, admin_id: int, key: str) -> AdminSessionMutationResponse:
        async with self._db.async_session() as session:
            async with session.begin():
                row = await session.scalar(
                    select(AdminTelegramSession)
                    .where(AdminTelegramSession.id == session_id)
                    .with_for_update(),
                )
                if row is None:
                    raise AdminSessionError(404, "session_not_found", "Сессия не найдена")
                existing = await session.scalar(
                    select(AdminTelegramSessionOperation).where(
                        AdminTelegramSessionOperation.idempotency_key == key,
                    ),
                )
                if existing is not None:
                    if existing.session_id != session_id or existing.type != ("resume" if enabled else "pause"):
                        raise AdminSessionError(409, "idempotency_conflict", "Ключ уже использован для другой операции")
                    return AdminSessionMutationResponse(session=session_response(row), duplicate=True)
                duplicate = row.enabled == enabled
                row.enabled = enabled
                row.status = ("available" if row.location == "pool" else "assigned") if enabled else "paused"
                row.last_error_code = None if enabled else row.last_error_code
                row.updated_by = admin_id
                session.add(AdminTelegramSessionOperation(
                    idempotency_key=key,
                    session_id=session_id,
                    type="resume" if enabled else "pause",
                    destination=row.location,
                    status="done",
                    updated_by=admin_id,
                ))
                return AdminSessionMutationResponse(session=session_response(row), duplicate=duplicate)

    async def heartbeat(self, payload: dict[str, Any]) -> AdminSessionResponse:
        async with self._db.async_session() as session:
            async with session.begin():
                row = await session.scalar(
                    select(AdminTelegramSession).where(
                        AdminTelegramSession.storage_name == payload["storage_name"],
                        AdminTelegramSession.location == payload["location"],
                    ),
                )
                if row is None:
                    raise AdminSessionError(404, "session_not_found", "Сессия не зарегистрирована в пуле")
                now = datetime.now(timezone.utc)
                row.last_heartbeat_at = now
                row.last_error_code = payload.get("last_error_code")
                row.processed_total = max(row.processed_total, int(payload["processed_total"]))
                row.validations_total = max(row.validations_total, int(payload["validations_total"]))
                if row.telegram_proxy_id is not None:
                    proxy = await session.get(AdminTelegramProxy, row.telegram_proxy_id)
                    if proxy is not None:
                        proxy.last_check_at = now
                        proxy.last_error_code = row.last_error_code
                if row.enabled:
                    row.status = "available" if row.location == "pool" else "assigned"
                    row.restart_required = False
                return session_response(row)

    async def _fail(self, operation: AdminTelegramSessionOperation, error: AdminSessionError) -> None:
        async with self._db.async_session() as session:
            async with session.begin():
                current = await session.get(AdminTelegramSessionOperation, operation.id)
                if current is not None:
                    current.status = "failed"
                    current.error_code = error.code[:100]
                    await session.flush()

    async def _complete(self, operation: AdminTelegramSessionOperation, row: AdminTelegramSession) -> AdminSessionMutationResponse:
        async with self._db.async_session() as session:
            async with session.begin():
                current_operation = await session.get(AdminTelegramSessionOperation, operation.id)
                current_row = await session.get(AdminTelegramSession, row.id)
                if current_operation is None or current_row is None:
                    raise AdminSessionError(409, "operation_broken", "Операция или сессия была удалена")
                current_row.location = row.location
                current_row.status = row.status
                current_row.enabled = row.enabled
                current_row.restart_required = row.restart_required
                current_row.updated_by = row.updated_by
                current_operation.status = "done"
                current_operation.completed_at = datetime.now(timezone.utc)
                return AdminSessionMutationResponse(session=session_response(current_row), duplicate=False)
