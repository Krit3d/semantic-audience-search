import argparse
from pathlib import Path

import pytest
from telethon.errors import FloodWaitError

from scripts.run_telegram_contact_worker import _build_safety
from src.api.services.telegram_adaptive_safety import AdaptiveTelegramSessionSafety
from src.api.services.telegram_pool_safety import TelegramPoolSafety
from src.api.services.telegram_rolling_safety import RollingTelegramSessionSafety
from src.api.services.telegram_session_safety import TelegramSessionCooldown


def _args(tmp_path: Path, adaptive: bool) -> argparse.Namespace:
    return argparse.Namespace(
        adaptive_safety=adaptive,
        store=str(tmp_path / "pipeline.sqlite3"),
        pool_safety_store=str(tmp_path / "pool.sqlite3"),
        pool_resolve_hourly_limit=30,
        adaptive_min_interval=300.0,
        adaptive_total_hourly_limit=10,
        adaptive_total_daily_limit=200,
        adaptive_resolve_hourly_limit=4,
        adaptive_resolve_daily_limit=80,
        min_interval=8.0,
        hourly_limit=60,
        daily_limit=600,
        no_smooth_daily=False,
    )


def test_worker_factory_is_legacy_unless_explicitly_enabled(tmp_path: Path) -> None:
    legacy = _build_safety(tmp_path / "legacy.session", _args(tmp_path, False))
    adaptive = _build_safety(tmp_path / "adaptive.session", _args(tmp_path, True))
    assert type(legacy) is RollingTelegramSessionSafety
    assert isinstance(adaptive, AdaptiveTelegramSessionSafety)
    assert adaptive.pool_safety is not None


@pytest.mark.asyncio
async def test_two_adaptive_sessions_open_shared_circuit(tmp_path: Path) -> None:
    clock = [1000.0]

    async def sleep(seconds: float) -> None:
        clock[0] += seconds

    pool = TelegramPoolSafety(
        tmp_path / "pool.sqlite3",
        clock=lambda: clock[0],
        sleep=sleep,
    )

    def safety(name: str) -> AdaptiveTelegramSessionSafety:
        return AdaptiveTelegramSessionSafety(
            tmp_path / name,
            pool_safety=pool,
            clock=lambda: clock[0],
            sleep=sleep,
            random_value=lambda: 0,
        )

    async def limited() -> None:
        raise FloodWaitError(None, capture=12)

    with pytest.raises(TelegramSessionCooldown):
        await safety("one.session").call(limited, method="resolve")
    assert pool.snapshot()["resolve_circuit_open"] is False
    with pytest.raises(TelegramSessionCooldown):
        await safety("two.session").call(limited, method="resolve")
    assert pool.snapshot()["resolve_circuit_open"] is True
    assert pool.snapshot()["resolve_not_before"] == 2800.0


def test_fresh_discovery_is_first_validation_without_same_session_resolve(tmp_path: Path) -> None:
    from scripts.run_telegram_contact_worker import _persist_discovered_contact
    from src.api.services.telegram_channel_discovery import DiscoveredTelegramContact, DiscoveryEvidence
    from src.api.services.telegram_contact_store import TelegramContactStore

    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.upsert_account(10, "author", True, [])
    contact = DiscoveredTelegramContact(
        telegram_id=20,
        access_hash=2000,
        username="author_contact",
        evidences=[DiscoveryEvidence("instagram_biography", 90, "direct")],
        profile_verified=True,
    )
    assert _persist_discovered_contact(store, 10, contact, "one.session") is True
    assert store.claim_validation("one.session") is None
    second = store.claim_validation("two.session")
    assert second is not None and second["telegram_id"] == 20
    rows = store.ready_validations()
    assert rows == []
    store.complete_validation(second, "two.session", "session_profile_verified", "user", "ok")
    ready = store.ready_validations()
    assert len(ready) == 2
    assert {row["session_name"] for row in ready} == {"one.session", "two.session"}


def test_cached_profile_does_not_suppress_real_first_validation(tmp_path: Path) -> None:
    from scripts.run_telegram_contact_worker import _persist_discovered_contact
    from src.api.services.telegram_channel_discovery import DiscoveredTelegramContact, DiscoveryEvidence
    from src.api.services.telegram_contact_store import TelegramContactStore

    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.upsert_account(10, "author", True, [])
    contact = DiscoveredTelegramContact(
        telegram_id=20,
        access_hash=None,
        username="author_contact",
        evidences=[DiscoveryEvidence("channel_about", 90, "manager")],
        profile_verified=False,
    )
    assert _persist_discovered_contact(store, 10, contact, "one.session") is False
    assert store.claim_validation("one.session") is not None
