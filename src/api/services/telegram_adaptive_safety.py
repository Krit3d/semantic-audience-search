"""Method-scoped adaptive safety with an optional shared pool circuit breaker.

Legacy global pace is migrated only to the method that caused the last
FloodWait. Other RPC families keep independent budgets after the mandatory
account-wide cooldown expires.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any

from telethon.errors import FloodWaitError

from src.api.services.telegram_pool_safety import TelegramPoolSafety
from src.api.services.telegram_rolling_safety import RollingTelegramSessionSafety
from src.api.services.telegram_session_safety import (
    _METHOD_POLICIES,
    TelegramSessionCooldown,
)


class AdaptiveTelegramSessionSafety(RollingTelegramSessionSafety):
    def __init__(
        self,
        session_file: str | Path,
        *,
        pool_safety: TelegramPoolSafety | None = None,
        global_min_interval_s: float = 300.0,
        total_hourly_limit: int = 10,
        total_daily_limit: int = 200,
        resolve_hourly_limit: int = 4,
        resolve_daily_limit: int = 80,
        **kwargs: Any,
    ) -> None:
        if min(total_hourly_limit, total_daily_limit, resolve_hourly_limit, resolve_daily_limit) < 1:
            raise ValueError("Adaptive request limits must be positive")
        if resolve_daily_limit > total_daily_limit:
            raise ValueError("Resolve daily budget cannot exceed the total budget")
        self.pool_safety = pool_safety
        self.max_total_hourly_limit = total_hourly_limit
        self.max_total_daily_limit = total_daily_limit
        self.max_resolve_hourly_limit = resolve_hourly_limit
        self.max_resolve_daily_limit = resolve_daily_limit
        super().__init__(
            session_file,
            min_interval_s=global_min_interval_s,
            hourly_limit=total_hourly_limit,
            daily_limit=total_daily_limit,
            smooth_daily=False,
            **kwargs,
        )
        self._state.setdefault("adaptive_hourly_limit", total_hourly_limit)
        self._state.setdefault("adaptive_daily_limit", total_daily_limit)
        self._state.setdefault("adaptive_recovery_successes", 0)
        last_method = str(self._state.get("last_flood_wait_method") or "")
        if last_method:
            method_state = self._method_state(last_method, self.clock())
            method_state.setdefault("pace_multiplier", self._state.get("pace_multiplier", 1.0))
        self._write_state()

    def _pace_state(self, method: str | None, now: float) -> dict[str, Any]:
        if method is None:
            return self._state
        return self._method_state(method, now)

    def _pace_multiplier(self, method: str | None = None) -> float:
        if method is None:
            return min(8.0, max(1.0, float(self._state.get("pace_multiplier", 1.0))))
        state = self._method_state(method, self.clock())
        return min(8.0, max(1.0, float(state.get("pace_multiplier", 1.0))))

    def _recovery_floor(self, method: str | None) -> float:
        return 1.0

    def _global_limit(self, name: str) -> int:
        configured = self.max_total_hourly_limit if name == "hourly" else self.max_total_daily_limit
        return max(1, min(configured, int(self._state.get(f"adaptive_{name}_limit", configured))))

    def _method_policy(self, method: str) -> dict[str, float | int]:
        base = _METHOD_POLICIES.get(method, {})
        state = self._method_state(method, self.clock())
        pace = self._pace_multiplier(method)
        if method == "resolve":
            # Persisted recovery ceilings may never exceed the currently configured cap.
            hourly = min(
                self.max_resolve_hourly_limit,
                int(state.get("hourly_ceiling", self.max_resolve_hourly_limit)),
            )
            daily = min(
                self.max_resolve_daily_limit,
                int(state.get("daily_ceiling", self.max_resolve_daily_limit)),
            )
        else:
            hourly = int(state.get(
                "hourly_ceiling",
                max(1, int(int(base.get("hourly_limit", self.max_total_hourly_limit)) / pace)),
            ))
            daily = int(state.get("daily_ceiling", int(base.get("daily_limit", self.max_total_daily_limit))))
        return {
            "min_interval_s": float(base.get("min_interval_s", 60.0)) * pace,
            "hourly_limit": max(1, hourly),
            "daily_limit": max(1, daily),
        }

    def _wait_time(self, now: float, method: str | None = None) -> float:
        self._reset_windows(now)
        candidates = [float(self._state.get("not_before", 0.0))]
        last_request = float(self._state.get("last_request_at", 0.0))
        candidates.append(last_request + self.min_interval_s + self._jitter())
        global_events = self._events(self._state, now)
        candidates.append(now + self._rolling_wait(
            global_events, now, self._global_limit("hourly"), 3600.0,
        ))
        candidates.append(now + self._rolling_wait(
            global_events, now, self._global_limit("daily"), 86400.0,
        ))
        if method:
            policy = self._method_policy(method)
            state = self._method_state(method, now)
            candidates.append(float(state.get("not_before", 0.0)))
            method_last = float(state.get("last_request_at", 0.0))
            candidates.append(method_last + float(policy["min_interval_s"]) + self._jitter())
            method_events = self._events(state, now)
            candidates.append(now + self._rolling_wait(
                method_events, now, int(policy["hourly_limit"]), 3600.0,
            ))
            candidates.append(now + self._rolling_wait(
                method_events, now, int(policy["daily_limit"]), 86400.0,
            ))
        return max(0.0, max(candidates) - now)

    async def before_request(self, method: str | None = None) -> None:
        await super().before_request(method)
        if self.pool_safety is not None:
            await self.pool_safety.reserve(self.session_file.name, method)

    @staticmethod
    def _increased(value: int, maximum: int) -> int:
        return min(maximum, max(value + 1, int(math.ceil(value * 1.1))))

    def _tighten_after_flood_wait(self, method: str | None, now: float) -> None:
        self._state["adaptive_hourly_limit"] = max(
            4, int(self._global_limit("hourly") * 0.8),
        )
        self._state["adaptive_daily_limit"] = max(
            100, int(self._global_limit("daily") * 0.8),
        )
        self._state["adaptive_recovery_successes"] = 0
        if method:
            state = self._method_state(method, now)
            policy = self._method_policy(method)
            state["hourly_ceiling"] = max(1, int(int(policy["hourly_limit"]) * 0.5))
            state["daily_ceiling"] = max(20, int(int(policy["daily_limit"]) * 0.5))
            state["recovery_successes"] = 0
        self._write_state()

    async def after_error(self, error: BaseException, method: str | None = None) -> None:
        try:
            await super().after_error(error, method)
        except TelegramSessionCooldown as cooldown:
            if isinstance(error, FloodWaitError):
                async with self._async_lock:
                    self._tighten_after_flood_wait(method, self.clock())
                if self.pool_safety is not None:
                    self.pool_safety.record_flood_wait(
                        self.session_file.name, method, cooldown.retry_after_s,
                    )
            raise

    async def after_success(self, method: str | None = None) -> None:
        previous_pace = self._pace_multiplier(method)
        await super().after_success(method)
        async with self._async_lock:
            now = self.clock()
            clean_for = now - float(self._state.get("last_flood_wait_at", 0.0))
            if clean_for < 86400.0:
                self._state["adaptive_recovery_successes"] = 0
                self._write_state()
                return
            if method and self._pace_multiplier(method) < previous_pace:
                state = self._method_state(method, now)
                if method == "resolve":
                    max_hourly, max_daily = self.max_resolve_hourly_limit, self.max_resolve_daily_limit
                else:
                    base = _METHOD_POLICIES.get(method, {})
                    max_hourly = int(base.get("hourly_limit", self.max_total_hourly_limit))
                    max_daily = int(base.get("daily_limit", self.max_total_daily_limit))
                if "hourly_ceiling" in state:
                    state["hourly_ceiling"] = self._increased(int(state["hourly_ceiling"]), max_hourly)
                if "daily_ceiling" in state:
                    state["daily_ceiling"] = self._increased(int(state["daily_ceiling"]), max_daily)
            successes = int(self._state.get("adaptive_recovery_successes", 0)) + 1
            if successes >= self.RECOVERY_SUCCESSES_PER_STAGE:
                self._state["adaptive_hourly_limit"] = self._increased(
                    self._global_limit("hourly"), self.max_total_hourly_limit,
                )
                self._state["adaptive_daily_limit"] = self._increased(
                    self._global_limit("daily"), self.max_total_daily_limit,
                )
                successes = 0
            self._state["adaptive_recovery_successes"] = successes
            self._write_state()
