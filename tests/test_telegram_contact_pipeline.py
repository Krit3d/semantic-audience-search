import importlib.util
import json
from pathlib import Path

import pytest
from telethon.tl.types import User

from src.api.services.contact_resolver import ContactResolver
from src.api.services.telegram_contact_metadata import (
    TELEGRAM_VERIFIED_KEY,
    get_verified_telegram_contacts,
    make_profile_verified_contact,
    metadata_envelope,
)
from src.api.services.telegram_contact_store import TelegramContactStore
from scripts.apply_telegram_contact_pipeline import grouped_updates
from scripts.initialize_telegram_contact_pipeline import import_legacy
from scripts.validate_telegram_contacts import _inspect


def test_repeated_legacy_import_does_not_requeue_strong_contact(tmp_path: Path) -> None:
    import csv

    path = tmp_path / "legacy.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "account_id", "telegram_id", "username", "best_score", "roles",
            "evidence_json", "resolved_with_session",
        ])
        writer.writeheader()
        writer.writerow({
            "account_id": 10, "telegram_id": 20, "username": "direct_user",
            "best_score": 50, "roles": "direct",
            "evidence_json": json.dumps([{"channel_id": None, "score": 50}]),
            "resolved_with_session": "legacy.session",
        })

    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.upsert_account(10, "author", True, [{"handle": "direct_user", "source": "instagram_biography"}])
    store.upsert_contact({
        "account_id": 10, "telegram_id": 20, "username": "direct_user", "best_score": 90,
        "roles": "direct", "evidence_json": json.dumps([{"channel_id": None, "score": 90}]),
        "discovered_by": "new.session",
    })
    store.mark_account_status(10, "completed")

    first = import_legacy(store, [str(path)], [])
    second = import_legacy(store, [str(path)], [])
    assert first["direct_requeued"] == 0
    assert second["direct_requeued"] == 0
    assert store.contact_best_score(10, 20) == 90
    assert store.claim_account("next.session") is None


def _direct_contact():
    return make_profile_verified_contact(
        telegram_id=20, username="direct_user", role="direct", session_count=2,
        evidence=[{"source_type": "instagram_biography", "score": 90, "role": "direct"}],
    )


def test_direct_role_is_strict_and_has_telegram_priority() -> None:
    metadata = {TELEGRAM_VERIFIED_KEY: metadata_envelope([_direct_contact()])}
    contacts = get_verified_telegram_contacts(metadata)
    assert len(contacts) == 1 and contacts[0]["role"] == "direct"
    resolution = ContactResolver.resolve(metadata, "author")
    assert resolution.channel_type == "telegram"
    assert resolution.channel_target == "@direct_user"


def test_sqlite_two_session_result_builds_verified_update(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.upsert_account(10, "author", True, [])
    contact = {
        "account_id": 10, "telegram_id": 20, "username": "direct_user", "best_score": 90,
        "roles": "direct", "evidence_json": json.dumps([{
            "source_type": "instagram_biography", "score": 90, "role": "direct",
        }]), "discovered_by": "one.session",
    }
    store.upsert_contact(contact)
    store.complete_validation(contact, "one.session", "session_profile_verified", "user", "ok")
    store.complete_validation(contact, "two.session", "session_profile_verified", "user", "ok")

    updates = grouped_updates(store)
    assert updates[10]["verified"][0]["role"] == "direct"
    store.mark_applied([10])
    assert store.ready_validations() == []


class FakeSafety:
    def __init__(self):
        self.methods = []

    async def call(self, operation, *args, method=None, **kwargs):
        self.methods.append(method)
        return await operation(*args, **kwargs)


class FakeClient:
    def __init__(self, user):
        self.user = user
        self.full_calls = 0

    async def get_entity(self, username):
        return self.user

    async def __call__(self, request):
        self.full_calls += 1
        raise AssertionError("GetFullUserRequest must not be called")


@pytest.mark.asyncio
async def test_validation_uses_only_independent_profile_resolve() -> None:
    client = FakeClient(User(id=20, first_name="direct", username="direct_user", access_hash=200))
    safety = FakeSafety()
    candidate = {"telegram_id": "20", "username": "direct_user"}
    status, entity_type, reason = await _inspect(client, safety, candidate)
    assert status == "session_profile_verified"
    assert safety.methods == ["resolve"]
    assert client.full_calls == 0


@pytest.mark.asyncio
async def test_validation_uses_same_session_cache_instead_of_resolving(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.cache_session_entity("one.session", "direct_user", "user", 20, "direct_user", 200)
    client = FakeClient(None)
    safety = FakeSafety()
    candidate = {"telegram_id": "20", "username": "direct_user"}

    status, _, _ = await _inspect(
        client, safety, candidate, store=store, session_name="one.session",
    )

    assert status == "session_profile_verified"
    assert safety.methods == []
