"""Request-efficient Telegram contact discovery with persistent public caching."""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict
from typing import Any

from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.types import Channel, PeerUser, User
from telethon import utils

from src.api.services.telegram_channel_discovery import (
    DiscoveryEvidence,
    TelegramChannelDiscovery,
    TelegramSeed,
    _Candidate,
    _TextSource,
)
from src.api.services.telegram_contact_store import TelegramContactStore
from src.api.services.telegram_entity_cache import cache_session_entity, entity_from_cache
from src.parser.creators.core.contacts import is_valid_telegram_handle


class StagedTelegramChannelDiscovery(TelegramChannelDiscovery):
    """Stop after the first strong evidence tier instead of crawling everything."""

    def __init__(
        self, *args: Any,
        store: TelegramContactStore | None = None,
        session_name: str | None = None,
        cache_ttl_seconds: float = 7 * 86400,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.store = store
        self.session_name = session_name
        self.cache_ttl_seconds = cache_ttl_seconds

    @staticmethod
    def _strong(candidates: dict[int, _Candidate]) -> bool:
        return any(
            is_valid_telegram_handle(candidate.entity.username or "")
            and any(
                evidence.score >= 85 and evidence.role in {"personal", "manager", "direct"}
                for evidence in candidate.evidences
            )
            for candidate in candidates.values()
        )

    async def _resolve(self, handle: str) -> Any | None:
        key = handle.lower()
        if key not in self._entity_cache and self.store is not None and self.session_name:
            cached = self.store.cached_session_entity(self.session_name, key)
            if cached is not None:
                self._entity_cache[key] = entity_from_cache(cached)
        if key not in self._entity_cache and self.store is not None:
            cached = self.store.cached_entity(key, max_age_seconds=self.cache_ttl_seconds)
            if cached is not None:
                if cached["kind"] == "invalid":
                    self._entity_cache[key] = None
                elif cached["kind"] == "user" and cached["telegram_id"] is not None:
                    self._entity_cache[key] = User(
                        id=int(cached["telegram_id"]), first_name=cached["username"] or key,
                        username=cached["username"] or key, access_hash=None,
                    )
        entity = await super()._resolve(handle)
        if self.store is not None:
            if entity is None:
                self.store.cache_entity(key, "invalid", None, None)
            elif isinstance(entity, User):
                self.store.cache_entity(key, "user", int(entity.id), entity.username.lower() if entity.username else key)
            if self.session_name:
                cache_session_entity(self.store, self.session_name, key, entity)
        return entity

    @staticmethod
    def _serialize(candidates: dict[int, _Candidate], follows: list[tuple[str, str]]) -> dict[str, Any]:
        return {
            "candidates": [
                {
                    "telegram_id": telegram_id,
                    "username": candidate.entity.username,
                    "evidences": [asdict(evidence) for evidence in candidate.evidences],
                }
                for telegram_id, candidate in candidates.items()
            ],
            "follows": follows,
        }

    @staticmethod
    def _deserialize(payload: dict[str, Any]) -> tuple[list[_Candidate], list[tuple[str, str]]]:
        candidates = []
        for item in payload.get("candidates", []):
            username = item.get("username")
            user = User(
                id=int(item["telegram_id"]), first_name=username or "contact",
                username=username, access_hash=None,
            )
            evidences = [DiscoveryEvidence(**evidence) for evidence in item.get("evidences", [])]
            candidates.append(_Candidate(user, evidences))
        follows = [(str(handle), str(origin)) for handle, origin in payload.get("follows", [])]
        return candidates, follows

    def _persistent_channel(self, handle: str) -> tuple[list[_Candidate], list[tuple[str, str]]] | None:
        if self.store is None:
            return None
        payload = self.store.cached_channel(handle, max_age_seconds=self.cache_ttl_seconds)
        return self._deserialize(payload) if payload is not None else None

    def _save_channel(
        self, handle: str, channel: Channel,
        candidates: dict[int, _Candidate], follows: list[tuple[str, str]],
    ) -> None:
        if self.store is not None:
            self.store.cache_channel(handle, int(channel.id), self._serialize(candidates, follows))

    async def _from_description(
        self, handle: str, candidates: dict[int, _Candidate],
        queue: list[tuple[str, int, str]], queued: set[str], depth: int,
    ) -> bool:
        if self.store is None:
            return False
        cached = self.store.description(handle)
        if (
            cached is None or self.cache_ttl_seconds <= 0
            or time.time() - float(cached["updated_at"]) > self.cache_ttl_seconds
        ):
            return False
        channel = Channel(
            id=int(cached["channel_id"]), title=handle, photo=None, date=None,
            broadcast=True, username=handle, access_hash=None,
        )
        local: dict[int, _Candidate] = {}
        local_queue: list[tuple[str, int, str]] = []
        await self._process_text(
            _TextSource(cached["description"], "channel_about", 90, allow_channel_follow=True),
            channel, local, local_queue, queued, depth,
        )
        self._merge_candidates(candidates, list(local.values()))
        for followed_handle, followed_origin in local_queue:
            if followed_handle not in queued:
                queue.append((followed_handle, depth + 1, followed_origin))
                queued.add(followed_handle)
        if self._strong(local):
            self._save_channel(handle, channel, local, [(item[0], item[2]) for item in local_queue])
            return True
        return False

    async def discover(self, seeds: list[TelegramSeed]) -> list[Any]:
        candidates: dict[int, _Candidate] = {}
        queue: list[tuple[str, int, str]] = []
        queued: set[str] = set()
        normalized_seeds = []
        seen_seeds = set()
        for seed in seeds:
            handle = seed.handle.strip().lstrip("@").lower()
            if (
                not is_valid_telegram_handle(handle) or handle.startswith("+")
                or "joinchat" in handle or handle in seen_seeds
            ):
                continue
            seen_seeds.add(handle)
            normalized_seeds.append(TelegramSeed(handle, seed.source))

        for seed in normalized_seeds:
            handle = seed.handle
            cached = self._persistent_channel(handle)
            if cached is not None:
                self._merge_candidates(candidates, cached[0])
                if depth_allows(self.max_depth, 0):
                    for followed_handle, followed_origin in cached[1]:
                        if followed_handle not in queued:
                            queue.append((followed_handle, 1, followed_origin))
                            queued.add(followed_handle)
                continue
            if await self._from_description(handle, candidates, queue, queued, 0):
                continue
            entity = await self._resolve(handle)
            if isinstance(entity, User):
                self._add_user(candidates, entity, DiscoveryEvidence(seed.source, 90, "direct", handle))
            elif isinstance(entity, Channel) and entity.broadcast and handle not in queued:
                queue.append((handle, 0, seed.source))
                queued.add(handle)
            if self._strong(candidates):
                break

        channels_processed = 0
        while queue and channels_processed < self.max_channels and not self._strong(candidates):
            handle, depth, _origin = queue.pop(0)
            cached = self._persistent_channel(handle)
            if cached is None:
                channel = await self._resolve(handle)
                if not isinstance(channel, Channel) or not channel.broadcast:
                    continue
                cached = self._channel_cache.get(int(channel.id))
                if cached is None:
                    local_candidates: dict[int, _Candidate] = {}
                    local_queue: list[tuple[str, int, str]] = []
                    await self._crawl_channel_staged(channel, local_candidates, local_queue, set(), depth)
                    follows = [(item[0], item[2]) for item in local_queue]
                    cached = (list(local_candidates.values()), follows)
                    self._channel_cache[int(channel.id)] = cached
                    self._save_channel(handle, channel, local_candidates, follows)
                channels_processed += 1
            self._merge_candidates(candidates, cached[0])
            if self._strong(candidates):
                break
            if depth < self.max_depth:
                for followed_handle, followed_origin in cached[1]:
                    if followed_handle not in queued:
                        queue.append((followed_handle, depth + 1, followed_origin))
                        queued.add(followed_handle)
            await asyncio.sleep(self.delay_s)
        return self._results(candidates)

    async def _crawl_channel_staged(
        self, channel: Channel, candidates: dict[int, _Candidate],
        queue: list[tuple[str, int, str]], queued: set[str], depth: int,
    ) -> None:
        full = await self._call(
            self.client, GetFullChannelRequest(utils.get_input_channel(channel)),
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
        if pinned_id and not self._strong(candidates):
            pinned = await self._call(
                self.client.get_messages, channel, ids=pinned_id, method="pinned_message",
            )
            if pinned is not None and getattr(pinned, "message", None):
                await self._process_text(
                    _TextSource(pinned.message, "pinned_message", 90, pinned.id, True),
                    channel, candidates, queue, queued, depth,
                )

        if self.include_admins and not self._strong(candidates):
            admins = await self._get_admins(channel)
            for admin in admins:
                self._add_user(candidates, admin, self._evidence(
                    "channel_admin", 75, "manager", channel, context="Public channel administrator",
                ))

        if not self._strong(candidates):
            async for message in self._iter_messages(channel, limit=self.post_limit):
                text = getattr(message, "message", None) or ""
                if text:
                    await self._process_text(
                        _TextSource(text, "channel_post", 65, message.id), channel, candidates, queue, queued, depth,
                    )
                    if self._strong(candidates):
                        break
                if getattr(message, "post_author", None) and isinstance(getattr(message, "from_id", None), PeerUser):
                    sender = await self._call(message.get_sender, method="resolve")
                    if isinstance(sender, User):
                        self._fresh_user_ids.add(int(sender.id))
                        self._add_user(candidates, sender, self._evidence(
                            "signed_author", 95, "personal", channel, message.id, "Signed channel post",
                        ))
                        # One usable strong signed author is sufficient; do not
                        # resolve additional senders for the remaining posts.
                        if self._strong(candidates):
                            break

        if self.include_discussions and not self._strong(candidates):
            linked_chat_id = getattr(full_chat, "linked_chat_id", None)
            linked_chat = next((item for item in full.chats if item.id == linked_chat_id), None)
            if linked_chat is not None:
                await self._crawl_linked_discussion(channel, linked_chat, candidates)


def depth_allows(max_depth: int, depth: int) -> bool:
    return depth < max_depth
