from types import SimpleNamespace

import pytest
from telethon.tl.types import Channel, User

from src.api.services.telegram_channel_discovery import TelegramChannelDiscovery, TelegramSeed


def _channel(channel_id: int = 10) -> Channel:
    return Channel(
        id=channel_id,
        title="Author channel",
        photo=None,
        date=None,
        broadcast=True,
        username="author_channel",
        access_hash=1000,
    )


def _user(user_id: int, username: str) -> User:
    return User(id=user_id, first_name=username, username=username, access_hash=user_id * 100)


class FakeClient:
    def __init__(self, entities: dict[str, object], full: SimpleNamespace) -> None:
        self.entities = entities
        self.full = full
        self.full_calls = 0
        self.participant_calls = 0
        self.history_calls = 0

    async def get_entity(self, handle: str) -> object:
        return self.entities[handle]

    async def __call__(self, request: object) -> SimpleNamespace:
        self.full_calls += 1
        return self.full

    def iter_messages(self, entity: object, limit: int):
        self.history_calls += 1

        async def iterator():
            if False:
                yield None
        return iterator()

    async def get_participants(self, entity: object, filter: object):
        self.participant_calls += 1

        async def iterator():
            if False:
                yield None
        return iterator()


@pytest.mark.asyncio
async def test_contact_from_channel_about_has_strong_evidence() -> None:
    channel = _channel()
    contact = _user(20, "author_contact")
    full = SimpleNamespace(
        full_chat=SimpleNamespace(about="По рекламе и для связи @author_contact", pinned_msg_id=None, linked_chat_id=None),
        chats=[channel],
    )
    client = FakeClient({"author_channel": channel, "author_contact": contact}, full)
    discovery = TelegramChannelDiscovery(client, delay_s=0)

    results = await discovery.discover([TelegramSeed("author_channel", "metadata:telegram_channels")])

    assert len(results) == 1
    assert results[0].telegram_id == 20
    assert results[0].username == "author_contact"
    assert results[0].best_score == 90
    assert results[0].roles == ["manager"]
    assert results[0].evidences[0].source_type == "channel_about"
    assert client.participant_calls == 0


@pytest.mark.asyncio
async def test_full_channel_crawl_is_cached_across_authors() -> None:
    channel = _channel()
    contact = _user(20, "author_contact")
    full = SimpleNamespace(
        full_chat=SimpleNamespace(about="По рекламе @author_contact", pinned_msg_id=None, linked_chat_id=None),
        chats=[channel],
    )
    client = FakeClient({"author_channel": channel, "author_contact": contact}, full)
    discovery = TelegramChannelDiscovery(client, delay_s=0)
    seed = TelegramSeed("author_channel", "metadata:telegram_channels")

    first = await discovery.discover([seed])
    second = await discovery.discover([seed])

    assert [item.telegram_id for item in first] == [20]
    assert [item.telegram_id for item in second] == [20]
    assert client.full_calls == 1
    assert client.history_calls == 1
    assert client.participant_calls == 0


class FakeDiscussionClient(FakeClient):
    def __init__(self, entities: dict[str, object], full: SimpleNamespace, admin: User, random_user: User) -> None:
        super().__init__(entities, full)
        self.admin = admin
        self.random_user = random_user

    async def get_participants(self, entity: object, filter: object):
        self.participant_calls += 1
        return [self.admin] if getattr(entity, "id", None) == 30 else []

    def iter_messages(self, entity: object, limit: int):
        self.history_calls += 1

        async def iterator():
            if getattr(entity, "id", None) == 30:
                yield SimpleNamespace(id=1, sender_id=999, message="мой личный @random_user", post_author=None, from_id=None)
                yield SimpleNamespace(id=2, sender_id=40, message="По рекламе @manager_user", post_author=None, from_id=None)
        return iterator()


def _discussion_fixture():
    channel = _channel()
    discussion = Channel(id=30, title="Discussion", photo=None, date=None, megagroup=True, access_hash=3000)
    admin = _user(40, "manager_user")
    random_user = _user(999, "random_user")
    full = SimpleNamespace(
        full_chat=SimpleNamespace(about="", pinned_msg_id=None, linked_chat_id=30),
        chats=[channel, discussion],
    )
    client = FakeDiscussionClient(
        {"author_channel": channel, "manager_user": admin, "random_user": random_user},
        full,
        admin,
        random_user,
    )
    return client


@pytest.mark.asyncio
async def test_random_discussion_member_is_not_an_author_contact() -> None:
    client = _discussion_fixture()
    discovery = TelegramChannelDiscovery(
        client,
        delay_s=0,
        include_admins=True,
        include_discussions=True,
    )

    results = await discovery.discover([TelegramSeed("author_channel", "metadata:telegram_channels")])

    assert [item.telegram_id for item in results] == [40]
    evidence_types = {item.source_type for item in results[0].evidences}
    assert evidence_types == {"discussion_admin", "discussion_admin_post"}
    assert results[0].best_score == 85


@pytest.mark.asyncio
async def test_discussions_and_admins_are_opt_in() -> None:
    client = _discussion_fixture()
    discovery = TelegramChannelDiscovery(client, delay_s=0)

    results = await discovery.discover([TelegramSeed("author_channel", "metadata:telegram_channels")])

    assert results == []
    assert client.participant_calls == 0
    assert client.history_calls == 1
