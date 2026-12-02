from pathlib import Path
from typing import Any

import pytest
from telethon.tl.types import InputPeerUser, User

from src.api.services.telegram_contact_store import TelegramContactStore
from src.workers.telegram_outreach_worker import _verified_input_peer


CONTACT = {"telegram_id": "20", "username": "direct_user"}


class FakeSafety:
    def __init__(self) -> None:
        self.methods: list[str | None] = []

    async def call(self, operation: Any, *args: Any, method: str | None = None, **kwargs: Any) -> Any:
        self.methods.append(method)
        return await operation(*args, **kwargs)


class FakeClient:
    def __init__(self, user: User | None) -> None:
        self.user = user
        self.resolve_calls: list[str] = []

    async def get_entity(self, username: str) -> User:
        self.resolve_calls.append(username)
        if self.user is None:
            raise AssertionError("A cached peer must not trigger another resolve")
        return self.user


def _user(access_hash: int = 200) -> User:
    return User(
        id=20,
        first_name="Author",
        username="direct_user",
        access_hash=access_hash,
    )


@pytest.mark.asyncio
async def test_outreach_reuses_cached_input_peer_without_resolve(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.cache_session_entity(
        "sender.session", "direct_user", "user", 20, "direct_user", 200,
    )
    client = FakeClient(None)
    safety = FakeSafety()

    peer = await _verified_input_peer(client, safety, store, "sender.session", CONTACT)

    assert isinstance(peer, InputPeerUser)
    assert peer.user_id == 20
    assert peer.access_hash == 200
    assert client.resolve_calls == []
    assert safety.methods == []


@pytest.mark.asyncio
async def test_outreach_resolves_only_once_across_repeated_sends(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    client = FakeClient(_user())
    safety = FakeSafety()

    first = await _verified_input_peer(client, safety, store, "sender.session", CONTACT)
    second = await _verified_input_peer(client, safety, store, "sender.session", CONTACT)

    assert first == second
    assert client.resolve_calls == ["direct_user"]
    assert safety.methods == ["resolve"]


@pytest.mark.asyncio
async def test_outreach_never_shares_access_hash_between_sessions(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.cache_session_entity(
        "first.session", "direct_user", "user", 20, "direct_user", 200,
    )
    client = FakeClient(_user(access_hash=900))
    safety = FakeSafety()

    first = await _verified_input_peer(client, FakeSafety(), store, "first.session", CONTACT)
    second = await _verified_input_peer(client, safety, store, "second.session", CONTACT)

    assert first.access_hash == 200
    assert second.access_hash == 900
    assert client.resolve_calls == ["direct_user"]


@pytest.mark.asyncio
async def test_outreach_rejects_cached_id_mismatch_without_resolve(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.cache_session_entity(
        "sender.session", "direct_user", "user", 999, "direct_user", 200,
    )
    client = FakeClient(None)

    with pytest.raises(ValueError, match="user id"):
        await _verified_input_peer(client, FakeSafety(), store, "sender.session", CONTACT)

    assert client.resolve_calls == []


@pytest.mark.asyncio
async def test_outreach_rejects_cached_peer_without_access_hash(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.cache_session_entity(
        "sender.session", "direct_user", "user", 20, "direct_user", None,
    )
    client = FakeClient(None)

    with pytest.raises(ValueError, match="access hash"):
        await _verified_input_peer(client, FakeSafety(), store, "sender.session", CONTACT)

    assert client.resolve_calls == []
