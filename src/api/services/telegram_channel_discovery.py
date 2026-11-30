import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from telethon import TelegramClient, utils
from telethon.errors import FloodWaitError, RPCError, UsernameInvalidError, UsernameNotOccupiedError
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.types import Channel, ChannelParticipantsAdmins, PeerUser, User

from src.api.services.telegram_entity_classifier import TelegramEntityKind, classify_telethon_entity
from src.api.services.telegram_session_safety import TelegramSessionSafety
from src.parser.creators.core.contacts import extract_telegram_contacts, is_valid_telegram_handle
from src.parser.creators.core.contacts.context_scorer import ContactRole, score_context

logger = logging.getLogger("telegram_channel_discovery")


@dataclass(slots=True, frozen=True)
class TelegramSeed:
    handle: str
    source: str


@dataclass(slots=True, frozen=True)
class DiscoveryEvidence:
    source_type: str
    score: int
    role: str
    context: str = ""
    channel_id: int | None = None
    channel_username: str | None = None
    message_id: int | None = None

    @property
    def message_url(self) -> str | None:
        if self.channel_username and self.message_id:
            return f"https://t.me/{self.channel_username}/{self.message_id}"
        return None


@dataclass(slots=True)
class DiscoveredTelegramContact:
    telegram_id: int
    access_hash: int | None
    username: str | None
    evidences: list[DiscoveryEvidence] = field(default_factory=list)
    # True only when this session freshly resolved the same User profile.
    # Cached/replayed entities must still undergo a real validation request.
    profile_verified: bool = False

    @property
    def best_score(self) -> int:
        return max((item.score for item in self.evidences), default=0)

    @property
    def roles(self) -> list[str]:
        return sorted({item.role for item in self.evidences})


@dataclass(slots=True)
class _Candidate:
    entity: User
    evidences: list[DiscoveryEvidence] = field(default_factory=list)


@dataclass(slots=True, frozen=True)
class _TextSource:
    text: str
    source_type: str
    score: int
    message_id: int | None = None
    allow_channel_follow: bool = False


class TelegramChannelDiscovery:
    """Read-only discovery across public channel data and linked discussions."""

    def __init__(
        self,
        client: TelegramClient,
        *,
        post_limit: int = 30,
        discussion_post_limit: int = 20,
        max_channels: int = 5,
        max_depth: int = 1,
        delay_s: float = 0.35,
        max_flood_wait_s: int = 60,
        safety: TelegramSessionSafety | None = None,
        include_admins: bool = False,
        include_discussions: bool = False,
    ) -> None:
        self.client = client
        self.post_limit = post_limit
        self.discussion_post_limit = discussion_post_limit
        self.max_channels = max_channels
        self.max_depth = max_depth
        self.delay_s = delay_s
        self.max_flood_wait_s = max_flood_wait_s
        self.safety = safety
        self.include_admins = include_admins
        self.include_discussions = include_discussions
        self._entity_cache: dict[str, Any | None] = {}
        self._fresh_user_ids: set[int] = set()
        # Reuse expensive channel results across all authors handled by this
        # process. Entity-only caching did not prevent repeated full crawls.
        self._channel_cache: dict[int, tuple[list[_Candidate], list[tuple[str, str]]]] = {}

    async def _call(self, operation: Any, *args: Any, method: str, **kwargs: Any) -> Any:
        if self.safety is not None:
            return await self.safety.call(operation, *args, method=method, **kwargs)
        return await operation(*args, **kwargs)

    async def discover(self, seeds: list[TelegramSeed]) -> list[DiscoveredTelegramContact]:
        candidates: dict[int, _Candidate] = {}
        queue: list[tuple[str, int, str]] = []
        queued: set[str] = set()
        for seed in seeds:
            handle = seed.handle.strip().lstrip("@").lower()
            if not is_valid_telegram_handle(handle) or handle.startswith("+") or "joinchat" in handle:
                continue
            entity = await self._resolve(handle)
            if isinstance(entity, User):
                self._add_user(candidates, entity, DiscoveryEvidence(seed.source, 50, "unknown", handle))
            elif isinstance(entity, Channel) and entity.broadcast and handle not in queued:
                queue.append((handle, 0, seed.source))
                queued.add(handle)

        channels_processed = 0
        while queue and channels_processed < self.max_channels:
            handle, depth, _origin = queue.pop(0)
            channel = await self._resolve(handle)
            if not isinstance(channel, Channel) or not channel.broadcast:
                continue
            channels_processed += 1
            try:
                cached = self._channel_cache.get(int(channel.id))
                if cached is None:
                    local_candidates: dict[int, _Candidate] = {}
                    local_queue: list[tuple[str, int, str]] = []
                    await self._crawl_channel(channel, local_candidates, local_queue, set(), 0)
                    cached = (
                        list(local_candidates.values()),
                        [(item_handle, item_origin) for item_handle, _item_depth, item_origin in local_queue],
                    )
                    self._channel_cache[int(channel.id)] = cached
                self._merge_candidates(candidates, cached[0])
                if depth < self.max_depth:
                    for followed_handle, followed_origin in cached[1]:
                        if followed_handle not in queued:
                            queue.append((followed_handle, depth + 1, followed_origin))
                            queued.add(followed_handle)
            except (RPCError, TypeError, ValueError) as error:
                logger.exception("Cannot inspect channel %s: %s", handle, type(error).__name__)
            await asyncio.sleep(self.delay_s)
        return self._results(candidates)

    async def _resolve(self, handle: str) -> Any | None:
        key = handle.lower()
        if key in self._entity_cache:
            return self._entity_cache[key]
        try:
            entity = await self._call(self.client.get_entity, key, method="resolve")
            if isinstance(entity, User):
                self._fresh_user_ids.add(int(entity.id))
        except (UsernameNotOccupiedError, UsernameInvalidError, ValueError):
            entity = None
        self._entity_cache[key] = entity
        await asyncio.sleep(self.delay_s)
        return entity

    def _iter_messages(self, entity: Any, *, limit: int) -> Any:
        if self.safety is not None:
            return self.safety.iter_messages(self.client, entity, limit=limit, method="history")
        return self.client.iter_messages(entity, limit=limit)

    async def _crawl_channel(
        self,
        channel: Channel,
        candidates: dict[int, _Candidate],
        queue: list[tuple[str, int, str]],
        queued: set[str],
        depth: int,
    ) -> None:
        full = await self._call(
            self.client,
            GetFullChannelRequest(utils.get_input_channel(channel)),
            method="full_channel",
        )
        full_chat = full.full_chat
        about = getattr(full_chat, "about", None) or ""
        if about:
            await self._process_text(
                _TextSource(about, "channel_about", 90, allow_channel_follow=True),
                channel, candidates, queue, queued, depth,
            )

        pinned_id = getattr(full_chat, "pinned_msg_id", None)
        if pinned_id:
            pinned = await self._call(
                self.client.get_messages, channel, ids=pinned_id, method="pinned_message",
            )
            if pinned is not None and getattr(pinned, "message", None):
                await self._process_text(
                    _TextSource(pinned.message, "pinned_message", 90, pinned.id, True),
                    channel, candidates, queue, queued, depth,
                )

        if self.include_admins:
            admins = await self._get_admins(channel)
            for admin in admins:
                self._add_user(candidates, admin, self._evidence(
                    "channel_admin", 75, "manager", channel, context="Public channel administrator",
                ))

        async for message in self._iter_messages(channel, limit=self.post_limit):
            text = getattr(message, "message", None) or ""
            if text:
                await self._process_text(
                    _TextSource(text, "channel_post", 65, message.id), channel, candidates, queue, queued, depth,
                )
            if getattr(message, "post_author", None) and isinstance(getattr(message, "from_id", None), PeerUser):
                sender = await self._call(message.get_sender, method="resolve")
                if isinstance(sender, User):
                    self._fresh_user_ids.add(int(sender.id))
                    self._add_user(candidates, sender, self._evidence(
                        "signed_author", 95, "personal", channel, message.id, "Signed channel post",
                    ))

        if self.include_discussions:
            linked_chat_id = getattr(full_chat, "linked_chat_id", None)
            linked_chat = next((item for item in full.chats if item.id == linked_chat_id), None)
            if linked_chat is not None:
                await self._crawl_linked_discussion(channel, linked_chat, candidates)

    async def _crawl_linked_discussion(
        self,
        channel: Channel,
        linked_chat: Any,
        candidates: dict[int, _Candidate],
    ) -> None:
        admins = await self._get_admins(linked_chat)
        admin_ids = {int(admin.id) for admin in admins}
        for admin in admins:
            self._add_user(candidates, admin, self._evidence(
                "discussion_admin", 70, "manager", channel, context="Administrator of linked discussion",
            ))
        if not admin_ids:
            return
        async for message in self._iter_messages(linked_chat, limit=self.discussion_post_limit):
            if message.sender_id not in admin_ids or not getattr(message, "message", None):
                continue
            await self._process_admin_text(message.message, channel, message.id, candidates)

    async def _get_admins(self, entity: Any) -> list[User]:
        result: list[User] = []
        try:
            participants = await self._call(
                lambda: self.client.get_participants(entity, filter=ChannelParticipantsAdmins()),
                method="participants",
            )
            if hasattr(participants, "__aiter__"):
                async for participant in participants:
                    if isinstance(participant, User) and not participant.bot and not participant.deleted:
                        result.append(participant)
            else:
                for participant in participants:
                    if isinstance(participant, User) and not participant.bot and not participant.deleted:
                        result.append(participant)
        except RPCError as error:
            logger.info("Administrators unavailable for entity %s: %s", getattr(entity, "id", None), type(error).__name__)
        return result

    async def _process_admin_text(
        self,
        text: str,
        channel: Channel,
        message_id: int,
        candidates: dict[int, _Candidate],
    ) -> None:
        for extracted in extract_telegram_contacts(text):
            entity = await self._resolve(extracted.handle)
            if isinstance(entity, User):
                self._add_user(candidates, entity, self._evidence(
                    "discussion_admin_post", 85, self._role(text), channel, message_id, text,
                ))

    async def _process_text(
        self,
        source: _TextSource,
        channel: Channel,
        candidates: dict[int, _Candidate],
        queue: list[tuple[str, int, str]],
        queued: set[str],
        depth: int,
    ) -> None:
        for extracted in extract_telegram_contacts(source.text):
            handle = extracted.handle.lower()
            entity = await self._resolve(handle)
            if isinstance(entity, User):
                self._add_user(candidates, entity, self._evidence(
                    source.source_type, source.score, self._role(source.text), channel, source.message_id, source.text,
                ))
            elif (
                source.allow_channel_follow
                and depth < self.max_depth
                and isinstance(entity, Channel)
                and entity.broadcast
                and handle not in queued
            ):
                queue.append((handle, depth + 1, source.source_type))
                queued.add(handle)

    @staticmethod
    def _role(text: str) -> str:
        role = score_context(text)
        if role is ContactRole.COMMERCIAL:
            return "manager"
        if role is ContactRole.PERSONAL:
            return "personal"
        return "unknown"

    @staticmethod
    def _evidence(
        source_type: str,
        score: int,
        role: str,
        channel: Channel,
        message_id: int | None = None,
        context: str = "",
    ) -> DiscoveryEvidence:
        return DiscoveryEvidence(
            source_type=source_type,
            score=score,
            role=role,
            context=context[:500],
            channel_id=int(channel.id),
            channel_username=channel.username.lower() if channel.username else None,
            message_id=message_id,
        )

    def _add_user(self, candidates: dict[int, _Candidate], user: User, evidence: DiscoveryEvidence) -> None:
        if isinstance(user.access_hash, int):
            self._fresh_user_ids.add(int(user.id))
        classification = classify_telethon_entity(user)
        if classification.kind is not TelegramEntityKind.USER or classification.telegram_id is None:
            return
        candidate = candidates.setdefault(classification.telegram_id, _Candidate(user))
        if evidence not in candidate.evidences:
            candidate.evidences.append(evidence)

    @staticmethod
    def _merge_candidates(target: dict[int, _Candidate], cached: list[_Candidate]) -> None:
        for source in cached:
            candidate = target.setdefault(source.entity.id, _Candidate(source.entity))
            for evidence in source.evidences:
                if evidence not in candidate.evidences:
                    candidate.evidences.append(evidence)

    def _profile_verified(self, candidate: _Candidate) -> bool:
        entity = candidate.entity
        if int(entity.id) not in self._fresh_user_ids or not isinstance(entity.access_hash, int):
            return False
        username = (entity.username or "").lower()
        if not is_valid_telegram_handle(username):
            return False
        if classify_telethon_entity(entity).kind is not TelegramEntityKind.USER:
            return False
        return not any(bool(getattr(entity, flag, False)) for flag in ("restricted", "scam", "fake", "deleted", "bot"))

    def _results(self, candidates: dict[int, _Candidate]) -> list[DiscoveredTelegramContact]:
        results = [
            DiscoveredTelegramContact(
                telegram_id=telegram_id,
                access_hash=candidate.entity.access_hash,
                username=candidate.entity.username.lower() if candidate.entity.username else None,
                evidences=sorted(candidate.evidences, key=lambda item: item.score, reverse=True),
                profile_verified=self._profile_verified(candidate),
            )
            for telegram_id, candidate in candidates.items()
        ]
        return sorted(results, key=lambda item: item.best_score, reverse=True)
