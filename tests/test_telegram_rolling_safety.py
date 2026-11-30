import json
from pathlib import Path

import pytest

from src.api.services.telegram_rolling_safety import RollingTelegramSessionSafety


def _safety(tmp_path: Path, clock, **kwargs):
    async def sleep(seconds: float) -> None:
        clock[0] += seconds

    return RollingTelegramSessionSafety(
        tmp_path / "account.session",
        clock=lambda: clock[0],
        sleep=sleep,
        random_value=lambda: 0,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_true_rolling_hourly_window_does_not_reset_at_wall_clock(tmp_path: Path) -> None:
    clock = [1000.0]
    safety = _safety(tmp_path, clock, hourly_limit=2, smooth_daily=False)
    await safety.before_request("resolve")
    await safety.before_request("resolve")
    assert clock[0] == 1060.0
    await safety.before_request("resolve")
    assert clock[0] == 4600.0
    state = json.loads(safety.state_path.read_text(encoding="utf-8"))
    assert len(state["request_events"]) == 3


@pytest.mark.asyncio
async def test_smooth_daily_budget_spreads_requests_across_the_day(tmp_path: Path) -> None:
    clock = [1000.0]
    safety = _safety(tmp_path, clock, daily_limit=240)
    await safety.before_request("resolve")
    await safety.before_request("resolve")
    assert clock[0] == 1360.0


@pytest.mark.asyncio
async def test_rolling_events_and_cooldown_survive_restart(tmp_path: Path) -> None:
    clock = [1000.0]
    safety = _safety(tmp_path, clock, hourly_limit=2, smooth_daily=False)
    await safety.before_request("resolve")
    safety._state["not_before"] = 5000.0
    safety._write_state()

    restored = _safety(tmp_path, clock, hourly_limit=2, smooth_daily=False)
    await restored.before_request("resolve")
    assert clock[0] == 5000.0
    state = json.loads(restored.state_path.read_text(encoding="utf-8"))
    assert len(state["request_events"]) == 2


@pytest.mark.asyncio
async def test_success_streak_gradually_recovers_legacy_floodwait_pace(tmp_path: Path) -> None:
    clock = [1000.0]
    safety = _safety(tmp_path, clock)
    safety._state["pace_multiplier"] = 8.0
    safety._state["not_before"] = 5000.0

    for _ in range(safety.RECOVERY_SUCCESSES_PER_STAGE - 1):
        await safety.after_success()
    assert safety._state["pace_multiplier"] == 8.0
    await safety.after_success()
    assert safety._state["pace_multiplier"] == 4.0
    assert safety._state["not_before"] == 5000.0

    for _ in range(safety.RECOVERY_SUCCESSES_PER_STAGE):
        await safety.after_success()
    assert safety._state["pace_multiplier"] == 2.0

    for _ in range(safety.RECOVERY_SUCCESSES_PER_STAGE):
        await safety.after_success()
    assert safety._state["pace_multiplier"] == 2.0


def test_pace_does_not_retroactively_reduce_daily_budget(tmp_path: Path) -> None:
    clock = [100000.0]
    safety = _safety(tmp_path, clock, daily_limit=600)
    safety._state.update({
        "pace_multiplier": 2.0,
        "day_window": int(clock[0] // 86400),
        "day_requests": 599,
        "request_events": [clock[0] - 7200] * 599,
        "last_request_at": clock[0],
    })
    assert safety._wait_time(clock[0], "resolve") == 288.0
