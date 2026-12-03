import asyncio
import json
import logging
import mimetypes
import os
import random
import signal
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, cast

import httpx

from sqlalchemy import func, or_, select, update

from telethon import TelegramClient, events
from telethon.errors import (
    FloodWaitError,
    RPCError,
    UsernameInvalidError,
    UsernameNotOccupiedError,
    UserPrivacyRestrictedError,
)
from telethon.network.connection.tcpintermediate import ConnectionTcpIntermediate
from telethon.network.connection.tcpmtproxy import ConnectionTcpMTProxyRandomizedIntermediate
from telethon.tl.types import DocumentAttributeFilename, InputPeerUser, User as TelegramUser

from src.api.services.auto_outreach import AutoOutreachService
from src.api.services.outreach_policy import (
    OutreachPolicy,
    get_outreach_policy,
    local_day_start_utc,
    seconds_until_next_local_day,
    seconds_until_next_window,
    within_send_window,
)
from src.api.services.telegram_contact_metadata import get_verified_telegram_contacts
from src.api.services.telegram_contact_store import TelegramContactStore
from src.api.services.telegram_entity_cache import cache_session_entity, entity_from_cache
from src.api.services.telegram_session_safety import (
    TelegramSessionCooldown,
    TelegramSessionDisabled,
    TelegramSessionSafety,
)
from src.config.config import MEDIA_DIR, Settings, load_settings
from src.db.database import Database
from src.db.models import Account, CreatorMessage, SenderAccount, TelegramProxyEndpoint, User
from src.utils.proxy import build_telethon_proxy

logger = logging.getLogger("telegram_outreach")


def _input_peer_from_entity(entity: Any, contact: dict[str, Any]) -> InputPeerUser:
    """Build a peer only when the entity still matches the verified contact."""
    expected_id = int(contact["telegram_id"])
    expected_username = str(contact["username"]).casefold()
    if not isinstance(entity, TelegramUser):
        raise ValueError("Verified Telegram target is not a personal user")
    if int(entity.id) != expected_id:
        raise ValueError("Resolved Telegram user id does not match the verified contact")
    if (entity.username or "").casefold() != expected_username:
        raise ValueError("Resolved Telegram username does not match the verified contact")
    if not isinstance(entity.access_hash, int):
        raise ValueError("Resolved Telegram user has no access hash")
    return InputPeerUser(user_id=expected_id, access_hash=entity.access_hash)


async def _verified_input_peer(
    client: TelegramClient,
    safety: TelegramSessionSafety,
    store: TelegramContactStore,
    session_name: str,
    contact: dict[str, Any],
) -> InputPeerUser:
    """Reuse a session-owned peer and resolve a missing entry at most once."""
    username = str(contact["username"])
    cached = store.cached_session_entity(session_name, username)
    if cached is not None:
        return _input_peer_from_entity(entity_from_cache(cached), contact)
    try:
        entity = await safety.call(client.get_entity, username, method="resolve")
    except (UsernameNotOccupiedError, UsernameInvalidError, ValueError):
        cache_session_entity(store, session_name, username, None)
        raise
    cache_session_entity(store, session_name, username, entity)
    return _input_peer_from_entity(entity, contact)


class TelegramOutreachWorker:
    def __init__(self, db: Database, settings: Settings, shutdown_event: asyncio.Event) -> None:
        self.db = db
        self.settings = settings
        self.shutdown_event = shutdown_event
        self.poll_interval_s: int = 5
        self.batch_size: int = 10
        self.client: TelegramClient | None = None
        self.safety: TelegramSessionSafety | None = None
        self.clients: dict[int, TelegramClient] = {}
        self.safeties: dict[int, TelegramSessionSafety] = {}
        self.account_users: dict[int, int] = {}
        self.pool_sync_interval_s: float = 15.0
        self.last_pool_sync: float = 0.0
        self.cooldown_until: float = 0.0
        self.deferred_senders: dict[int, float] = {}
        self.contact_store_path = Path(getattr(
            settings,
            "telegram_contact_pipeline_store",
            Path("var/lib/telegram-contact-pipeline/pipeline.sqlite3"),
        ))
        self.contact_store: TelegramContactStore | None = None
        self.legacy_session_name: str | None = None
        self.api_base_url: str = self.settings.api_base_url.rstrip("/")
        if not self.api_base_url:
            raise ValueError("API_BASE_URL must be configured in settings/.env for TelegramOutreachWorker")

    def _managed_session_dir(self) -> Path:
        configured = getattr(self.settings, "telegram_outreach_session_dir", None)
        return Path(configured) if configured is not None else Path(self.settings.session_dir)

    def _managed_session_paths(self, account_id: int) -> tuple[Path, Path]:
        stem = self._managed_session_dir() / f"telegram_{account_id}"
        return stem.with_suffix(".session"), stem.with_suffix(".json")

    def _pipeline_store(self) -> TelegramContactStore:
        if self.contact_store is None:
            self.contact_store = TelegramContactStore(self.contact_store_path)
        return self.contact_store

    def _sender_session_name(self, sender_account_id: int | None) -> str:
        if sender_account_id is not None:
            return self._managed_session_paths(sender_account_id)[0].name
        if self.legacy_session_name is None:
            raise RuntimeError("Legacy Telegram session name is not initialized")
        return self.legacy_session_name

    async def _disconnect_managed(self, account_id: int) -> None:
        client = self.clients.pop(account_id, None)
        safety = self.safeties.pop(account_id, None)
        self.account_users.pop(account_id, None)
        if client is not None and client.is_connected():
            await cast(Awaitable[None], client.disconnect())
        if safety is not None:
            safety.close()
        if self.client is client:
            self.client = next(iter(self.clients.values()), None)
            self.safety = next(iter(self.safeties.values()), None)

    async def _mark_connected(self, account_ids: set[int]) -> None:
        if not account_ids:
            return
        async with self.db.async_session() as session:
            await session.execute(
                update(SenderAccount)
                .where(
                    SenderAccount.id.in_(account_ids),
                    SenderAccount.platform == "telegram",
                    SenderAccount.provider == "telethon",
                )
                .values(
                    last_polled_at=datetime.now(timezone.utc),
                    remote_status="authorized",
                    last_error_code=None,
                ),
            )
            await session.commit()

    async def _mark_unavailable(self, account_id: int, error_code: str) -> None:
        try:
            async with self.db.async_session() as session:
                await session.execute(
                    update(SenderAccount)
                    .where(SenderAccount.id == account_id)
                    .values(remote_status="unavailable", last_error_code=error_code[:100]),
                )
                await session.commit()
        except Exception:
            # Health persistence must not hide the original connection failure.
            logger.exception("Could not persist Telegram health state account_id=%s", account_id)

    async def _disable_managed(self, account_id: int, error_code: str) -> None:
        await self._disconnect_managed(account_id)
        async with self.db.async_session() as session:
            await session.execute(
                update(SenderAccount)
                .where(SenderAccount.id == account_id)
                .values(
                    status="auth_error",
                    rotation_enabled=False,
                    remote_status="unauthorized",
                    last_error_code=error_code[:100],
                ),
            )
            await session.commit()

    async def _connect_managed(self, account: SenderAccount) -> bool:
        session_path, json_path = self._managed_session_paths(account.id)
        if not session_path.exists() or not json_path.exists():
            logger.error("Managed Telegram session files are missing for account_id=%s", account.id)
            await self._mark_unavailable(account.id, "session_files_missing")
            return False
        try:
            config = json.loads(json_path.read_text(encoding="utf-8"))
            api_id = int(config.get("api_id") or self.settings.api_id)
            api_hash = str(config.get("api_hash") or self.settings.api_hash)
            proxy_url = config.get("proxy_url")
            if not isinstance(proxy_url, str) or not proxy_url.strip():
                raise ValueError("A configured proxy is required; direct connections are forbidden")
            proxy = build_telethon_proxy(proxy_url)
            if proxy is None:
                raise ValueError("A configured proxy is required; direct connections are forbidden")
            kwargs: dict[str, Any] = {
                "connection": ConnectionTcpIntermediate,
                "timeout": 30,
                "flood_sleep_threshold": 1,
                "device_model": config.get("device_model", "PC 64bit"),
                "app_version": config.get("app_version", "4.16.8"),
                "system_version": config.get("system_version", "Windows 10"),
                "lang_code": config.get("lang_code", "en"),
                "system_lang_code": config.get("system_lang_code", "en-US"),
            }
            if proxy and proxy.pop("is_mtproxy", False):
                kwargs["connection"] = ConnectionTcpMTProxyRandomizedIntermediate
                kwargs["proxy"] = (proxy["addr"], proxy["port"], proxy["secret"])
            elif proxy:
                kwargs["proxy"] = proxy
            safety = TelegramSessionSafety(session_path, min_interval_s=5.0, hourly_limit=100, daily_limit=1500)
            safety.acquire()
            client = TelegramClient(str(session_path.with_suffix("")), api_id, api_hash, **kwargs)
            try:
                await safety.call(client.connect)
                if not await safety.call(client.is_user_authorized):
                    raise TelegramSessionDisabled("unauthorized")
                me = await safety.call(client.get_me)
            except Exception:
                if client.is_connected():
                    await cast(Awaitable[None], client.disconnect())
                safety.close()
                raise
        except Exception as error:
            logger.error("Managed Telegram session failed account_id=%s error=%s", account.id, type(error).__name__)
            if isinstance(error, TelegramSessionDisabled):
                await self._disable_managed(account.id, str(error))
            else:
                await self._mark_unavailable(account.id, type(error).__name__)
            return False

        self.clients[account.id] = client
        self.safeties[account.id] = safety
        self.account_users[account.id] = account.user_id
        self.client = self.client or client
        self.safety = self.safety or safety

        async def incoming_handler(event: events.NewMessage.Event, account_id: int = account.id) -> None:
            await self._handle_incoming_message(
                event,
                sender_account_id=account_id,
                sender_user_id=account.user_id,
                safety=safety,
            )

        client.add_event_handler(incoming_handler, events.NewMessage(incoming=True))
        await self._mark_connected({account.id})
        logger.info(
            "Managed Telegram session connected account_id=%s user_id=%s telegram_id=%s",
            account.id,
            account.user_id,
            getattr(me, "id", None),
        )
        return True

    async def sync_managed_sessions(self) -> bool:
        async with self.db.async_session() as session:
            accounts = list((await session.execute(
                select(SenderAccount)
                .join(
                    TelegramProxyEndpoint,
                    TelegramProxyEndpoint.id == SenderAccount.telegram_proxy_id,
                )
                .where(
                    SenderAccount.platform == "telegram",
                    SenderAccount.provider == "telethon",
                    SenderAccount.status == "ok",
                    SenderAccount.deleted_at.is_(None),
                    TelegramProxyEndpoint.enabled.is_(True),
                ).order_by(SenderAccount.id.asc()),
            )).scalars().all())
        active_ids = {account.id for account in accounts}
        for account_id in set(self.clients) - active_ids:
            await self._disconnect_managed(account_id)
        for account in accounts:
            client = self.clients.get(account.id)
            if client is not None and client.is_connected():
                continue
            await self._disconnect_managed(account.id)
            await self._connect_managed(account)
        await self._mark_connected({
            account.id
            for account in accounts
            if self.clients.get(account.id) is not None and self.clients[account.id].is_connected()
        })
        self.last_pool_sync = asyncio.get_running_loop().time()
        return bool(accounts)

    def _find_session(self) -> tuple[Path, Path | None] | None:
        candidates: list[Path] = [
            self.settings.session_dir.parent / "telegram_outreach_pool",
            self.settings.session_dir / "outreach",
            self.settings.session_dir / "parser",
            self.settings.session_dir,
        ]
        for directory in candidates:
            if not directory.is_dir():
                continue
            for session_file in sorted(directory.glob("*.session")):
                session_path = session_file
                json_config_path = session_path.with_suffix(".json")
                if json_config_path.exists():
                    return session_path, json_config_path
                return session_path, None
        return None

    async def init_telethon(self) -> bool:
        found = self._find_session()
        if found is None:
            logger.error("No Telegram session found in session directories")
            return False

        session_path, json_config_path = found
        self.legacy_session_name = session_path.name
        logger.info("Found session file: %s (config: %s)", session_path.name, json_config_path.name if json_config_path else None)

        proxy_url: str | None = self.settings.proxy_url
        device_model: str = getattr(self.settings, "device_model", "Desktop")
        app_version: str = getattr(self.settings, "app_version", "1.0.0")
        system_version: str = getattr(self.settings, "system_version", "Windows 10")
        lang_code: str = getattr(self.settings, "lang_code", "en")

        if json_config_path is not None and json_config_path.exists():
            try:
                with json_config_path.open("r", encoding="utf-8") as f:
                    config_data: dict[str, Any] = json.loads(f.read())
                proxy_url = config_data.get("proxy_url", proxy_url)
                device_model = config_data.get("device_model", device_model)
                app_version = config_data.get("app_version", app_version)
                system_version = config_data.get("system_version", system_version)
                lang_code = config_data.get("lang_code", lang_code)
            except Exception as e:
                logger.warning("Failed to read session JSON config: %s", e)

        try:
            proxy_dict = build_telethon_proxy(proxy_url)
        except ValueError as e:
            logger.error("Telegram outreach disabled: invalid proxy configuration: %s", e)
            return False
        if proxy_dict is None:
            logger.error("Telegram outreach disabled: a configured proxy is required for every session")
            return False

        connection_type = ConnectionTcpMTProxyRandomizedIntermediate if proxy_dict.get("is_mtproxy") else ConnectionTcpIntermediate
        safety = TelegramSessionSafety(session_path, min_interval_s=5.0, hourly_limit=100, daily_limit=1500)
        try:
            safety.acquire()
            client = TelegramClient(
                str(session_path.with_suffix("")), self.settings.api_id, self.settings.api_hash,
                proxy=cast(dict[str, Any], proxy_dict), connection=connection_type,
                timeout=30, flood_sleep_threshold=1,
                device_model=device_model, app_version=app_version,
                system_version=system_version, lang_code=lang_code,
            )
            self.client = client
            self.safety = safety
            await safety.call(client.connect)
            if not await safety.call(client.is_user_authorized):
                raise RuntimeError("Telegram session is not authorized")
            me = await safety.call(client.get_me)
        except Exception as error:
            logger.error("Telegram session initialization stopped: %s", type(error).__name__)
            if self.client is not None and self.client.is_connected():
                await cast(Awaitable[None], self.client.disconnect())
            safety.close()
            self.client = None
            self.safety = None
            return False

        me_id = getattr(me, "id", None)
        me_username = getattr(me, "username", None)
        logger.info("Telegram client connected and authorized as @%s (id=%s)", me_username, me_id)

        async with self.db.async_session() as session:
            await session.execute(
                update(CreatorMessage)
                .where(
                    CreatorMessage.channel_type == "telegram",
                    CreatorMessage.external_message_id == "SENDING",
                )
                .values(external_message_id=None)
            )
            await session.commit()

        client.add_event_handler(self._handle_incoming_message, events.NewMessage(incoming=True))

        return True

    async def _resolve_outbox_file(self, media_url: str) -> tuple[str | None, bool]:
        filename = Path(media_url).name
        local_path = MEDIA_DIR / filename
        if local_path.exists():
            return str(local_path), False
        if Path(media_url).exists():
            return media_url, False
        if media_url.startswith("http://") or media_url.startswith("https://"):
            return await self._download_to_temp(media_url)
        return None, False

    async def _download_to_temp(self, url: str) -> tuple[str | None, bool]:
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                response = await client.get(url)
                if response.status_code != 200:
                    logger.error("Failed to download outbox media from %s: HTTP %d", url, response.status_code)
                    return None, False
                suffix = Path(url).suffix or ""
                fd, temp_path = tempfile.mkstemp(suffix=suffix)
                with os.fdopen(fd, "wb") as f:
                    f.write(response.content)
                return temp_path, True
        except Exception as e:
            logger.error("Exception while downloading outbox media from %s: %s", url, e)
            return None, False

    def _detect_media_type(self, message: Any) -> tuple[str | None, str | None]:
        if message.photo:
            return "image", "photo.jpg"
        if message.video:
            return "video", getattr(message.video, "file_name", None) or "video.mp4"
        if message.document:
            original_filename: str | None = None
            for attr in message.document.attributes:
                if isinstance(attr, DocumentAttributeFilename):
                    original_filename = attr.file_name
                    break
            mime_type: str = getattr(message.document, "mime_type", "") or ""
            if mime_type.startswith("image/"):
                media_type = "image"
            elif mime_type.startswith("video/"):
                media_type = "video"
            else:
                media_type = "document"
            return media_type, original_filename or "document.bin"
        return None, None

    async def _save_inbound_media(self, event: events.NewMessage.Event, filename: str | None) -> str | None:
        try:
            clean_name = filename or "document.bin"
            unique_name = f"{uuid.uuid4().hex}_{clean_name}"
            target_path = MEDIA_DIR / unique_name
            downloaded = await event.message.download_media(file=str(target_path))
            if downloaded:
                saved_media_url = f"/media/{unique_name}"
                logger.info("Inbound media saved successfully: %s (original: %s)", saved_media_url, clean_name)
                return saved_media_url
            logger.error("Telegram download_media returned None for message %s", event.message.id)
            return None
        except Exception as e:
            logger.error("Failed to download inbound Telegram media: %s", e, exc_info=True)
            return None

    async def _handle_incoming_message(
        self,
        event: events.NewMessage.Event,
        *,
        sender_account_id: int | None = None,
        sender_user_id: int | None = None,
        safety: TelegramSessionSafety | None = None,
    ) -> None:
        if not event.is_private or event.out:
            return

        text = event.raw_text or event.message.message or ""
        has_media = event.message.media is not None
        if not text.strip() and not has_media:
            return

        detected_media_type: str | None = None
        detected_filename: str | None = None
        saved_media_url: str | None = None

        if has_media:
            detected_media_type, detected_filename = self._detect_media_type(event.message)
            saved_media_url = await self._save_inbound_media(event, detected_filename)

        active_safety = safety or self.safety
        if active_safety is None:
            raise RuntimeError("Telegram session safety is not initialized")
        sender = await active_safety.call(event.get_sender)
        sender_id = event.sender_id
        raw_username = getattr(sender, "username", None)
        username_clean = raw_username.lstrip("@").strip().lower() if raw_username else None

        async with self.db.async_session() as session:
            stmt_dup = (
                select(CreatorMessage.id)
                .where(CreatorMessage.external_message_id == str(event.message.id))
                .limit(1)
            )
            if sender_account_id is not None:
                stmt_dup = stmt_dup.where(CreatorMessage.sender_account_id == sender_account_id)
            res_dup = await session.execute(stmt_dup)
            if res_dup.scalar_one_or_none() is not None:
                return

            targets = [str(sender_id)]
            if username_clean:
                targets.extend([username_clean, f"@{username_clean}"])
            stmt_prev = (
                select(CreatorMessage.account_id, CreatorMessage.user_id, CreatorMessage.deal_id)
                .where(
                    CreatorMessage.channel_type == "telegram",
                    func.lower(CreatorMessage.channel_target).in_([t.lower() for t in targets]),
                )
                .order_by(CreatorMessage.created_at.desc())
                .limit(1)
            )
            if sender_account_id is not None:
                stmt_prev = stmt_prev.where(CreatorMessage.sender_account_id == sender_account_id)
            if sender_user_id is not None:
                stmt_prev = stmt_prev.where(CreatorMessage.user_id == sender_user_id)
            res_prev = await session.execute(stmt_prev)
            row_prev = res_prev.first()

            matched_account_id: int | None = None
            matched_user_id: int | None = sender_user_id
            matched_deal_id: int | None = None

            if row_prev is not None:
                matched_account_id, matched_user_id, matched_deal_id = row_prev
            else:
                verified_matches = [
                    Account.raw_metadata["telegram_verified_contacts"]["contacts"].contains([
                        {"telegram_id": str(sender_id)},
                    ]),
                ]
                if username_clean:
                    verified_matches.append(
                        Account.raw_metadata["telegram_verified_contacts"]["contacts"].contains([
                            {"username": username_clean},
                        ]),
                    )
                stmt_acc = select(Account.id).where(or_(*verified_matches)).limit(1)
                res_acc = await session.execute(stmt_acc)
                matched_account_id = res_acc.scalar_one_or_none()
                if matched_account_id is None:
                    logger.warning("Incoming Telegram message from unknown sender: id=%s username=%s", sender_id, username_clean)
                    return

                if matched_user_id is None:
                    stmt_user = select(User.id).order_by(User.id.asc()).limit(1)
                    res_user = await session.execute(stmt_user)
                    matched_user_id = res_user.scalar_one_or_none()
                if matched_user_id is None:
                    return

            msg_date = event.message.date
            incoming_msg = CreatorMessage(
                user_id=matched_user_id,
                account_id=matched_account_id,
                deal_id=matched_deal_id,
                sender_account_id=sender_account_id,
                sender_type="creator",
                channel_type="telegram",
                channel_target=f"@{raw_username}" if raw_username else str(sender_id),
                external_message_id=str(event.message.id),
                text=text if text.strip() else None,
                media_url=saved_media_url,
                media_name=detected_filename,
                media_type=detected_media_type,
                is_read=False,
                created_at=msg_date,
            )
            session.add(incoming_msg)
            await session.commit()
            logger.info("Saved incoming Telegram message from @%s (id=%s) for account_id=%s", raw_username, sender_id, matched_account_id)

    def _purge_deferred_senders(self) -> None:
        now = asyncio.get_running_loop().time()
        for account_id in [key for key, until in self.deferred_senders.items() if until <= now]:
            self.deferred_senders.pop(account_id, None)

    def _defer_sender(self, account_id: int, retry_after_s: float) -> None:
        if retry_after_s <= 0:
            return
        self.deferred_senders[account_id] = max(
            self.deferred_senders.get(account_id, 0.0),
            asyncio.get_running_loop().time() + retry_after_s,
        )

    async def _delivery_retry_after(
        self,
        *,
        sender_account_id: int,
        user_id: int,
        policy: OutreachPolicy,
    ) -> float:
        now = datetime.now(timezone.utc)
        deferred_until = self.deferred_senders.get(sender_account_id)
        if deferred_until is not None:
            remaining = deferred_until - asyncio.get_running_loop().time()
            if remaining > 0:
                return remaining
        if not within_send_window(policy, now):
            return seconds_until_next_window(policy, now)
        async with self.db.async_session() as session:
            last_sent = await session.scalar(
                select(func.max(func.coalesce(CreatorMessage.sent_at, CreatorMessage.created_at))).where(
                    CreatorMessage.sender_account_id == sender_account_id,
                    CreatorMessage.sender_type == "user",
                    func.lower(CreatorMessage.channel_type) == "telegram",
                    CreatorMessage.external_message_id.op("~")("^[0-9]+$"),
                )
            )
            if policy.daily_message_limit is not None:
                sent_today = await session.scalar(
                    select(func.count(CreatorMessage.id)).where(
                        CreatorMessage.sender_account_id == sender_account_id,
                        CreatorMessage.sender_type == "user",
                        func.lower(CreatorMessage.channel_type) == "telegram",
                        CreatorMessage.external_message_id.op("~")("^[0-9]+$"),
                        func.coalesce(CreatorMessage.sent_at, CreatorMessage.created_at) >= local_day_start_utc(policy, now),
                    )
                )
                if (sent_today or 0) >= policy.daily_message_limit:
                    return max(seconds_until_next_local_day(policy, now), 60.0)
        if last_sent is not None and policy.max_interval_seconds > 0:
            interval = random.uniform(policy.min_interval_seconds, policy.max_interval_seconds)
            elapsed = (now - last_sent).total_seconds()
            return max(0.0, interval - elapsed)
        return 0.0

    async def _defer_message(self, message_id: int, sender_account_id: int, retry_after_s: float, reason: str) -> None:
        self._defer_sender(sender_account_id, retry_after_s)
        async with self.db.async_session() as session:
            await session.execute(
                update(CreatorMessage)
                .where(CreatorMessage.id == message_id)
                .values(external_message_id=None)
            )
            await session.commit()
        logger.info(
            "Telegram message deferred msg_id=%s sender_account_id=%s reason=%s retry_after_s=%.0f",
            message_id,
            sender_account_id,
            reason,
            retry_after_s,
        )

    async def process_outbox_batch(self) -> int:
        if self.client is None and not self.clients:
            return 0

        loop_time = asyncio.get_running_loop().time()
        if loop_time < self.cooldown_until:
            return 0

        processed_count = 0
        self._purge_deferred_senders()
        deferred_ids = set(self.deferred_senders)

        async with self.db.async_session() as session:
            conditions = [
                CreatorMessage.channel_type == "telegram",
                CreatorMessage.sender_type == "user",
                CreatorMessage.external_message_id.is_(None),
                CreatorMessage.channel_target.is_not(None),
            ]
            if deferred_ids:
                conditions.append(or_(
                    CreatorMessage.sender_account_id.is_(None),
                    CreatorMessage.sender_account_id.notin_(deferred_ids),
                ))
            stmt = (
                select(CreatorMessage)
                .where(*conditions)
                .order_by(CreatorMessage.created_at.asc())
                .limit(max(self.batch_size * 10, 100))
                .with_for_update(skip_locked=True)
            )
            messages = list((await session.execute(stmt)).scalars().all())
            if not messages:
                return 0

            account_rows = (await session.execute(
                select(Account.id, Account.raw_metadata).where(Account.id.in_({m.account_id for m in messages})),
            )).all()
            verified_map = {
                account_id: get_verified_telegram_contacts(raw_metadata)
                for account_id, raw_metadata in account_rows
            }
            tasks_data = [
                {
                    "id": m.id,
                    "account_id": m.account_id,
                    "sender_account_id": m.sender_account_id,
                    "user_id": m.user_id,
                    "target": (m.channel_target or "").lstrip("@").strip(),
                    "text": m.text or "",
                    "media_url": m.media_url,
                    "media_name": m.media_name,
                }
                for m in messages
            ]

            for m in messages:
                m.external_message_id = "SENDING"
            await session.commit()

        policies: dict[int, OutreachPolicy] = {}
        for task in tasks_data:
            msg_id = task["id"]
            target = task["target"]
            text = task["text"]
            media_url = task["media_url"]
            media_name = task["media_name"]
            sender_account_id = task["sender_account_id"]
            if sender_account_id is not None:
                user_id = task["user_id"]
                if user_id not in policies:
                    async with self.db.async_session() as session:
                        policies[user_id] = await get_outreach_policy(session, user_id)
                retry_after_s = await self._delivery_retry_after(
                    sender_account_id=sender_account_id,
                    user_id=user_id,
                    policy=policies[user_id],
                )
                if retry_after_s > 0:
                    await self._defer_message(msg_id, sender_account_id, retry_after_s, "delivery_policy")
                    continue
            client = self.clients.get(sender_account_id) if sender_account_id is not None else self.client
            safety = self.safeties.get(sender_account_id) if sender_account_id is not None else self.safety
            if client is None or safety is None or not client.is_connected():
                async with self.db.async_session() as session:
                    await session.execute(update(CreatorMessage).where(CreatorMessage.id == msg_id).values(external_message_id=None))
                    await session.commit()
                logger.warning("Telegram message deferred: sender account %s is not connected", sender_account_id)
                continue

            if not target:
                async with self.db.async_session() as session:
                    await session.execute(update(CreatorMessage).where(CreatorMessage.id == msg_id).values(external_message_id="FAILED:EMPTY_TARGET"))
                    await session.commit()
                processed_count += 1
                continue
            verified_contact = next((
                item for item in verified_map.get(task["account_id"], [])
                if target.casefold() in {item["username"].casefold(), item["telegram_id"]}
            ), None)
            if verified_contact is None:
                async with self.db.async_session() as session:
                    await session.execute(update(CreatorMessage).where(CreatorMessage.id == msg_id).values(external_message_id="FAILED:UNVERIFIED_TARGET"))
                    await session.commit()
                processed_count += 1
                continue

            try:
                entity = await _verified_input_peer(
                    client,
                    safety,
                    self._pipeline_store(),
                    self._sender_session_name(sender_account_id),
                    verified_contact,
                )
                if media_url:
                    file_path, is_temp = await self._resolve_outbox_file(media_url)
                    if file_path is None:
                        async with self.db.async_session() as session:
                            await session.execute(update(CreatorMessage).where(CreatorMessage.id == msg_id).values(external_message_id="FAILED:MEDIA_DOWNLOAD_ERROR"))
                            await session.commit()
                        logger.error("Failed to resolve media for %s: %s", target, media_url)
                        processed_count += 1
                        continue
                    try:
                        file_attributes = [DocumentAttributeFilename(file_name=media_name)] if media_name else []
                        last_pct = -1

                        def _upload_progress(current: int, total: int) -> None:
                            nonlocal last_pct
                            if total <= 0:
                                return
                            pct = int((current / total) * 100)
                            if pct >= last_pct + 20 or pct == 100:
                                last_pct = pct
                                cur_mb = current / (1024 * 1024)
                                tot_mb = total / (1024 * 1024)
                                logger.info("Uploading %s to Telegram: %d%% (%.1f / %.1f MB)", media_name or "file", pct, cur_mb, tot_mb)

                        is_video = False
                        if media_name:
                            ext = Path(media_name).suffix.lower()
                            if ext in [".mp4", ".mov", ".avi", ".mkv", ".webm"]:
                                is_video = True
                        if text and len(text) > 1024:
                            sent = await safety.call(
                                client.send_file,
                                entity,
                                file=file_path,
                                caption="",
                                attributes=file_attributes,
                                progress_callback=_upload_progress,
                                supports_streaming=is_video,
                            )
                            await safety.call(client.send_message, entity, text)
                        else:
                            sent = await safety.call(
                                client.send_file,
                                entity,
                                file=file_path,
                                caption=text or "",
                                attributes=file_attributes,
                                progress_callback=_upload_progress,
                                supports_streaming=is_video,
                            )
                    finally:
                        if is_temp:
                            Path(file_path).unlink(missing_ok=True)
                else:
                    sent = await safety.call(client.send_message, entity, text or "")

                sent_id = sent.id if not isinstance(sent, list) else (sent[0].id if sent else None)
                if sent_id is None:
                    raise RuntimeError("Telegram returned no message id")

                async with self.db.async_session() as session:
                    await session.execute(
                        update(CreatorMessage)
                        .where(CreatorMessage.id == msg_id)
                        .values(
                            external_message_id=str(sent_id),
                            delivery_status="sent",
                            sent_at=datetime.now(timezone.utc),
                        ),
                    )
                    await session.commit()
                logger.info("Successfully sent message to %s and committed external_message_id=%s", target, sent_id)
                if sender_account_id is not None:
                    policy = policies[task["user_id"]]
                    interval = random.uniform(policy.min_interval_seconds, policy.max_interval_seconds)
                    self._defer_sender(sender_account_id, interval)
                processed_count += 1
            except TelegramSessionDisabled as e:
                async with self.db.async_session() as session:
                    await session.execute(
                        update(CreatorMessage)
                        .where(CreatorMessage.id == msg_id)
                        .values(external_message_id=None, delivery_status="pending"),
                    )
                    await session.commit()
                if sender_account_id is not None:
                    await self._disable_managed(sender_account_id, str(e))
                break
            except TelegramSessionCooldown as e:
                async with self.db.async_session() as session:
                    await session.execute(update(CreatorMessage).where(CreatorMessage.id == msg_id).values(external_message_id=None))
                    await session.commit()
                self.cooldown_until = asyncio.get_running_loop().time() + e.retry_after_s
                break
            except FloodWaitError as e:
                async with self.db.async_session() as session:
                    await session.execute(update(CreatorMessage).where(CreatorMessage.id == msg_id).values(external_message_id=None))
                    await session.commit()
                self.cooldown_until = asyncio.get_running_loop().time() + e.seconds
                break
            except (UserPrivacyRestrictedError, UsernameNotOccupiedError, UsernameInvalidError) as e:
                async with self.db.async_session() as session:
                    await session.execute(update(CreatorMessage).where(CreatorMessage.id == msg_id).values(external_message_id=f"FAILED:{type(e).__name__}"))
                    await session.commit()
                processed_count += 1
            except RPCError as e:
                async with self.db.async_session() as session:
                    await session.execute(update(CreatorMessage).where(CreatorMessage.id == msg_id).values(external_message_id=f"FAILED:RPC:{str(e)[:50]}"))
                    await session.commit()
                processed_count += 1
            except Exception as e:
                async with self.db.async_session() as session:
                    await session.execute(update(CreatorMessage).where(CreatorMessage.id == msg_id).values(external_message_id=f"FAILED:ERR:{str(e)[:50]}"))
                    await session.commit()
                processed_count += 1

        return processed_count

    async def close(self) -> None:
        clients = [self.client, *self.clients.values()]
        safeties = [self.safety, *self.safeties.values()]
        disconnected: set[int] = set()
        for client in clients:
            if client is None or id(client) in disconnected:
                continue
            disconnected.add(id(client))
            if client.is_connected():
                await cast(Awaitable[None], client.disconnect())
        closed: set[int] = set()
        for safety in safeties:
            if safety is None or id(safety) in closed:
                continue
            closed.add(id(safety))
            safety.close()
        self.client = None
        self.safety = None
        self.clients.clear()
        self.safeties.clear()
        self.account_users.clear()


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    settings = load_settings()
    db = Database(settings.db_url, echo=False)
    shutdown_event = asyncio.Event()
    logger.info("Starting Telegram Outreach Worker daemon...")

    loop = asyncio.get_running_loop()

    def _sig_handler() -> None:
        shutdown_event.set()

    for s in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(s, _sig_handler)
        except NotImplementedError:
            signal.signal(s, lambda *_: _sig_handler())

    worker = TelegramOutreachWorker(db, settings, shutdown_event)
    outreach_service = AutoOutreachService(db, settings)
    managed_found = await worker.sync_managed_sessions()
    initialized = bool(worker.clients) if managed_found else await worker.init_telethon()

    try:
        while not shutdown_event.is_set():
            await outreach_service.process_next_job()
            now = asyncio.get_running_loop().time()
            if now - worker.last_pool_sync >= worker.pool_sync_interval_s:
                managed_found = await worker.sync_managed_sessions()
                if managed_found:
                    initialized = bool(worker.clients)
                elif worker.client is None or not worker.client.is_connected():
                    initialized = await worker.init_telethon()

            if not initialized or (managed_found and not worker.clients):
                try:
                    await asyncio.wait_for(shutdown_event.wait(), timeout=15)
                except asyncio.TimeoutError:
                    pass
                continue
            if not managed_found and (worker.client is None or not worker.client.is_connected()):
                initialized = await worker.init_telethon()
                continue

            try:
                processed = await worker.process_outbox_batch()
                if processed == 0:
                    try:
                        await asyncio.wait_for(shutdown_event.wait(), timeout=worker.poll_interval_s)
                    except asyncio.TimeoutError:
                        pass
            except Exception:
                logger.exception("Telegram outbox iteration failed")
                try:
                    await asyncio.wait_for(shutdown_event.wait(), timeout=worker.poll_interval_s)
                except asyncio.TimeoutError:
                    pass
    finally:
        logger.info("Shutting down Telegram Outreach Worker gracefully...")
        await worker.close()
        await outreach_service.close()
        await db.close()
        logger.info("Telegram Outreach Worker stopped.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass