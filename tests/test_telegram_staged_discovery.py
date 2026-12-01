from types import SimpleNamespace

import pytest
from telethon.tl.types import Channel, PeerUser, User

from src.api.services.telegram_channel_discovery import TelegramSeed
from src.api.services.telegram_contact_store import TelegramContactStore
from src.api.services.telegram_staged_discovery import StagedTelegramChannelDiscovery


def _channel(channel_id: int = 10) -> Channel:
    return Channel(
        id=channel_id, title="Author channel", photo=None, date=None,
        broadcast=True, username="author_channel", access_hash=1000,
    )


def _user(user_id: int = 20, username: str = "author_contact") -> User:
    return User(id=user_id, first_name=username, username=username, access_hash=user_id * 100)


class FakeClient:
    def __init__(self, channel: Channel, contact: User, full: SimpleNamespace, pinned=None, history=()) -> None:
        self.channel = channel
        self.contact = contact
        self.full = full
        self.pinned = pinned
        self.history = history
        self.full_calls = 0
        self.pinned_calls = 0
        self.history_calls = 0
        self.resolve_calls = 0

    async def get_entity(self, handle: str):
        self.resolve_calls += 1
        return self.entities[handle]

    @property
    def entities(self):
        return {"author_channel": self.channel, "author_contact": self.contact, "direct_contact": self.contact}

    async def __call__(self, request):
        self.full_calls += 1
        return self.full

    async def get_messages(self, entity, ids=None, **kwargs):
        self.pinned_calls += 1
        return self.pinned

    def iter_messages(self, entity, limit):
        self.history_calls += 1

        async def iterator():
            for message in self.history:
                yield message
        return iterator()


def _full(about: str, pinned_msg_id=None):
    channel = _channel()
    return SimpleNamespace(
        full_chat=SimpleNamespace(about=about, pinned_msg_id=pinned_msg_id, linked_chat_id=None),
        chats=[channel],
    )


@pytest.mark.asyncio
async def test_direct_instagram_user_is_strong_and_skips_channels() -> None:
    client = FakeClient(_channel(), _user(), _full("По рекламе @author_contact"))
    discovery = StagedTelegramChannelDiscovery(client, delay_s=0)
    results = await discovery.discover([TelegramSeed("direct_contact", "instagram_biography")])
    assert results[0].best_score == 90
    assert results[0].roles == ["direct"]
    assert results[0].profile_verified is True
    assert client.resolve_calls == 1
    assert client.full_calls == 0
    assert client.history_calls == 0


@pytest.mark.asyncio
async def test_strong_about_skips_pinned_and_history() -> None:
    client = FakeClient(
        _channel(), _user(), _full("По рекламе @author_contact", 5),
        pinned=SimpleNamespace(id=5, message="@author_contact"),
    )
    discovery = StagedTelegramChannelDiscovery(client, delay_s=0)
    results = await discovery.discover([TelegramSeed("author_channel", "metadata:telegram_channels")])
    assert results[0].best_score == 90
    assert client.pinned_calls == 0
    assert client.history_calls == 0


@pytest.mark.asyncio
async def test_pinned_is_fallback_and_skips_history_when_strong() -> None:
    client = FakeClient(
        _channel(), _user(), _full("", 5),
        pinned=SimpleNamespace(id=5, message="По рекламе @author_contact"),
    )
    discovery = StagedTelegramChannelDiscovery(client, delay_s=0)
    results = await discovery.discover([TelegramSeed("author_channel", "metadata:telegram_channels")])
    assert results[0].best_score == 90
    assert client.pinned_calls == 1
    assert client.history_calls == 0


@pytest.mark.asyncio
async def test_history_remains_fallback_for_signed_author() -> None:
    contact = _user()
    sender_calls = 0

    async def get_sender():
        nonlocal sender_calls
        sender_calls += 1
        return contact

    messages = [
        SimpleNamespace(
            id=7 + offset, message="Signed", post_author="Author",
            from_id=PeerUser(20), get_sender=get_sender,
        )
        for offset in range(3)
    ]
    client = FakeClient(_channel(), contact, _full(""), history=messages)
    discovery = StagedTelegramChannelDiscovery(client, delay_s=0)
    results = await discovery.discover([TelegramSeed("author_channel", "metadata:telegram_channels")])
    assert results[0].best_score == 95
    assert results[0].evidences[0].source_type == "signed_author"
    assert results[0].profile_verified is True
    assert len(results[0].evidences) == 1
    assert sender_calls == 1
    assert client.history_calls == 1


@pytest.mark.asyncio
async def test_unusable_signed_author_does_not_stop_history_fallback() -> None:
    contacts = [_user(21, ""), _user(20, "author_contact")]
    sender_calls = 0

    def message(offset: int):
        async def get_sender():
            nonlocal sender_calls
            sender_calls += 1
            return contacts[offset]

        return SimpleNamespace(
            id=7 + offset, message="Signed", post_author="Author",
            from_id=PeerUser(contacts[offset].id), get_sender=get_sender,
        )

    client = FakeClient(_channel(), contacts[1], _full(""), history=[message(0), message(1)])
    discovery = StagedTelegramChannelDiscovery(client, delay_s=0)
    results = await discovery.discover([TelegramSeed("author_channel", "metadata:telegram_channels")])
    usable = [item for item in results if item.username]
    assert len(usable) == 1 and usable[0].telegram_id == 20
    assert sender_calls == 2


@pytest.mark.asyncio
async def test_persistent_channel_cache_survives_process_restart(tmp_path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    client = FakeClient(_channel(), _user(), _full("По рекламе @author_contact"))
    seed = TelegramSeed("author_channel", "metadata:telegram_channels")
    first = StagedTelegramChannelDiscovery(client, delay_s=0, store=store)
    first_results = await first.discover([seed])
    assert first_results[0].profile_verified is True
    assert client.full_calls == 1

    second = StagedTelegramChannelDiscovery(client, delay_s=0, store=store)
    results = await second.discover([seed])
    assert results[0].telegram_id == 20
    assert results[0].profile_verified is False
    assert client.full_calls == 1
    assert client.resolve_calls == 2


@pytest.mark.asyncio
async def test_saved_channel_description_is_used_before_full_channel(tmp_path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.put_description("author_channel", 10, "По рекламе @author_contact")
    client = FakeClient(_channel(), _user(), _full(""))
    discovery = StagedTelegramChannelDiscovery(client, delay_s=0, store=store)
    results = await discovery.discover([TelegramSeed("author_channel", "metadata:telegram_channels")])
    assert results[0].best_score == 90
    assert client.full_calls == 0
    assert client.history_calls == 0


@pytest.mark.asyncio
async def test_same_session_never_resolves_same_profile_after_restart(tmp_path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    client = FakeClient(_channel(), _user(), _full(""))
    seed = TelegramSeed("direct_contact", "instagram_biography")

    first = StagedTelegramChannelDiscovery(client, delay_s=0, store=store, session_name="one.session")
    await first.discover([seed])
    second = StagedTelegramChannelDiscovery(client, delay_s=0, store=store, session_name="one.session")
    await second.discover([seed])

    assert client.resolve_calls == 1


@pytest.mark.asyncio
async def test_session_channel_cache_restores_hash_without_cross_session_reuse(tmp_path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    client = FakeClient(_channel(), _user(), _full(""))

    first = StagedTelegramChannelDiscovery(client, delay_s=0, store=store, session_name="one.session")
    await first._resolve("author_channel")
    restored = StagedTelegramChannelDiscovery(client, delay_s=0, store=store, session_name="one.session")
    entity = await restored._resolve("author_channel")
    other = StagedTelegramChannelDiscovery(client, delay_s=0, store=store, session_name="two.session")
    await other._resolve("author_channel")

    assert isinstance(entity, Channel) and entity.access_hash == 1000
    assert client.resolve_calls == 2


@pytest.mark.asyncio
async def test_negative_session_resolution_survives_restart(tmp_path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.cache_session_entity("one.session", "missing", "invalid", None, None, None)
    client = FakeClient(_channel(), _user(), _full(""))
    discovery = StagedTelegramChannelDiscovery(client, delay_s=0, store=store, session_name="one.session")

    assert await discovery._resolve("missing") is None
    assert client.resolve_calls == 0
