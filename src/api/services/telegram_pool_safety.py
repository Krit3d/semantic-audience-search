"""Shared, persistent circuit breaker and resolve budget for a worker pool.

Only workers explicitly running the adaptive limiter participate. SQLite is used
instead of a JSON file so concurrent processes make atomic reservations. The
schema is local pipeline state, not a PostgreSQL migration.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterator


class TelegramPoolSafety:
    SCHEMA_VERSION = 1

    def __init__(
        self,
        path: str | Path,
        *,
        resolve_hourly_limit: int = 30,
        circuit_window_s: float = 3600.0,
        circuit_cooldown_s: float = 1800.0,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if resolve_hourly_limit < 1:
            raise ValueError("A positive pool resolve limit is required")
        self.path = Path(path)
        self.resolve_hourly_limit = resolve_hourly_limit
        self.circuit_window_s = circuit_window_s
        self.circuit_cooldown_s = circuit_cooldown_s
        self.clock = clock
        self.sleep = sleep
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        try:
            yield connection
        finally:
            connection.close()

    def _migrate(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version > self.SCHEMA_VERSION:
                raise RuntimeError(f"Unsupported pool safety schema: {version}")
            if version < 1:
                connection.executescript("""
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS pool_state (
                        id INTEGER PRIMARY KEY CHECK(id=1),
                        resolve_not_before REAL NOT NULL DEFAULT 0,
                        circuit_count INTEGER NOT NULL DEFAULT 0,
                        last_circuit_at REAL NOT NULL DEFAULT 0,
                        updated_at REAL NOT NULL DEFAULT 0
                    );
                    INSERT OR IGNORE INTO pool_state(id) VALUES(1);
                    CREATE TABLE IF NOT EXISTS pool_request_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_name TEXT NOT NULL,
                        method TEXT NOT NULL,
                        occurred_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS pool_request_method_time_idx
                        ON pool_request_events(method, occurred_at);
                    CREATE TABLE IF NOT EXISTS pool_flood_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_name TEXT NOT NULL,
                        method TEXT NOT NULL,
                        occurred_at REAL NOT NULL,
                        retry_after_s REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS pool_flood_method_time_idx
                        ON pool_flood_events(method, occurred_at);
                    PRAGMA user_version=1;
                    COMMIT;
                """)

    async def reserve(self, session_name: str, method: str | None) -> None:
        """Wait for a pool slot and atomically record the imminent RPC."""
        method_name = method or "global"
        while True:
            delay = self._reserve_or_delay(session_name, method_name)
            if delay <= 0:
                return
            await self.sleep(delay)

    def _reserve_or_delay(self, session_name: str, method: str) -> float:
        now = self.clock()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "DELETE FROM pool_request_events WHERE occurred_at<?", (now - 7 * 86400.0,),
                )
                delay = 0.0
                if method == "resolve":
                    state = connection.execute("SELECT * FROM pool_state WHERE id=1").fetchone()
                    delay = max(0.0, float(state["resolve_not_before"]) - now)
                    recent = connection.execute("""
                        SELECT occurred_at FROM pool_request_events
                        WHERE method='resolve' AND occurred_at>?
                        ORDER BY occurred_at DESC
                    """, (now - 3600.0,)).fetchall()
                    if len(recent) >= self.resolve_hourly_limit:
                        nth = float(recent[self.resolve_hourly_limit - 1]["occurred_at"])
                        delay = max(delay, nth + 3600.0 - now)
                if delay > 0:
                    connection.execute("ROLLBACK")
                    return delay
                connection.execute(
                    "INSERT INTO pool_request_events(session_name,method,occurred_at) VALUES(?,?,?)",
                    (session_name, method, now),
                )
                connection.execute("UPDATE pool_state SET updated_at=? WHERE id=1", (now,))
                connection.execute("COMMIT")
                return 0.0
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def record_flood_wait(
        self,
        session_name: str,
        method: str | None,
        retry_after_s: float,
    ) -> dict[str, Any]:
        """Record a failure and open the resolve circuit after two sessions fail."""
        now = self.clock()
        method_name = method or "global"
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "DELETE FROM pool_flood_events WHERE occurred_at<?", (now - 90 * 86400.0,),
                )
                connection.execute(
                    "INSERT INTO pool_flood_events(session_name,method,occurred_at,retry_after_s) VALUES(?,?,?,?)",
                    (session_name, method_name, now, retry_after_s),
                )
                state = connection.execute("SELECT * FROM pool_state WHERE id=1").fetchone()
                not_before = float(state["resolve_not_before"])
                circuit_count = int(state["circuit_count"])
                last_circuit_at = float(state["last_circuit_at"])
                circuit_opened = False
                if method_name == "resolve":
                    sessions = connection.execute("""
                        SELECT COUNT(DISTINCT session_name) FROM pool_flood_events
                        WHERE method='resolve' AND occurred_at>?
                    """, (now - self.circuit_window_s,)).fetchone()[0]
                    if int(sessions) >= 2:
                        circuit_opened = True
                        circuit_count = 1 if now - last_circuit_at > 86400.0 else circuit_count + 1
                        cooldown = min(7200.0, self.circuit_cooldown_s * circuit_count)
                        not_before = max(not_before, now + cooldown)
                        last_circuit_at = now
                connection.execute("""
                    UPDATE pool_state SET resolve_not_before=?,circuit_count=?,
                        last_circuit_at=?,updated_at=? WHERE id=1
                """, (not_before, circuit_count, last_circuit_at, now))
                connection.execute("COMMIT")
                return {
                    "circuit_opened": circuit_opened,
                    "resolve_not_before": not_before,
                    "circuit_count": circuit_count,
                }
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def snapshot(self) -> dict[str, Any]:
        with self._connect() as connection:
            state = dict(connection.execute("SELECT * FROM pool_state WHERE id=1").fetchone())
            now = self.clock()
            state["resolve_requests_1h"] = connection.execute("""
                SELECT COUNT(*) FROM pool_request_events WHERE method='resolve' AND occurred_at>?
            """, (now - 3600.0,)).fetchone()[0]
            state["resolve_circuit_open"] = float(state["resolve_not_before"]) > now
            return state
