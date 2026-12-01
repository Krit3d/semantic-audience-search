from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.api.services.outreach_policy import (
    DEFAULT_POLICY,
    parse_outreach_policy,
    seconds_until_next_window,
    within_send_window,
)
from src.workers.telegram_outreach_worker import TelegramOutreachWorker

UTC = timezone.utc


def async_context(value: object) -> AsyncMock:
    context = AsyncMock()
    context.__aenter__.return_value = value
    return context


def test_default_policy_is_fifteen_messages_with_moscow_window() -> None:
    assert DEFAULT_POLICY.daily_message_limit == 15
    assert DEFAULT_POLICY.min_interval_seconds == 120
    assert DEFAULT_POLICY.max_interval_seconds == 180
    assert DEFAULT_POLICY.send_window is not None
    assert DEFAULT_POLICY.send_window.timezone_name == "Europe/Moscow"


def test_unlimited_policy_disables_all_delivery_restrictions() -> None:
    policy = parse_outreach_policy({
        "daily_message_limit": None,
        "min_interval_seconds": 0,
        "max_interval_seconds": 0,
        "send_window": None,
    })
    assert policy.daily_message_limit is None
    assert policy.max_interval_seconds == 0
    assert within_send_window(policy, datetime(2026, 12, 1, 2, 0, tzinfo=UTC))


def test_moscow_window_defers_instead_of_rejecting() -> None:
    assert within_send_window(DEFAULT_POLICY, datetime(2026, 12, 1, 7, 0, tzinfo=UTC))
    assert not within_send_window(DEFAULT_POLICY, datetime(2026, 12, 1, 6, 59, tzinfo=UTC))
    assert not within_send_window(DEFAULT_POLICY, datetime(2026, 12, 1, 19, 0, tzinfo=UTC))
    assert seconds_until_next_window(DEFAULT_POLICY, datetime(2026, 12, 1, 6, 0, tzinfo=UTC)) == 3600


def make_worker(last_sent: datetime | None, sent_today: int | None = None) -> TelegramOutreachWorker:
    worker = TelegramOutreachWorker.__new__(TelegramOutreachWorker)
    worker.deferred_senders = {}
    session = AsyncMock()
    values = [last_sent]
    if sent_today is not None:
        values.append(sent_today)
    session.scalar.side_effect = values
    worker.db = AsyncMock()
    worker.db.async_session = MagicMock(return_value=async_context(session))
    return worker


@pytest.mark.asyncio
async def test_daily_limit_returns_time_until_next_day() -> None:
    worker = make_worker(None, 15)

    retry_after = await worker._delivery_retry_after(
        sender_account_id=7,
        user_id=11,
        policy=parse_outreach_policy({"send_window": None}),
    )

    assert retry_after >= 60


@pytest.mark.asyncio
async def test_last_send_enforces_configured_interval() -> None:
    worker = make_worker(datetime.now(UTC) - timedelta(seconds=60))
    policy = parse_outreach_policy({
        "daily_message_limit": None,
        "min_interval_seconds": 120,
        "max_interval_seconds": 120,
        "send_window": None,
    })

    retry_after = await worker._delivery_retry_after(sender_account_id=7, user_id=11, policy=policy)

    assert 58 <= retry_after <= 61


@pytest.mark.asyncio
async def test_unlimited_user_can_send_immediately() -> None:
    worker = make_worker(None)
    policy = parse_outreach_policy({
        "daily_message_limit": None,
        "min_interval_seconds": 0,
        "max_interval_seconds": 0,
        "send_window": None,
    })

    retry_after = await worker._delivery_retry_after(sender_account_id=7, user_id=11, policy=policy)

    assert retry_after == 0
