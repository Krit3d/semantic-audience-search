"""Persistent, fail-closed rate limiting for Telethon sessions.

One process exclusively owns a session. Request budgets and Telegram cooldowns
survive restarts; no RPC is retried immediately after FloodWaitError. Expensive
RPC families have separate budgets because Telegram limits them independently.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from telethon.errors import FloodWaitError, RPCError

logger = logging.getLogger("telegram_session_safety")

_FATAL_ERRORS = {
    "AuthKeyDuplicatedError",
    "AuthKeyUnregisteredError",
    "PhoneNumberBannedError",
    "SessionRevokedError",
    "UserDeactivatedBanError",
    "UserDeactivatedError",
}

# Conservative per-session budgets. Global limits from the CLI are applied as
# an additional cap. Intervals deliberately spread expensive calls over the
# hour instead of allowing a burst followed by Telegram's 20-hour FloodWait.
_METHOD_POLICIES: dict[str, dict[str, float | int]] = {
    "resolve": {"min_interval_s": 60.0, "hourly_limit": 60, "daily_limit": 400},
    "full_channel": {"min_interval_s": 120.0, "hourly_limit": 30, "daily_limit": 200},
    "history": {"min_interval_s": 60.0, "hourly_limit": 60, "daily_limit": 400},
    "pinned_message": {"min_interval_s": 60.0, "hourly_limit": 60, "daily_limit": 300},
    "participants": {"min_interval_s": 360.0, "hourly_limit": 10, "daily_limit": 50},
    "full_user": {"min_interval_s": 120.0, "hourly_limit": 30, "daily_limit": 200},
}


class TelegramSessionSafetyError(RuntimeError):
    """Base error for a session that must not make an immediate request."""


class TelegramSessionCooldown(TelegramSessionSafetyError):
    def __init__(self, retry_after_s: float, reason: str) -> None:
        super().__init__(f"Telegram session paused for {retry_after_s:.0f}s: {reason}")
        self.retry_after_s = retry_after_s
        self.reason = reason


class TelegramSessionDisabled(TelegramSessionSafetyError):
    """The session requires manual inspection and must not be used."""


class TelegramSessionBusy(TelegramSessionSafetyError):
    """Another process already owns this Telethon session."""


class TelegramSessionSafety:
    def __init__(
        self,
        session_file: str | Path,
        *,
        min_interval_s: float = 8.0,
        jitter_s: float = 3.0,
        hourly_limit: int = 60,
        daily_limit: int = 600,
        state_path: str | Path | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        random_value: Callable[[], float] = random.random,
    ) -> None:
        if min_interval_s < 1 or hourly_limit < 1 or daily_limit < 1:
            raise ValueError("Conservative request limits are required")
        self.session_file = Path(session_file)
        self.state_path = Path(state_path) if state_path else self.session_file.with_suffix(".safety.json")
        self.lock_path = self.state_path.with_suffix(".lock")
        self.min_interval_s = min_interval_s
        self.jitter_s = jitter_s
        self.hourly_limit = hourly_limit
        self.daily_limit = daily_limit
        self.clock = clock
        self.sleep = sleep
        self.random_value = random_value
        self._async_lock = asyncio.Lock()
        self._lock_handle: Any = None
        self._state = self._read_state()

    def _read_state(self) -> dict[str, Any]:
        try:
            value = json.loads(self.state_path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {}

    def _write_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        temporary.write_text(json.dumps(self._state, sort_keys=True), encoding="utf-8")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        temporary.replace(self.state_path)

    def acquire(self) -> None:
        if self._lock_handle is not None:
            return
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.lock_path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError) as error:
            handle.close()
            raise TelegramSessionBusy(f"Session is already in use: {self.session_file.name}") from error
        self._lock_handle = handle

    def close(self) -> None:
        handle, self._lock_handle = self._lock_handle, None
        if handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()

    def __enter__(self) -> "TelegramSessionSafety":
        self.acquire()
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def _jitter(self) -> float:
        return max(0.0, self.random_value()) * self.jitter_s

    def _pace_state(self, method: str | None, now: float) -> dict[str, Any]:
        """Return the state that owns pace recovery for a method."""
        return self._state

    def _pace_multiplier(self, method: str | None = None) -> float:
        return min(8.0, max(1.0, float(self._state.get("pace_multiplier", 1.0))))

    def _reset_windows(self, now: float) -> None:
        hour = int(now // 3600)
        day = int(now // 86400)
        if self._state.get("hour_window") != hour:
            self._state["hour_window"] = hour
            self._state["hour_requests"] = 0
        if self._state.get("day_window") != day:
            self._state["day_window"] = day
            self._state["day_requests"] = 0

    def _method_state(self, method: str, now: float) -> dict[str, Any]:
        methods = self._state.setdefault("method_requests", {})
        state = methods.setdefault(method, {})
        hour = int(now // 3600)
        day = int(now // 86400)
        if state.get("hour_window") != hour:
            state["hour_window"] = hour
            state["hour_requests"] = 0
        if state.get("day_window") != day:
            state["day_window"] = day
            state["day_requests"] = 0
        return state

    def _method_policy(self, method: str) -> dict[str, float | int]:
        policy = _METHOD_POLICIES.get(method, {})
        pace = self._pace_multiplier(method)
        return {
            "min_interval_s": max(
                self.min_interval_s,
                float(policy.get("min_interval_s", self.min_interval_s)),
            ) * pace,
            "hourly_limit": max(1, int(min(
                self.hourly_limit,
                int(policy.get("hourly_limit", self.hourly_limit)),
            ) / pace)),
            # Pace already lowers consumption through intervals and smoothing.
            # Keep the absolute daily ceiling stable instead of applying it retroactively.
            "daily_limit": max(1, min(
                self.daily_limit, int(policy.get("daily_limit", self.daily_limit)),
            )),
        }

    def _wait_time(self, now: float, method: str | None = None) -> float:
        self._reset_windows(now)
        pace = self._pace_multiplier(method)
        candidates = [float(self._state.get("not_before", 0.0))]
        last_request = float(self._state.get("last_request_at", 0.0))
        candidates.append(last_request + self.min_interval_s * pace + self._jitter())
        if int(self._state.get("hour_requests", 0)) >= max(1, int(self.hourly_limit / pace)):
            candidates.append((int(self._state["hour_window"]) + 1) * 3600 + self._jitter())
        if int(self._state.get("day_requests", 0)) >= self.daily_limit:
            candidates.append((int(self._state["day_window"]) + 1) * 86400 + self._jitter())
        if method:
            policy = self._method_policy(method)
            state = self._method_state(method, now)
            candidates.append(float(state.get("not_before", 0.0)))
            candidates.append(
                float(state.get("last_request_at", 0.0))
                + float(policy["min_interval_s"])
                + self._jitter()
            )
            if int(state.get("hour_requests", 0)) >= int(policy["hourly_limit"]):
                candidates.append((int(state["hour_window"]) + 1) * 3600 + self._jitter())
            if int(state.get("day_requests", 0)) >= int(policy["daily_limit"]):
                candidates.append((int(state["day_window"]) + 1) * 86400 + self._jitter())
        return max(0.0, max(candidates) - now)

    async def wait_until_ready(self, method: str | None = None) -> None:
        async with self._async_lock:
            if self._state.get("disabled"):
                raise TelegramSessionDisabled(str(self._state.get("disabled_reason") or "unknown"))
            delay = self._wait_time(self.clock(), method)
        if delay > 0:
            logger.warning(
                "Pausing %s for %.1fs method=%s",
                self.session_file.name,
                delay,
                method or "global",
            )
            await self.sleep(delay)

    async def before_request(self, method: str | None = None) -> None:
        await self.wait_until_ready(method)
        async with self._async_lock:
            if self._state.get("disabled"):
                raise TelegramSessionDisabled(str(self._state.get("disabled_reason") or "unknown"))
            now = self.clock()
            self._reset_windows(now)
            self._state["last_request_at"] = now
            self._state["last_request_method"] = method or "global"
            self._state["hour_requests"] = int(self._state.get("hour_requests", 0)) + 1
            self._state["day_requests"] = int(self._state.get("day_requests", 0)) + 1
            if method:
                state = self._method_state(method, now)
                state["last_request_at"] = now
                state["hour_requests"] = int(state.get("hour_requests", 0)) + 1
                state["day_requests"] = int(state.get("day_requests", 0)) + 1
            self._write_state()

    async def after_success(self, method: str | None = None) -> None:
        async with self._async_lock:
            self._state["consecutive_errors"] = 0
            self._state["success_count"] = int(self._state.get("success_count", 0)) + 1
            self._state["last_success_at"] = self.clock()
            if method:
                state = self._method_state(method, self.clock())
                state["success_count"] = int(state.get("success_count", 0)) + 1
                state["last_success_at"] = self.clock()
            self._write_state()

    async def after_error(self, error: BaseException, method: str | None = None) -> None:
        async with self._async_lock:
            now = self.clock()
            errors = int(self._state.get("consecutive_errors", 0)) + 1
            name = type(error).__name__
            self._state["consecutive_errors"] = errors
            self._state["error_count"] = int(self._state.get("error_count", 0)) + 1
            self._state["last_error"] = name
            self._state["last_error_method"] = method or self._state.get("last_request_method") or "global"
            self._state["last_error_at"] = now
            if method:
                method_state = self._method_state(method, now)
                method_state["error_count"] = int(method_state.get("error_count", 0)) + 1
                method_state["last_error_at"] = now
            logger.warning(
                "Telegram request failed: session=%s method=%s error=%s consecutive=%d",
                self.session_file.name,
                self._state["last_error_method"],
                name,
                errors,
            )
            if name in _FATAL_ERRORS:
                self._state["disabled"] = True
                self._state["disabled_reason"] = name
                self._write_state()
                raise TelegramSessionDisabled(name) from error
            if isinstance(error, FloodWaitError):
                retry_after = float(error.seconds) + max(30.0, float(error.seconds) * 0.15) + self._jitter()
                pace_state = self._pace_state(method, now)
                pace_state["pace_multiplier"] = min(8.0, self._pace_multiplier(method) * 2.0)
                self._state["not_before"] = now + retry_after
                self._state["last_flood_wait_s"] = int(error.seconds)
                self._state["last_flood_wait_at"] = now
                self._state["last_flood_wait_method"] = self._state["last_error_method"]
                self._state["floodwait_count"] = int(self._state.get("floodwait_count", 0)) + 1
                if method:
                    method_state = self._method_state(method, now)
                    method_state["not_before"] = now + retry_after
                    method_state["floodwait_count"] = int(method_state.get("floodwait_count", 0)) + 1
                self._write_state()
                raise TelegramSessionCooldown(retry_after, f"{name} method={self._state['last_error_method']}") from error
            if isinstance(error, RPCError) and errors >= 3:
                retry_after = min(1800.0, 60.0 * (2 ** min(errors - 3, 5))) + self._jitter()
                self._state["not_before"] = now + retry_after
                if method:
                    self._method_state(method, now)["not_before"] = now + retry_after
                self._write_state()
                raise TelegramSessionCooldown(
                    retry_after,
                    f"{name} x{errors} method={self._state['last_error_method']}",
                ) from error
            self._write_state()

    async def call(
        self,
        operation: Callable[..., Awaitable[Any]],
        *args: Any,
        method: str | None = None,
        **kwargs: Any,
    ) -> Any:
        await self.before_request(method)
        try:
            result = await operation(*args, **kwargs)
        except Exception as error:
            await self.after_error(error, method)
            raise
        await self.after_success(method)
        return result

    async def iter_messages(self, client: Any, *args: Any, method: str = "history", **kwargs: Any) -> Any:
        """Iterate messages while recording FloodWait and fatal session errors."""
        await self.before_request(method)
        try:
            async for message in client.iter_messages(*args, **kwargs):
                yield message
            await self.after_success(method)
        except Exception as error:
            await self.after_error(error, method)
            raise
