from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select

from src.api.telegram_schemas import (
    TelegramMessageMetrics,
    TelegramMonitoringAccount,
    TelegramMonitoringProxyPool,
    TelegramMonitoringResponse,
    TelegramMonitoringTotals,
)
from src.db.database import Database
from src.db.models import CreatorMessage, SenderAccount, TelegramProxyEndpoint

UTC = timezone.utc
HEALTH_STALE_AFTER = timedelta(seconds=120)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _empty_metrics() -> TelegramMessageMetrics:
    return TelegramMessageMetrics()


class TelegramMonitoringService:
    """Read-only, profile-scoped aggregates for the admin Telegram dashboard."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def profile(self, user_id: int, *, now: datetime | None = None) -> TelegramMonitoringResponse:
        generated_at = _as_utc(now or datetime.now(UTC))
        hour_start = generated_at - timedelta(hours=1)
        day_start = generated_at.replace(hour=0, minute=0, second=0, microsecond=0)
        health_cutoff = generated_at - HEALTH_STALE_AFTER

        async with self._db.async_session() as session:
            account_rows = (await session.execute(
                select(SenderAccount, TelegramProxyEndpoint.enabled)
                .outerjoin(
                    TelegramProxyEndpoint,
                    TelegramProxyEndpoint.id == SenderAccount.telegram_proxy_id,
                )
                .where(
                    SenderAccount.user_id == user_id,
                    SenderAccount.platform == "telegram",
                    SenderAccount.provider == "telethon",
                    SenderAccount.deleted_at.is_(None),
                )
                .order_by(SenderAccount.id.asc()),
            )).all()
            account_ids = [account.id for account, _ in account_rows]

            metrics_by_account: dict[int, Any] = {}
            overall: Any = None
            if account_ids:
                sent_conditions = self._sent_conditions(user_id, account_ids)
                metric_rows = (await session.execute(
                    select(
                        CreatorMessage.sender_account_id.label("sender_account_id"),
                        func.count(CreatorMessage.id).label("messages_total"),
                        func.count(func.distinct(CreatorMessage.account_id)).label("authors_total"),
                        func.count(CreatorMessage.id).filter(
                            func.coalesce(CreatorMessage.sent_at, CreatorMessage.created_at) >= hour_start,
                        ).label("messages_last_hour"),
                        func.count(func.distinct(CreatorMessage.account_id)).filter(
                            func.coalesce(CreatorMessage.sent_at, CreatorMessage.created_at) >= hour_start,
                        ).label("authors_last_hour"),
                        func.count(CreatorMessage.id).filter(
                            func.coalesce(CreatorMessage.sent_at, CreatorMessage.created_at) >= day_start,
                        ).label("messages_today"),
                        func.count(func.distinct(CreatorMessage.account_id)).filter(
                            func.coalesce(CreatorMessage.sent_at, CreatorMessage.created_at) >= day_start,
                        ).label("authors_today"),
                        func.max(func.coalesce(CreatorMessage.sent_at, CreatorMessage.created_at)).label("last_sent_at"),
                    )
                    .where(*sent_conditions)
                    .group_by(CreatorMessage.sender_account_id),
                )).all()
                metrics_by_account = {
                    int(row.sender_account_id): row
                    for row in metric_rows
                    if row.sender_account_id is not None
                }
                overall = (await session.execute(
                    select(
                        func.count(CreatorMessage.id).label("messages_total"),
                        func.count(func.distinct(CreatorMessage.account_id)).label("authors_total"),
                        func.count(CreatorMessage.id).filter(
                            func.coalesce(CreatorMessage.sent_at, CreatorMessage.created_at) >= hour_start,
                        ).label("messages_last_hour"),
                        func.count(func.distinct(CreatorMessage.account_id)).filter(
                            func.coalesce(CreatorMessage.sent_at, CreatorMessage.created_at) >= hour_start,
                        ).label("authors_last_hour"),
                        func.count(CreatorMessage.id).filter(
                            func.coalesce(CreatorMessage.sent_at, CreatorMessage.created_at) >= day_start,
                        ).label("messages_today"),
                        func.count(func.distinct(CreatorMessage.account_id)).filter(
                            func.coalesce(CreatorMessage.sent_at, CreatorMessage.created_at) >= day_start,
                        ).label("authors_today"),
                    ).where(*sent_conditions),
                )).one()

            proxy_pool = await self._proxy_pool(session, user_id)

        accounts = [
            self._account(row[0], row[1], metrics_by_account, health_cutoff)
            for row in account_rows
        ]
        return TelegramMonitoringResponse(
            profile_id=user_id,
            generated_at=generated_at,
            health_stale_after_seconds=int(HEALTH_STALE_AFTER.total_seconds()),
            hour_start=hour_start,
            day_start=day_start,
            totals=TelegramMonitoringTotals(
                accounts_total=len(accounts),
                authorized=sum(account.authorized for account in accounts),
                working=sum(account.working for account in accounts),
                needs_attention=sum(not account.working for account in accounts),
                with_proxy=sum(account.proxy_id is not None for account in accounts),
                messages_total=int(overall.messages_total or 0) if overall is not None else 0,
                messages_last_hour=int(overall.messages_last_hour or 0) if overall is not None else 0,
                messages_today=int(overall.messages_today or 0) if overall is not None else 0,
                authors_total=int(overall.authors_total or 0) if overall is not None else 0,
                authors_last_hour=int(overall.authors_last_hour or 0) if overall is not None else 0,
                authors_today=int(overall.authors_today or 0) if overall is not None else 0,
            ),
            proxies=proxy_pool,
            accounts=accounts,
        )

    @staticmethod
    def _sent_conditions(user_id: int, account_ids: list[int]) -> list[Any]:
        return [
            CreatorMessage.user_id == user_id,
            CreatorMessage.sender_account_id.in_(account_ids),
            func.lower(CreatorMessage.channel_type) == "telegram",
            CreatorMessage.sender_type == "user",
            CreatorMessage.external_message_id.op("~")("^[0-9]+$"),
            func.coalesce(CreatorMessage.sent_at, CreatorMessage.created_at).is_not(None),
        ]

    @staticmethod
    def _account(
        account: SenderAccount,
        proxy_enabled: bool | None,
        metrics_by_account: dict[int, Any],
        health_cutoff: datetime,
    ) -> TelegramMonitoringAccount:
        metrics_row = metrics_by_account.get(account.id)
        last_seen_at = account.last_polled_at
        is_fresh = last_seen_at is not None and _as_utc(last_seen_at) >= health_cutoff
        authorized = account.status == "ok" and account.telegram_proxy_id is not None
        working = bool(
            authorized
            and account.rotation_enabled
            and proxy_enabled
            and account.remote_status == "authorized"
            and is_fresh
        )
        metrics = _empty_metrics() if metrics_row is None else TelegramMessageMetrics(
            messages_total=int(metrics_row.messages_total or 0),
            messages_last_hour=int(metrics_row.messages_last_hour or 0),
            messages_today=int(metrics_row.messages_today or 0),
            authors_total=int(metrics_row.authors_total or 0),
            authors_last_hour=int(metrics_row.authors_last_hour or 0),
            authors_today=int(metrics_row.authors_today or 0),
            last_sent_at=metrics_row.last_sent_at,
        )
        return TelegramMonitoringAccount(
            id=account.id,
            phone=account.normalized_login,
            username=account.login.lstrip("@") if account.login != account.normalized_login else None,
            status=account.status,
            authorized=authorized,
            working=working,
            proxy_id=account.telegram_proxy_id,
            proxy_enabled=bool(proxy_enabled),
            last_seen_at=last_seen_at,
            last_error_code=account.last_error_code,
            metrics=metrics,
        )

    @staticmethod
    async def _proxy_pool(session: Any, user_id: int) -> TelegramMonitoringProxyPool:
        assigned_exists = select(SenderAccount.id).where(
            SenderAccount.telegram_proxy_id == TelegramProxyEndpoint.id,
            SenderAccount.deleted_at.is_(None),
        ).exists()
        row = (await session.execute(
            select(
                func.count(TelegramProxyEndpoint.id).label("total"),
                func.count(TelegramProxyEndpoint.id).filter(
                    TelegramProxyEndpoint.enabled.is_(False),
                ).label("disabled"),
                func.count(TelegramProxyEndpoint.id).filter(assigned_exists).label("assigned"),
                func.count(TelegramProxyEndpoint.id).filter(
                    TelegramProxyEndpoint.enabled.is_(True),
                    ~assigned_exists,
                ).label("available"),
            ),
        )).one()
        assigned_to_profile = await session.scalar(
            select(func.count(SenderAccount.id)).where(
                SenderAccount.user_id == user_id,
                SenderAccount.platform == "telegram",
                SenderAccount.provider == "telethon",
                SenderAccount.telegram_proxy_id.is_not(None),
                SenderAccount.deleted_at.is_(None),
            ),
        )
        return TelegramMonitoringProxyPool(
            total=int(row.total or 0),
            available=int(row.available or 0),
            assigned=int(row.assigned or 0),
            assigned_to_profile=int(assigned_to_profile or 0),
            disabled=int(row.disabled or 0),
        )
