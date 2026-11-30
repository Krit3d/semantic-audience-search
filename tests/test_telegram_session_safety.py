import json
from pathlib import Path

import pytest
from telethon.errors import FloodWaitError, RPCError

from src.api.services.telegram_session_safety import (
    TelegramSessionBusy,
    TelegramSessionCooldown,
    TelegramSessionDisabled,
    TelegramSessionSafety,
)


def _safety(tmp_path: Path, clock, **kwargs):
    async def sleep(seconds: float) -> None:
        clock[0] += seconds

    return TelegramSessionSafety(
        tmp_path / "account.session",
        clock=lambda: clock[0],
        sleep=sleep,
        random_value=lambda: 0,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_limits_and_cooldowns_survive_restart(tmp_path: Path) -> None:
    clock = [1000.0]
    safety = _safety(tmp_path, clock, hourly_limit=2)
    await safety.before_request()
    await safety.before_request()
    assert clock[0] == 1008.0
    await safety.before_request()
    assert clock[0] == 3600.0
    state = json.loads(safety.state_path.read_text(encoding="utf-8"))
    assert state["hour_requests"] == 1

    restored = _safety(tmp_path, clock, hourly_limit=2)
    await restored.before_request()
    assert clock[0] == 3608.0


@pytest.mark.asyncio
async def test_expensive_methods_have_independent_persistent_budgets(tmp_path: Path) -> None:
    clock = [1000.0]
    safety = _safety(tmp_path, clock)

    await safety.before_request("full_channel")
    await safety.before_request("full_channel")
    assert clock[0] == 1120.0
    await safety.before_request("resolve")
    assert clock[0] == 1128.0

    state = json.loads(safety.state_path.read_text(encoding="utf-8"))
    assert state["method_requests"]["full_channel"]["hour_requests"] == 2
    assert state["method_requests"]["resolve"]["hour_requests"] == 1
    assert state["last_request_method"] == "resolve"


@pytest.mark.asyncio
async def test_flood_wait_is_never_retried_immediately_and_tightens_pace(tmp_path: Path) -> None:
    clock = [1000.0]
    safety = _safety(tmp_path, clock)

    async def limited() -> None:
        raise FloodWaitError(None, capture=12)

    with pytest.raises(TelegramSessionCooldown) as caught:
        await safety.call(limited, method="full_channel")
    assert caught.value.retry_after_s >= 42
    state = json.loads(safety.state_path.read_text(encoding="utf-8"))
    assert state["last_flood_wait_s"] == 12
    assert state["last_flood_wait_method"] == "full_channel"
    assert state["last_flood_wait_at"] == clock[0]
    assert state["floodwait_count"] == 1
    assert state["pace_multiplier"] == 2
    assert state["method_requests"]["full_channel"]["not_before"] > clock[0]

    with pytest.raises(TelegramSessionCooldown):
        await safety.call(limited, method="full_channel")
    state = json.loads(safety.state_path.read_text(encoding="utf-8"))
    assert state["floodwait_count"] == 2
    assert state["pace_multiplier"] == 4


@pytest.mark.asyncio
async def test_repeated_rpc_error_records_method_and_error_type(tmp_path: Path) -> None:
    clock = [1000.0]
    safety = _safety(tmp_path, clock)

    class TemporaryRPCError(RPCError):
        pass

    async def broken() -> None:
        raise TemporaryRPCError(None, "temporary")

    for _ in range(2):
        with pytest.raises(TemporaryRPCError):
            await safety.call(broken, method="resolve")
    with pytest.raises(TelegramSessionCooldown):
        await safety.call(broken, method="resolve")

    state = json.loads(safety.state_path.read_text(encoding="utf-8"))
    assert state["last_error"] == "TemporaryRPCError"
    assert state["last_error_method"] == "resolve"
    assert state["consecutive_errors"] == 3


@pytest.mark.asyncio
async def test_fatal_session_error_disables_future_calls(tmp_path: Path) -> None:
    clock = [1000.0]
    safety = _safety(tmp_path, clock)

    class SessionRevokedError(Exception):
        pass

    async def revoked() -> None:
        raise SessionRevokedError()

    with pytest.raises(TelegramSessionDisabled):
        await safety.call(revoked)
    with pytest.raises(TelegramSessionDisabled):
        await safety.before_request()


def test_session_has_exclusive_process_ownership(tmp_path: Path) -> None:
    first = TelegramSessionSafety(tmp_path / "account.session")
    second = TelegramSessionSafety(tmp_path / "account.session")
    first.acquire()
    try:
        with pytest.raises(TelegramSessionBusy):
            second.acquire()
    finally:
        first.close()
        second.close()
