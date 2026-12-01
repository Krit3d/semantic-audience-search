"""Telethon RPC-boundary protection backed by telethon-floodgate."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from telethon_floodgate import (
    ResolveRateLimiter,
    RpcDispatchBudget,
    TelegramRateLimitGate,
    attach_rpc_gate,
)

logger = logging.getLogger("telegram_floodgate")


class TelegramFloodgate:
    """Gate every RPC and apply a dedicated budget to hidden username resolves."""

    def __init__(
        self,
        client: Any,
        session_file: str | Path,
        *,
        resolve_max_calls: int = 20,
        resolve_window_s: float = 60.0,
        resolve_hourly_limit: int = 60,
        resolve_jitter_s: float = 5.0,
    ) -> None:
        self.session_file = Path(session_file)
        self.account_key = self.session_file.stem
        self.gate = TelegramRateLimitGate(flood_backoff=True)
        self.resolve_limiter = ResolveRateLimiter(
            max_calls=resolve_max_calls,
            window_sec=resolve_window_s,
            jitter_sec=resolve_jitter_s,
            sustained_max_calls=resolve_hourly_limit,
            sustained_window_sec=3600.0,
        )
        resolve_budget = RpcDispatchBudget(
            peek_batch=lambda calls: self.resolve_limiter.peek_many(
                self.account_key, len(calls),
            ),
            commit_batch=lambda calls: self.resolve_limiter.record_many(
                self.account_key, len(calls),
            ),
            name="resolve_username",
            mode="wait",
            max_batch_size=1,
            applies=lambda call: call.rpc == "ResolveUsernameRequest",
        )
        self.handle = attach_rpc_gate(
            client,
            self.gate,
            self.account_key,
            budgets=[resolve_budget],
            on_flood=self._on_flood,
            flood_feedback=True,
            gate_wait_max_sec=5.0,
        )

    def _on_flood(self, seconds: float, rpc: str) -> None:
        if rpc == "ResolveUsernameRequest":
            self.resolve_limiter.tighten(self.account_key)
        logger.warning(
            "Floodgate observed FloodWait: session=%s rpc=%s seconds=%.0f",
            self.session_file.name, rpc, seconds,
        )

    def close(self) -> None:
        self.handle.detach()
