from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from src.api.routers.crm.deals import move_primary_contact_to_shortlist, move_shortlist_to_primary_contact
from src.api.schemas import AutoOutreachRequest, AutoOutreachResultItem, ShortlistBulkMoveRequest
from src.api.services.auto_outreach import AutoOutreachService, OutreachCandidate, OutreachSnapshot
from src.api.services.dialog_quota import ensure_dialog_can_be_created
from src.config.config import Settings
from src.db.models import AutoOutreachJob, Brand, SenderAccount


NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def async_context(value: object) -> AsyncMock:
    context = AsyncMock()
    context.__aenter__.return_value = value
    return context


def test_outreach_request_accepts_thirty_thousand_selected_deals() -> None:
    payload = AutoOutreachRequest(
        brand_id=5,
        deal_ids=list(range(1, 30_001)),
        confirmed=True,
    )
    assert len(payload.deal_ids) == 30_000


@pytest.mark.asyncio
async def test_personal_dialog_limit_overrides_subscription_plan() -> None:
    session = AsyncMock()
    session.scalar.side_effect = [
        SimpleNamespace(dialogs_monthly_limit_override=30_000),
        None,
        SimpleNamespace(limits={"dialogs_monthly_limit": 50}),
        30_000,
    ]

    with pytest.raises(HTTPException) as error:
        await ensure_dialog_can_be_created(session, 11, 31, "telegram", NOW)

    assert error.value.status_code == 403
    assert error.value.detail == "Достигнут месячный лимит диалогов: 30000"


@pytest.mark.asyncio
async def test_background_job_processes_batch_and_preserves_counts() -> None:
    job = SimpleNamespace(
        id=1,
        user_id=11,
        brand_id=5,
        deal_ids=[21, 22, 23],
        message_keys=[],
        status="running",
        position=0,
        total_count=3,
        queued_count=0,
        skipped_count=0,
        failed_count=0,
        updated_at=NOW,
        completed_at=None,
    )
    session = AsyncMock()
    session.scalar.return_value = job
    session.begin = MagicMock(return_value=async_context(None))
    db = AsyncMock()
    db.async_session = MagicMock(return_value=async_context(session))
    generator = SimpleNamespace(generate=AsyncMock(side_effect=[
        "Здравствуйте! Представляю бренд Luma. Обсудим возможное сотрудничество?",
        "Добрый день! Команда Luma хотела бы обсудить сотрудничество. Вам это интересно?",
    ]))
    service = AutoOutreachService(db, Settings.model_construct(), generator=generator)
    brand = Brand(id=5, user_id=11, name="Luma", category="Косметика", status="Активен")
    sender = SenderAccount(
        id=7,
        user_id=11,
        platform="telegram",
        provider="telethon",
        login="sender",
        normalized_login="sender",
        status="ok",
        rotation_enabled=True,
    )
    service._snapshot = AsyncMock(return_value=OutreachSnapshot(
        brand=brand,
        candidates=[
            OutreachCandidate(deal_id=21, account_id=31, author_username="one"),
            OutreachCandidate(deal_id=22, account_id=32, author_username="two"),
        ],
        senders=[sender],
        total_deals=3,
        already_contacted_count=0,
        unsupported_count=1,
    ))
    service._queue_candidate = AsyncMock(side_effect=[
        AutoOutreachResultItem(deal_id=21, account_id=31, author_handle="@one", status="queued"),
        AutoOutreachResultItem(deal_id=22, account_id=32, author_handle="@two", status="queued"),
    ])

    processed = await service.process_next_job(batch_size=3)

    assert processed is True
    assert job.status == "completed"
    assert job.position == 3
    assert job.queued_count == 2
    assert job.skipped_count == 1
    assert job.failed_count == 0
    assert job.completed_at is not None


def test_outreach_job_table_has_resumable_progress_fields() -> None:
    columns = AutoOutreachJob.__table__.columns
    for name in ("deal_ids", "status", "position", "total_count", "queued_count", "skipped_count", "failed_count"):
        assert name in columns


class RowsResult:
    def __init__(self, rows: list[object]) -> None:
        self.rows = rows

    def all(self) -> list[object]:
        return self.rows

    def scalars(self) -> "RowsResult":
        return self


@pytest.mark.asyncio
async def test_bulk_shortlist_move_chunks_postgresql_inserts() -> None:
    rows = [
        SimpleNamespace(account_id=index, username=f"author{index}", title=f"Author {index}")
        for index in range(1, 2502)
    ]
    session = AsyncMock()
    session.begin = MagicMock(return_value=async_context(None))
    session.execute.side_effect = [
        AsyncMock(),
        RowsResult(rows),
        RowsResult([]),
        RowsResult([]),
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
    ]
    db = AsyncMock()
    db.async_session = MagicMock(return_value=async_context(session))

    result = await move_shortlist_to_primary_contact(
        ShortlistBulkMoveRequest(),
        current_user=SimpleNamespace(id=11),
        db=db,
    )

    assert result.total == 2501
    assert result.created_count == 2501
    assert result.moved_count == 0
    assert result.skipped_count == 0
    assert session.execute.await_count == 8


@pytest.mark.asyncio
async def test_bulk_shortlist_move_includes_stage_seven_deals_without_shortlist_rows() -> None:
    shortlist_deal = SimpleNamespace(
        id=21,
        account_id=31,
        stage=7,
        brand_id=None,
        brand_name=None,
        updated_at=None,
    )
    session = AsyncMock()
    session.begin = MagicMock(return_value=async_context(None))
    session.execute.side_effect = [AsyncMock(), RowsResult([]), RowsResult([shortlist_deal])]
    db = AsyncMock()
    db.async_session = MagicMock(return_value=async_context(session))

    result = await move_shortlist_to_primary_contact(
        ShortlistBulkMoveRequest(),
        current_user=SimpleNamespace(id=11),
        db=db,
    )

    assert result.total == 1
    assert result.created_count == 0
    assert result.moved_count == 1
    assert result.skipped_count == 0
    assert shortlist_deal.stage == 1
    assert shortlist_deal.updated_at is not None
    assert session.execute.await_count == 3


@pytest.mark.asyncio
async def test_bulk_primary_contact_move_changes_only_deal_stages() -> None:
    deals = [
        SimpleNamespace(id=21, stage=1, updated_at=None),
        SimpleNamespace(id=22, stage=1, updated_at=None),
    ]
    session = AsyncMock()
    session.begin = MagicMock(return_value=async_context(None))
    session.execute.side_effect = [AsyncMock(), RowsResult(deals)]
    db = AsyncMock()
    db.async_session = MagicMock(return_value=async_context(session))

    result = await move_primary_contact_to_shortlist(
        current_user=SimpleNamespace(id=11),
        db=db,
    )

    assert result.total == 2
    assert result.created_count == 0
    assert result.moved_count == 2
    assert result.skipped_count == 0
    assert [deal.stage for deal in deals] == [7, 7]
    assert all(deal.updated_at is not None for deal in deals)
    assert session.execute.await_count == 2
