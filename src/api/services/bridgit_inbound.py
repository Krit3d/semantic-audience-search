import ipaddress
import logging
import math
import socket
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.api.services.communication_domain import (
    CommunicationServiceError,
    add_activity,
    create_channel,
    ensure_active_thread,
    ensure_legacy_thread,
    get_or_create_thread,
    has_working_sender,
    lock_user,
)
from src.api.services.crm_helpers import detect_media_type
from src.config.config import MEDIA_DIR, Settings
from src.db.database import Database, with_retry_on_deadlock
from src.db.models import Account, ChannelIdentity, CreatorMessage, Deal, SenderAccount
from src.utils.url_security import is_allowed_destination

logger = logging.getLogger(__name__)
MAX_WEBHOOK_MEDIA = 20 * 1024 * 1024


async def _save_webhook_media(
    remote_url: str, filename: str, settings: Settings
) -> tuple[str | None, str | None, str | None]:
    try:
        parsed = urlsplit(remote_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            return (None, None, None)
        if not is_allowed_destination(remote_url, getattr(settings, "webhook_media_allowed_hosts", [])):
            return (None, None, None)
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
            return (None, None, None)
    except (ValueError, OSError):
        return (None, None, None)
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
            async with client.stream("GET", remote_url) as resp:
                if resp.status_code != 200:
                    return (None, None, None)
                length = resp.headers.get("content-length")
                if length and int(length) > MAX_WEBHOOK_MEDIA:
                    return (None, None, None)
                chunks = []
                size = 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_WEBHOOK_MEDIA:
                        return (None, None, None)
                    chunks.append(chunk)
                content = b"".join(chunks)
                content_type = resp.headers.get("content-type")
    except Exception:
        return (None, None, None)
    extension = Path(filename).suffix.lower()
    media_type = detect_media_type(extension)
    if content_type:
        if content_type.startswith("image/"):
            media_type = "image"
        elif content_type.startswith("video/"):
            media_type = "video"
    if settings.media_bridge_url:
        if not is_allowed_destination(
            settings.media_bridge_url, getattr(settings, "media_bridge_allowed_hosts", [])
        ):
            return (None, None, None)
        headers = {}
        if settings.media_bridge_secret:
            headers["X-Bridge-Secret"] = settings.media_bridge_secret
        files = {"file": (filename, content, content_type)}
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    f"{settings.media_bridge_url.rstrip('/')}/upload",
                    headers=headers,
                    files=files,
                )
            resp.raise_for_status()
            data = resp.json()
            return (data["url"], data["name"], data["type"])
        except Exception:
            return (None, None, None)
    unique_name = f"{uuid.uuid4().hex}_{filename}"
    destination = MEDIA_DIR / unique_name
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    return (f"/media/{unique_name}", filename, media_type)


def _normalize_inbound_payload(payload: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(payload)
    for key in ("data", "message"):
        nested = normalized.get(key)
        if isinstance(nested, dict):
            normalized.update(nested)
    return normalized


def _clean_instagram_login(value: Any) -> str:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return ""
    return str(value).lstrip("@").strip().lower()


def _message_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _message_created_at(payload: dict[str, Any]) -> datetime | None:
    value = payload.get("timestamp") or payload.get("created_at") or payload.get("actiontime")
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, str)):
        try:
            timestamp = float(value)
        except (TypeError, ValueError):
            timestamp = None
        if timestamp is not None:
            if not math.isfinite(timestamp):
                return None
            while timestamp > 100_000_000_000:
                timestamp /= 1000
            try:
                return datetime.fromtimestamp(timestamp, tz=timezone.utc)
            except (OverflowError, OSError, ValueError):
                return None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return None


@with_retry_on_deadlock()
async def process_inbound_event(
    db: Database | async_sessionmaker[AsyncSession],
    payload: dict[str, Any],
    settings: Settings,
    *,
    allow_outgoing: bool = False,
) -> None:
    session_factory = getattr(db, "async_session", db)
    payload = _normalize_inbound_payload(payload)
    raw_handle = (
        payload.get("sender")
        or payload.get("handle")
        or payload.get("username")
        or payload.get("from")
        or payload.get("author")
        or payload.get("login")
    )
    handle_clean = _clean_instagram_login(raw_handle)
    raw_receiver = (
        payload.get("account_login")
        or payload.get("recipient")
        or payload.get("receiver")
        or payload.get("to")
    )
    if raw_receiver is None and any(
        payload.get(key) is not None for key in ("sender", "handle", "username", "from", "author")
    ):
        raw_receiver = payload.get("login")
    receiver_clean = _clean_instagram_login(raw_receiver)
    reply_text = _message_text(
        payload.get("text") or payload.get("message") or payload.get("content")
    )
    external_message_id = (
        payload.get("id")
        or payload.get("message_id")
        or payload.get("external_id")
    )
    if isinstance(external_message_id, (dict, list)):
        return
    status = str(payload.get("status") or "").lower()
    if status in ("sent", "delivered", "failed"):
        if not external_message_id:
            return
        ext_id_str = str(external_message_id)
        async with session_factory() as session:
            if status == "failed":
                await session.execute(
                    update(CreatorMessage)
                    .where(CreatorMessage.external_message_id == ext_id_str)
                    .values(external_message_id=f"FAILED:{ext_id_str}", delivery_status="failed")
                )
            else:
                await session.execute(
                    update(CreatorMessage)
                    .where(CreatorMessage.external_message_id == ext_id_str)
                    .values(is_read=True, delivery_status="sent")
                )
            await session.commit()
        return
    direction = str(payload.get("direction") or "").lower()
    outgoing = direction in {"out", "outgoing", "outbound"}
    if outgoing and not allow_outgoing:
        return
    if not handle_clean or not external_message_id:
        return
    message_created_at = _message_created_at(payload) or datetime.now(timezone.utc)
    media_url = None
    media_name = None
    media_type = None
    remote_url = None
    filename = None
    for key in (
        "attachments",
        "attachment",
        "media_url",
        "mediaUrl",
        "image_url",
        "video_url",
        "media",
    ):
        val = payload.get(key)
        if not val:
            continue
        if isinstance(val, list):
            for item in val:
                if isinstance(item, dict):
                    cand = (
                        item.get("url")
                        or item.get("media_url")
                        or item.get("mediaUrl")
                        or item.get("src")
                    )
                    if cand:
                        remote_url = str(cand)
                        filename = str(
                            item.get("name")
                            or item.get("filename")
                            or Path(remote_url).name
                        )
                        break
                elif isinstance(item, str):
                    remote_url = item
                    filename = Path(item).name
                    break
        elif isinstance(val, dict):
            cand = (
                val.get("url")
                or val.get("media_url")
                or val.get("mediaUrl")
                or val.get("src")
            )
            if cand:
                remote_url = str(cand)
                filename = str(
                    val.get("name")
                    or val.get("filename")
                    or Path(remote_url).name
                )
        else:
            remote_url = str(val)
            filename = Path(remote_url).name
        if remote_url:
            break
    if reply_text is None and remote_url is None:
        return
    if remote_url:
        filename = str(payload.get("media_name") or filename or "file")
        media_url, media_name, media_type = await _save_webhook_media(
            remote_url, filename, settings
        )
        if media_url is None:
            logger.warning("Instagram attachment could not be saved")
            if reply_text is None:
                reply_text = "[Вложение не удалось загрузить]"
    async with session_factory() as session:
        account_result = await session.execute(
            select(Account)
            .where(
                or_(
                    func.lower(Account.username) == handle_clean,
                    func.lower(Account.username) == f"@{handle_clean}",
                )
            )
            .limit(1)
        )
        account = account_result.scalar_one_or_none()
        if account is None:
            logger.warning("Inbound webhook: account %s not found", handle_clean)
            return
        sender: SenderAccount | None = None
        if receiver_clean:
            sender = await session.scalar(
                select(SenderAccount)
                .where(
                    SenderAccount.platform == "instagram",
                    SenderAccount.normalized_login == receiver_clean,
                    SenderAccount.deleted_at.is_(None),
                )
                .limit(1),
            )
            if sender is None:
                logger.warning("Inbound webhook: sender account %s not found", receiver_clean)
                return
            user_id = sender.user_id
        else:
            user_ids = list((await session.execute(
                select(CreatorMessage.user_id)
                .where(CreatorMessage.account_id == account.id)
                .distinct()
                .limit(2),
            )).scalars().all())
            if len(user_ids) != 1:
                logger.warning(
                    "Inbound webhook: ambiguous author account_id=%s; recipient login is required",
                    account.id,
                )
                return
            user_id = user_ids[0]
        await lock_user(session, user_id)
        duplicate_stmt = (
            select(CreatorMessage.id)
            .where(
                CreatorMessage.user_id == user_id,
                CreatorMessage.channel_type == "instagram",
                CreatorMessage.external_message_id == str(external_message_id),
            )
            .limit(1)
        )
        if (await session.execute(duplicate_stmt)).scalar_one_or_none() is not None:
            return
        if outgoing and reply_text is not None:
            duplicate_content_stmt = (
                select(CreatorMessage)
                .where(
                    CreatorMessage.user_id == user_id,
                    CreatorMessage.account_id == account.id,
                    CreatorMessage.channel_type == "instagram",
                    CreatorMessage.sender_type == "user",
                    CreatorMessage.text == reply_text,
                    CreatorMessage.created_at >= message_created_at - timedelta(minutes=15),
                    CreatorMessage.created_at <= message_created_at + timedelta(minutes=15),
                )
                .order_by(CreatorMessage.created_at.desc())
                .limit(1)
            )
            sender_matches = []
            if sender is not None and sender.id is not None:
                sender_matches.append(CreatorMessage.sender_account_id == sender.id)
            if sender is not None and sender.legacy_account_id is not None:
                sender_matches.append(
                    CreatorMessage.sender_instagram_account_id == sender.legacy_account_id
                )
            if sender_matches:
                duplicate_content_stmt = duplicate_content_stmt.where(or_(*sender_matches))
            existing_message = (
                await session.execute(duplicate_content_stmt)
            ).scalar_one_or_none()
            if existing_message is not None:
                existing_message.external_message_id = str(external_message_id)
                existing_message.delivery_status = "sent"
                existing_message.is_read = True
                await session.commit()
                return
        deal = await session.scalar(
            select(Deal)
            .where(
                Deal.account_id == account.id,
                Deal.user_id == user_id,
                Deal.stage.in_([1, 2, 3, 4, 5, 6]),
            )
            .order_by(Deal.updated_at.desc())
            .limit(1),
        )
        channel: ChannelIdentity | None = None
        thread = None
        if sender is not None:
            channel = await session.scalar(
                select(ChannelIdentity)
                .where(
                    ChannelIdentity.user_id == user_id,
                    ChannelIdentity.sender_account_id == sender.id,
                    ChannelIdentity.author_account_id == account.id,
                    ChannelIdentity.platform == "instagram",
                    ChannelIdentity.deleted_at.is_(None),
                    ChannelIdentity.status != "replaced",
                )
                .order_by(ChannelIdentity.updated_at.desc(), ChannelIdentity.id.desc())
                .limit(1),
            )
            if channel is not None:
                thread = await get_or_create_thread(session, channel, deal)
            elif sender.status == "ok":
                channel, thread = await create_channel(
                    session,
                    user_id=user_id,
                    author_account_id=account.id,
                    sender=sender,
                    deal=deal,
                )
        else:
            thread = await ensure_legacy_thread(
                session,
                user_id=user_id,
                author_account_id=account.id,
                deal=deal,
            )
            if thread is not None:
                channel = await session.get(ChannelIdentity, thread.channel_identity_id)
                sender = await session.get(SenderAccount, channel.sender_account_id) if channel is not None else None
            elif await has_working_sender(session, user_id, "instagram"):
                try:
                    channel, thread, sender = await ensure_active_thread(
                        session,
                        user_id=user_id,
                        author_account=account,
                        deal=deal,
                        platform="instagram",
                    )
                except CommunicationServiceError:
                    channel = None
                    thread = None
                    sender = None
        message = CreatorMessage(
            user_id=user_id,
            account_id=account.id,
            deal_id=deal.id if deal is not None else None,
            sender_type="user" if outgoing else "creator",
            channel_type="instagram",
            channel_target=f"@{handle_clean}",
            external_message_id=str(external_message_id),
            text=reply_text,
            is_read=outgoing,
            thread_id=thread.id if thread is not None else None,
            sender_account_id=sender.id if sender is not None else None,
            sender_instagram_account_id=sender.legacy_account_id if sender is not None else None,
            delivery_status="sent",
            media_url=media_url,
            media_name=media_name,
            media_type=media_type,
            created_at=message_created_at,
        )
        session.add(message)
        await session.flush()
        if deal is not None:
            deal.last_contact_at = message.created_at
            if deal.stage == 1 and not outgoing:
                deal.stage = 2
            if deal.communication_state == "no_channel" and channel is not None and channel.status == "active":
                deal.communication_state = "active"
            deal.updated_at = datetime.now(timezone.utc)
            await add_activity(
                session,
                event_key=f"message:{message.id}",
                deal=deal,
                event_type="message",
                thread=thread,
                channel=channel,
                message=message,
                created_at=message.created_at,
            )
        await session.commit()
        logger.info(
            "Inbound Instagram message saved: user_id=%s account_id=%s message_id=%s",
            user_id,
            account.id,
            message.id,
        )
