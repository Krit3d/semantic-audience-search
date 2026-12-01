from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import UserOutreachPolicy

UTC = timezone.utc


@dataclass(frozen=True)
class SendWindow:
    start: time
    end: time
    timezone_name: str

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone_name)


@dataclass(frozen=True)
class OutreachPolicy:
    daily_message_limit: int | None = 15
    min_interval_seconds: int = 120
    max_interval_seconds: int = 180
    send_window: SendWindow | None = None


DEFAULT_POLICY = OutreachPolicy(
    daily_message_limit=15,
    min_interval_seconds=120,
    max_interval_seconds=180,
    send_window=SendWindow(start=time(10, 0), end=time(22, 0), timezone_name="Europe/Moscow"),
)


def _non_negative_int(value: object, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("Outreach intervals must be non-negative integers")
    return value


def _parse_time(value: object) -> time:
    if not isinstance(value, str):
        raise ValueError("Send window time must be a HH:MM string")
    parsed = time.fromisoformat(value)
    return parsed.replace(second=0, microsecond=0)


def parse_outreach_policy(payload: object) -> OutreachPolicy:
    if payload is None:
        return DEFAULT_POLICY
    if not isinstance(payload, dict):
        raise ValueError("Outreach policy must be a JSON object")
    raw_limit = payload.get("daily_message_limit", 15)
    if raw_limit is not None and (isinstance(raw_limit, bool) or not isinstance(raw_limit, int) or raw_limit < 0):
        raise ValueError("daily_message_limit must be a non-negative integer or null")
    min_interval = _non_negative_int(payload.get("min_interval_seconds"), 120)
    max_interval = _non_negative_int(payload.get("max_interval_seconds"), 180)
    if max_interval < min_interval:
        raise ValueError("max_interval_seconds must be greater than or equal to min_interval_seconds")
    raw_window = payload.get("send_window", {
        "start": "10:00",
        "end": "22:00",
        "timezone": "Europe/Moscow",
    })
    window = None
    if raw_window is not None:
        if not isinstance(raw_window, dict):
            raise ValueError("send_window must be an object or null")
        window = SendWindow(
            start=_parse_time(raw_window.get("start", "10:00")),
            end=_parse_time(raw_window.get("end", "22:00")),
            timezone_name=str(raw_window.get("timezone", "Europe/Moscow")),
        )
        window.zone
    return OutreachPolicy(
        daily_message_limit=raw_limit,
        min_interval_seconds=min_interval,
        max_interval_seconds=max_interval,
        send_window=window,
    )


async def get_outreach_policy(session: AsyncSession, user_id: int) -> OutreachPolicy:
    payload = await session.scalar(select(UserOutreachPolicy.policy).where(UserOutreachPolicy.user_id == user_id))
    return parse_outreach_policy(payload)


def within_send_window(policy: OutreachPolicy, now: datetime) -> bool:
    window = policy.send_window
    if window is None:
        return True
    local_time = now.astimezone(window.zone).time().replace(tzinfo=None)
    if window.start <= window.end:
        return window.start <= local_time < window.end
    return local_time >= window.start or local_time < window.end


def seconds_until_next_window(policy: OutreachPolicy, now: datetime) -> float:
    window = policy.send_window
    if window is None or within_send_window(policy, now):
        return 0.0
    local_now = now.astimezone(window.zone)
    candidate = datetime.combine(local_now.date(), window.start, tzinfo=window.zone)
    if local_now >= candidate:
        candidate += timedelta(days=1)
    return max(0.0, (candidate.astimezone(UTC) - now.astimezone(UTC)).total_seconds())


def local_day_start_utc(policy: OutreachPolicy, now: datetime) -> datetime:
    zone = policy.send_window.zone if policy.send_window is not None else ZoneInfo("Europe/Moscow")
    local_now = now.astimezone(zone)
    return datetime.combine(local_now.date(), time.min, tzinfo=zone).astimezone(UTC)


def seconds_until_next_local_day(policy: OutreachPolicy, now: datetime) -> float:
    zone = policy.send_window.zone if policy.send_window is not None else ZoneInfo("Europe/Moscow")
    local_now = now.astimezone(zone)
    next_day = datetime.combine(local_now.date() + timedelta(days=1), time.min, tzinfo=zone)
    return max(0.0, (next_day.astimezone(UTC) - now.astimezone(UTC)).total_seconds())
