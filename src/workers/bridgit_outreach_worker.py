import asyncio
import logging
import signal
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from src.api.services.bridgit_inbound import process_inbound_event
from src.api.services.bridgit_client import BridgitAPIError, BridgitClient
from src.api.services.bridgit_inbox import (
    extract_inbox_threads,
    extract_thread,
    inbox_thread_cursor,
    thread_incoming_events,
)
from src.api.services.communication_domain import CommunicationServiceError, ensure_active_thread
from src.config.config import Settings, load_settings
from src.db.database import Database
from src.db.models import Account, CreatorMessage, Deal, SenderAccount

logger = logging.getLogger(__name__)

SENDING_MARKER = "SENDING"
QUEUED_PREFIX = "bridgit:queued:"
SENT_PREFIX = "bridgit:sent:"
FAILED_PREFIX = "FAILED:"
NO_RECIPIENT_MARKER = "FAILED:no_recipient"
STATS_WINDOW_HOURS = 24
MIN_STATS_INTERVAL_S = 30.0
DEFAULT_POLL_INTERVAL_S = 15.0
USERNAME_KEYS = ("username", "login", "handle", "recipient", "target", "user")
STATUS_KEYS = ("status", "error", "reason", "message", "detail")
ACTIONTIME_KEYS = ("actiontime", "action_time", "time", "timestamp", "date", "sent_at")


class BridgitOutreachWorker:

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        poll_interval: float | None = None,
        batch_size: int = 10,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        if poll_interval is not None:
            self._poll_interval = float(poll_interval)
        else:
            self._poll_interval = float(
                settings.bridgit_poll_interval_s or DEFAULT_POLL_INTERVAL_S
            )
        self._batch_size = batch_size
        self._stop_event = asyncio.Event()
        self._inbox_hashes: dict[str, str] = {}
        self._thread_cursors: dict[tuple[str, str], str] = {}
        self._client = BridgitClient(
            api_key=settings.bridgit_api_key or "",
            account_login=settings.bridgit_account_login,
            base_url=settings.bridgit_base_url,
            timeout=settings.bridgit_http_timeout_s,
            get_retries=settings.bridgit_get_retries,
            web_api_key=settings.bridgit_web_api_key,
            web_cookie=settings.bridgit_web_cookie,
            web_timeout=settings.bridgit_web_timeout_s,
        )

    async def start(self) -> None:
        if not self._settings.bridgit_api_key:
            logger.error(
                "Bridgit API key is not configured; worker will not start"
            )
            return

        async with self._session_factory() as session:
            async with session.begin():
                await session.execute(
                    update(CreatorMessage)
                    .where(CreatorMessage.external_message_id == SENDING_MARKER)
                    .where(CreatorMessage.channel_type == "instagram")
                    .values(external_message_id=None)
                )

        logger.info("Bridgit outreach worker starting")
        tasks = [
            asyncio.create_task(self._outbox_loop()),
            asyncio.create_task(self._stats_loop()),
        ]
        if self._settings.bridgit_web_api_key and self._settings.bridgit_web_cookie:
            tasks.append(asyncio.create_task(self._inbox_loop()))
        else:
            logger.warning("Bridgit web Direct is not configured; inbound sync is disabled")
        try:
            await self._stop_event.wait()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.stop()

    async def stop(self) -> None:
        self._stop_event.set()
        await self._client.aclose()

    async def _outbox_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                batch = await self._fetch_outbox_batch()
            except Exception as exc:
                logger.error("Outbox fetch error: %s", exc, exc_info=True)
                batch = []

            if not batch:
                try:
                    await asyncio.wait_for(
                        self._stop_event.wait(), timeout=self._poll_interval
                    )
                except asyncio.TimeoutError:
                    pass
                continue

            for task in batch:
                if self._stop_event.is_set():
                    break
                try:
                    await self._send_outbox_message(task)
                except Exception as exc:
                    logger.error(
                        "Outbox send error for id=%s: %s",
                        task.get("id"),
                        exc,
                        exc_info=True,
                    )
                await asyncio.sleep(0.5)

    async def _requeue_batch(self, batch: list[dict[str, Any]]) -> None:
        ids = [task["id"] for task in batch]
        if not ids:
            return
        async with self._session_factory() as session:
            async with session.begin():
                await session.execute(
                    update(CreatorMessage)
                    .where(CreatorMessage.id.in_(ids))
                    .where(CreatorMessage.external_message_id == SENDING_MARKER)
                    .values(external_message_id=None)
                )

    async def _fetch_outbox_batch(self) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            async with session.begin():
                stmt = (
                    select(CreatorMessage)
                    .where(CreatorMessage.channel_type == "instagram")
                    .where(CreatorMessage.sender_type == "user")
                    .where(CreatorMessage.external_message_id.is_(None))
                    .order_by(CreatorMessage.created_at.asc())
                    .limit(self._batch_size)
                    .with_for_update(skip_locked=True)
                )
                result = await session.execute(stmt)
                messages = list(result.scalars().all())
                if not messages:
                    return []

                tasks: list[dict[str, Any]] = []
                for message in messages:
                    tasks.append(
                        {
                            "id": message.id,
                            "text": message.text,
                            "media_url": message.media_url,
                            "account_id": message.account_id,
                            "deal_id": message.deal_id,
                            "thread_id": message.thread_id,
                            "channel_target": message.channel_target,
                            "user_id": message.user_id,
                            "sender_instagram_account_id": message.sender_instagram_account_id,
                            "sender_account_id": message.sender_account_id,
                        }
                    )
                    message.external_message_id = SENDING_MARKER
            return tasks

    async def _send_outbox_message(self, task: dict[str, Any]) -> None:
        recipient = (task.get("channel_target") or "").replace("@", "").strip()
        if not recipient:
            async with self._session_factory() as session:
                account = await session.get(Account, task["account_id"])
                if account is not None and account.username:
                    recipient = account.username.replace("@", "").strip()

        if not recipient:
            async with self._session_factory() as session:
                async with session.begin():
                    await session.execute(
                        update(CreatorMessage)
                        .where(CreatorMessage.id == task["id"])
                        .values(external_message_id=NO_RECIPIENT_MARKER)
                    )
            return

        media_url = task.get("media_url")
        if media_url and media_url.startswith("/"):
            base_url = getattr(self._settings, "api_base_url", None) or getattr(
                self._settings, "media_bridge_url", ""
            ).rstrip("/")
            media_url = f"{base_url}{media_url}"

        async with self._session_factory() as session:
            async with session.begin():
                account = await session.get(Account, task["account_id"])
                deal = await session.get(Deal, task["deal_id"]) if task.get("deal_id") else None
                if account is None:
                    await session.execute(
                        update(CreatorMessage)
                        .where(CreatorMessage.id == task["id"])
                        .values(external_message_id=NO_RECIPIENT_MARKER, delivery_status="failed"),
                    )
                    return
                try:
                    channel, thread, sender = await ensure_active_thread(
                        session,
                        user_id=task["user_id"],
                        author_account=account,
                        deal=deal,
                        platform="instagram",
                    )
                except CommunicationServiceError:
                    await session.execute(
                        update(CreatorMessage)
                        .where(CreatorMessage.id == task["id"])
                        .values(
                            external_message_id="FAILED:instagram_sender_unavailable",
                            delivery_status="failed",
                        ),
                    )
                    return
                sender_login = sender.normalized_login
                await session.execute(
                    update(CreatorMessage)
                    .where(CreatorMessage.id == task["id"])
                    .values(
                        thread_id=thread.id,
                        sender_account_id=sender.id,
                        sender_instagram_account_id=sender.legacy_account_id,
                    ),
                )

        try:
            await self._client.send_direct_message(
                recipient=recipient,
                text=task.get("text") or "",
                media_url=media_url,
                login=sender_login,
            )
            external_id = f"{QUEUED_PREFIX}{task['id']}:{int(time.time())}"
        except Exception as exc:
            logger.error(
                "Outbox send failed for message_id=%s, recipient=%s: %s",
                task["id"],
                recipient,
                exc,
                exc_info=True,
            )
            external_id = f"{FAILED_PREFIX}{str(exc)[:200]}"

        async with self._session_factory() as session:
            async with session.begin():
                await session.execute(
                    update(CreatorMessage)
                    .where(CreatorMessage.id == task["id"])
                    .values(
                        external_message_id=external_id,
                        delivery_status="queued" if external_id.startswith(QUEUED_PREFIX) else "failed",
                    )
                )

    async def _inbox_loop(self) -> None:
        interval = max(self._poll_interval, 5.0)
        while not self._stop_event.is_set():
            try:
                await self._sync_inbox()
            except Exception as exc:
                logger.error("Inbox sync error: %s", exc, exc_info=True)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def _sync_inbox(self) -> None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(SenderAccount.normalized_login)
                .where(SenderAccount.platform == "instagram")
                .where(SenderAccount.provider == "bridgit")
                .where(SenderAccount.status == "ok")
                .where(SenderAccount.deleted_at.is_(None))
                .order_by(SenderAccount.id.asc())
            )
            logins = list(result.scalars().all())
        for login in logins:
            if self._stop_event.is_set():
                return
            try:
                await self._sync_account_inbox(login)
            except BridgitAPIError as exc:
                logger.warning("Bridgit inbox API error for account=%s: %s", login, exc)
            except Exception as exc:
                logger.error("Inbox account sync error for account=%s: %s", login, exc, exc_info=True)

    async def _sync_account_inbox(self, login: str) -> None:
        normalized_login = login.strip().lstrip("@").lower()
        payload = await self._client.get_direct_web_inbox(normalized_login)
        raw_hash = payload.get("hash")
        inbox_hash = str(raw_hash) if isinstance(raw_hash, (str, int)) else ""
        if inbox_hash and self._inbox_hashes.get(normalized_login) == inbox_hash:
            return
        threads = extract_inbox_threads(payload)
        saved_count = 0
        for inbox_thread in threads:
            raw_thread_id = inbox_thread.get("thread_id") or inbox_thread.get("id")
            if not isinstance(raw_thread_id, (str, int)) or isinstance(raw_thread_id, bool):
                continue
            thread_id = str(raw_thread_id)
            cursor = inbox_thread_cursor(inbox_thread)
            cache_key = (normalized_login, thread_id)
            if cursor is not None and self._thread_cursors.get(cache_key) == cursor:
                continue
            thread_payload = await self._client.get_direct_web_thread(normalized_login, thread_id)
            thread = extract_thread(thread_payload)
            if thread is not None:
                events = thread_incoming_events(thread, normalized_login)
                for event in events:
                    await process_inbound_event(self._session_factory, event, self._settings)
                    saved_count += 1
            if cursor is not None:
                self._thread_cursors[cache_key] = cursor
        if inbox_hash:
            self._inbox_hashes[normalized_login] = inbox_hash
        if saved_count:
            logger.info("Bridgit inbox synced: account=%s new_events=%s", normalized_login, saved_count)

    async def _stats_loop(self) -> None:
        interval = max(self._poll_interval * 2, MIN_STATS_INTERVAL_S)
        while not self._stop_event.is_set():
            try:
                await self._sync_delivery_stats()
            except BridgitAPIError as exc:
                logger.warning("Bridgit stats API error: %s", exc)
            except Exception as exc:
                logger.error("Stats loop error: %s", exc, exc_info=True)

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def _sync_delivery_stats(self) -> None:
        threshold = datetime.now(timezone.utc) - timedelta(hours=STATS_WINDOW_HOURS)
        async with self._session_factory() as session:
            stmt = (
                select(CreatorMessage.id)
                .where(CreatorMessage.external_message_id.like(f"{QUEUED_PREFIX}%"))
                .where(CreatorMessage.channel_type == "instagram")
                .where(CreatorMessage.created_at >= threshold)
                .limit(1)
            )
            result = await session.execute(stmt)
            if result.first() is None:
                return
        stats = await self._client.get_direct_stats(
            start=int(threshold.timestamp()),
            end=int(datetime.now(timezone.utc).timestamp()),
        )
        success_index = self._index_log(stats.get("success_log"))
        error_index = self._index_log(stats.get("error_log"))
        if not success_index and not error_index:
            return

        async with self._session_factory() as session:
            async with session.begin():
                stmt = (
                    select(CreatorMessage)
                    .options(selectinload(CreatorMessage.account))
                    .where(CreatorMessage.external_message_id.like(f"{QUEUED_PREFIX}%"))
                    .where(CreatorMessage.channel_type == "instagram")
                    .where(CreatorMessage.created_at >= threshold)
                )
                result = await session.execute(stmt)
                messages = list(result.scalars().all())

                for message in messages:
                    username = self._message_username(message)
                    if not username:
                        continue
                    queued_ts = self._queued_timestamp(message.external_message_id)
                    if queued_ts is None:
                        continue
                    min_actiontime = queued_ts - 60
                    error_event = self._match_event(
                        error_index.get(username), min_actiontime
                    )
                    if error_event is not None:
                        message.external_message_id = (
                            f"{FAILED_PREFIX}{self._log_status(error_event['entry'])}"
                        )
                        message.delivery_status = "failed"
                        continue
                    success_event = self._match_event(
                        success_index.get(username), min_actiontime
                    )
                    if success_event is not None:
                        message.external_message_id = (
                            f"{SENT_PREFIX}{success_event['actiontime']}"
                        )
                        message.delivery_status = "sent"

    def _message_username(self, message: CreatorMessage) -> str | None:
        channel_target = (message.channel_target or "").replace("@", "").strip().lower()
        if channel_target:
            return channel_target
        account = message.account
        if account is not None and account.username:
            return account.username.replace("@", "").strip().lower()
        return None

    def _queued_timestamp(self, external_message_id: str | None) -> int | None:
        if not external_message_id or not external_message_id.startswith(QUEUED_PREFIX):
            return None
        parts = external_message_id.split(":")
        if len(parts) < 4:
            return None
        try:
            return int(parts[-1])
        except (TypeError, ValueError):
            return None

    def _match_event(
        self, events: list[dict[str, Any]] | None, min_actiontime: int
    ) -> dict[str, Any] | None:
        if not events:
            return None
        matched = [
            event
            for event in events
            if event.get("actiontime") is not None
            and event["actiontime"] >= min_actiontime
        ]
        if not matched:
            return None
        return max(matched, key=lambda event: event["actiontime"])

    def _index_log(self, entries: Any) -> dict[str, list[dict[str, Any]]]:
        index: dict[str, list[dict[str, Any]]] = {}
        if not isinstance(entries, list):
            return index
        for entry in entries:
            username = self._log_username(entry)
            if not username:
                continue
            index.setdefault(username, []).append(
                {"actiontime": self._log_actiontime(entry), "entry": entry}
            )
        return index

    def _log_username(self, entry: Any) -> str | None:
        if isinstance(entry, dict):
            for key in USERNAME_KEYS:
                value = entry.get(key)
                if value:
                    return str(value).replace("@", "").strip().lower()
            return None
        if isinstance(entry, str):
            return entry.replace("@", "").strip().lower()
        return None

    def _log_status(self, entry: Any) -> str:
        if isinstance(entry, dict):
            for key in STATUS_KEYS:
                value = entry.get(key)
                if value:
                    return str(value)[:200]
        return str(entry)[:200]

    def _log_actiontime(self, entry: Any) -> int | None:
        if isinstance(entry, dict):
            for key in ACTIONTIME_KEYS:
                value = entry.get(key)
                if value is None:
                    continue
                try:
                    return int(float(value))
                except (TypeError, ValueError):
                    continue
        return None


async def main() -> None:
    settings = load_settings()
    db = Database(settings.db_url)
    await db.init_db()
    worker = BridgitOutreachWorker(
        session_factory=db.async_session,
        settings=settings,
    )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda: asyncio.create_task(worker.stop()))
        except (NotImplementedError, RuntimeError):
            pass

    try:
        await worker.start()
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
