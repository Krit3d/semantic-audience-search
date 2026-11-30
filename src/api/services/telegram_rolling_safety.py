"""Sliding-window, smoothly paced safety for long-running Telegram pipelines.

The base limiter keeps legacy calendar-window counters and cooldowns. This
extension preserves them while adding true rolling 1h/24h budgets. Existing
state files therefore remain valid and old FloodWait cooldowns are never reset.
"""

from __future__ import annotations

import time
from typing import Any

from src.api.services.telegram_session_safety import TelegramSessionSafety


class RollingTelegramSessionSafety(TelegramSessionSafety):
    RECOVERY_SUCCESSES_PER_STAGE = 200

    def __init__(self, *args: Any, smooth_daily: bool = True, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.smooth_daily = smooth_daily

    @staticmethod
    def _events(state: dict[str, Any], now: float) -> list[float]:
        cutoff = now - 86400.0
        events = [float(value) for value in state.get("request_events", []) if float(value) > cutoff]
        state["request_events"] = events
        return events

    @staticmethod
    def _rolling_wait(events: list[float], now: float, limit: int, period: float) -> float:
        limit = max(1, limit)
        if len(events) < limit:
            return 0.0
        return max(0.0, events[-limit] + period - now)

    def _recovery_floor(self, method: str | None) -> float:
        return 2.0

    def _wait_time(self, now: float, method: str | None = None) -> float:
        delay = super()._wait_time(now, method)
        pace = self._pace_multiplier(method)
        candidates = [delay]
        global_events = self._events(self._state, now)
        candidates.append(self._rolling_wait(
            global_events, now, max(1, int(self.hourly_limit / pace)), 3600.0,
        ))
        candidates.append(self._rolling_wait(
            global_events, now, self.daily_limit, 86400.0,
        ))
        if self.smooth_daily:
            last_request = float(self._state.get("last_request_at", 0.0))
            sustainable_interval = (86400.0 / max(1, self.daily_limit)) * pace
            candidates.append(last_request + sustainable_interval + self._jitter() - now)
        if method:
            policy = self._method_policy(method)
            method_state = self._method_state(method, now)
            method_events = self._events(method_state, now)
            candidates.append(self._rolling_wait(
                method_events, now, int(policy["hourly_limit"]), 3600.0,
            ))
            candidates.append(self._rolling_wait(
                method_events, now, int(policy["daily_limit"]), 86400.0,
            ))
        return max(0.0, max(candidates))

    async def before_request(self, method: str | None = None) -> None:
        await super().before_request(method)
        async with self._async_lock:
            now = self.clock()
            self._events(self._state, now).append(now)
            if method:
                state = self._method_state(method, now)
                self._events(state, now).append(now)
            self._write_state()

    async def after_success(self, method: str | None = None) -> None:
        await super().after_success(method)
        async with self._async_lock:
            state = self._pace_state(method, self.clock())
            pace = self._pace_multiplier(method)
            if pace <= 1.0:
                state["recovery_successes"] = 0
            else:
                successes = int(state.get("recovery_successes", 0)) + 1
                if successes >= self.RECOVERY_SUCCESSES_PER_STAGE:
                    state["pace_multiplier"] = max(self._recovery_floor(method), pace / 2.0)
                    state["recovery_successes"] = 0
                else:
                    state["recovery_successes"] = successes
            self._write_state()
