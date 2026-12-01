import json
from pathlib import Path

import pytest
from telethon.errors import FloodWaitError

from src.api.services.telegram_adaptive_safety import AdaptiveTelegramSessionSafety
from src.api.services.telegram_session_safety import TelegramSessionCooldown


def _safety(tmp_path: Path, clock, **kwargs):
    async def sleep(seconds: float) -> None:
        clock[0] += seconds

    return AdaptiveTelegramSessionSafety(
        tmp_path / "account.session",
        clock=lambda: clock[0],
        sleep=sleep,
        random_value=lambda: 0,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_legacy_pace_migrates_only_to_last_limited_method(tmp_path: Path) -> None:
    clock = [1000.0]
    state_path = tmp_path / "account.safety.json"
    state_path.write_text(json.dumps({
        "pace_multiplier": 4.0,
        "last_flood_wait_method": "resolve",
        "not_before": 5000.0,
    }), encoding="utf-8")
    safety = _safety(tmp_path, clock)
    assert safety._pace_multiplier("resolve") == 4.0
    assert safety._pace_multiplier("history") == 1.0
    assert safety._state["not_before"] == 5000.0

    await safety.before_request("history")
    assert clock[0] == 5000.0
    await safety.before_request("history")
    assert clock[0] == 5300.0


@pytest.mark.asyncio
async def test_resolve_floodwait_does_not_tighten_history_pace(tmp_path: Path) -> None:
    clock = [1000.0]
    safety = _safety(tmp_path, clock)

    async def limited() -> None:
        raise FloodWaitError(None, capture=12)

    with pytest.raises(TelegramSessionCooldown):
        await safety.call(limited, method="resolve")
    state = json.loads(safety.state_path.read_text(encoding="utf-8"))
    assert state.get("pace_multiplier", 1.0) == 1.0
    assert state["method_requests"]["resolve"]["pace_multiplier"] == 2.0
    assert state["method_requests"]["resolve"]["hourly_ceiling"] == 2
    assert state["method_requests"]["resolve"]["daily_ceiling"] == 40
    assert "pace_multiplier" not in state["method_requests"].get("history", {})
    assert state["adaptive_hourly_limit"] == 8
    assert state["adaptive_daily_limit"] == 160
    assert state["method_requests"]["resolve"]["floodwait_count"] == 1


def test_total_daily_ceiling_is_absolute_and_method_daily_cap_is_independent(tmp_path: Path) -> None:
    clock = [100000.0]
    safety = _safety(tmp_path, clock)
    safety._state["request_events"] = [clock[0] - 7200.0] * 200
    safety._state["last_request_at"] = clock[0] - 300.0
    assert safety._wait_time(clock[0], "history") == 79200.0

    safety._state["request_events"] = []
    resolve = safety._method_state("resolve", clock[0])
    resolve["request_events"] = [clock[0] - 7200.0] * 80
    assert safety._wait_time(clock[0], "resolve") == 79200.0


def test_total_and_method_hourly_ceilings_return_real_delays(tmp_path: Path) -> None:
    clock = [100000.0]
    safety = _safety(tmp_path, clock)
    safety._state["request_events"] = [clock[0] - 120.0] * 10
    safety._state["last_request_at"] = clock[0] - 300.0
    assert safety._wait_time(clock[0], "history") == 3480.0

    safety._state["request_events"] = []
    resolve = safety._method_state("resolve", clock[0])
    resolve["request_events"] = [clock[0] - 120.0] * 4
    assert safety._wait_time(clock[0], "resolve") == 3480.0


@pytest.mark.asyncio
async def test_recovery_is_time_gated_and_returns_method_pace_to_one(tmp_path: Path) -> None:
    clock = [200000.0]
    safety = _safety(tmp_path, clock)
    safety._state.update({
        "last_flood_wait_at": clock[0] - 86401.0,
        "adaptive_hourly_limit": 8,
        "adaptive_daily_limit": 160,
    })
    resolve = safety._method_state("resolve", clock[0])
    resolve.update({"pace_multiplier": 2.0, "hourly_ceiling": 2, "daily_ceiling": 40})
    for _ in range(safety.RECOVERY_SUCCESSES_PER_STAGE):
        await safety.after_success("resolve")
    assert safety._pace_multiplier("resolve") == 1.0
    assert resolve["hourly_ceiling"] == 3
    assert resolve["daily_ceiling"] == 44
    assert safety._global_limit("hourly") == 9
    assert safety._global_limit("daily") == 176


@pytest.mark.asyncio
async def test_recovery_does_not_start_before_clean_day(tmp_path: Path) -> None:
    clock = [200000.0]
    safety = _safety(tmp_path, clock)
    safety._state["last_flood_wait_at"] = clock[0] - 100.0
    await safety.after_success("history")
    assert safety._state["adaptive_recovery_successes"] == 0


@pytest.mark.asyncio
async def test_success_and_error_metrics_are_method_scoped(tmp_path: Path) -> None:
    clock = [1000.0]
    safety = _safety(tmp_path, clock)

    async def ok() -> str:
        return "ok"

    async def broken() -> None:
        raise ValueError("invalid username")

    assert await safety.call(ok, method="history") == "ok"
    with pytest.raises(ValueError):
        await safety.call(broken, method="resolve")
    state = json.loads(safety.state_path.read_text(encoding="utf-8"))
    assert state["success_count"] == 1
    assert state["error_count"] == 1
    assert state["method_requests"]["history"]["success_count"] == 1
    assert state["method_requests"]["resolve"]["error_count"] == 1


def test_persisted_recovery_never_exceeds_configured_resolve_caps(tmp_path: Path) -> None:
    clock = [1000.0]
    safety = _safety(
        tmp_path, clock, resolve_hourly_limit=10, resolve_daily_limit=100,
        total_daily_limit=300,
    )
    resolve = safety._method_state("resolve", clock[0])
    resolve["hourly_ceiling"] = 30
    resolve["daily_ceiling"] = 200

    policy = safety._method_policy("resolve")

    assert policy["hourly_limit"] == 10
    assert policy["daily_limit"] == 100
