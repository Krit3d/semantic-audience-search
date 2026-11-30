from pathlib import Path

import pytest

from src.api.services.telegram_pool_safety import TelegramPoolSafety


def _pool(tmp_path: Path, clock, **kwargs):
    async def sleep(seconds: float) -> None:
        clock[0] += seconds

    return TelegramPoolSafety(
        tmp_path / "pool.sqlite3",
        clock=lambda: clock[0],
        sleep=sleep,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_pool_resolve_budget_is_shared_and_persistent(tmp_path: Path) -> None:
    clock = [1000.0]
    pool = _pool(tmp_path, clock, resolve_hourly_limit=2)
    await pool.reserve("one.session", "resolve")
    await pool.reserve("two.session", "resolve")
    await pool.reserve("three.session", "resolve")
    assert clock[0] == 4600.0
    assert pool.snapshot()["resolve_requests_1h"] == 1

    restored = _pool(tmp_path, clock, resolve_hourly_limit=1)
    await restored.reserve("four.session", "resolve")
    assert clock[0] == 8200.0


@pytest.mark.asyncio
async def test_two_distinct_floodwaits_open_only_resolve_circuit(tmp_path: Path) -> None:
    clock = [1000.0]
    pool = _pool(tmp_path, clock)
    first = pool.record_flood_wait("one.session", "resolve", 100.0)
    assert first["circuit_opened"] is False
    second = pool.record_flood_wait("two.session", "resolve", 100.0)
    assert second["circuit_opened"] is True
    assert second["resolve_not_before"] == 2800.0

    await pool.reserve("three.session", "history")
    assert clock[0] == 1000.0
    await pool.reserve("three.session", "resolve")
    assert clock[0] == 2800.0
    assert pool.snapshot()["resolve_circuit_open"] is False


@pytest.mark.asyncio
async def test_same_session_twice_does_not_open_pool_circuit(tmp_path: Path) -> None:
    clock = [1000.0]
    pool = _pool(tmp_path, clock)
    pool.record_flood_wait("one.session", "resolve", 100.0)
    result = pool.record_flood_wait("one.session", "resolve", 100.0)
    assert result["circuit_opened"] is False
    assert pool.snapshot()["resolve_circuit_open"] is False


@pytest.mark.asyncio
async def test_circuit_state_survives_restart(tmp_path: Path) -> None:
    clock = [1000.0]
    pool = _pool(tmp_path, clock)
    pool.record_flood_wait("one.session", "resolve", 100.0)
    pool.record_flood_wait("two.session", "resolve", 100.0)
    restored = _pool(tmp_path, clock)
    assert restored.snapshot()["resolve_circuit_open"] is True
    await restored.reserve("three.session", "resolve")
    assert clock[0] == 2800.0


def test_concurrent_reservations_never_exceed_pool_budget(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    clock = [1000.0]
    pool = _pool(tmp_path, clock, resolve_hourly_limit=30)
    with ThreadPoolExecutor(max_workers=10) as executor:
        delays = list(executor.map(
            lambda index: pool._reserve_or_delay(f"worker-{index}.session", "resolve"),
            range(40),
        ))
    assert sum(delay == 0 for delay in delays) == 30
    assert sum(delay == 3600.0 for delay in delays) == 10
    assert pool.snapshot()["resolve_requests_1h"] == 30
