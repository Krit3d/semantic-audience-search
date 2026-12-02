import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from src.api.dependencies import get_crm_client, get_current_user, get_db, require_admin
from src.api.schemas import (
    ChannelIdentityItem,
    ChannelReplaceRequest,
    CreatorMessageItem,
    CreatorSendMessageRequest,
    DealActivityItem,
    DealCreateRequest,
    DealItem,
    DealTaskItem,
    DealUpdateRequest,
    ShortlistBulkMoveRequest,
    ShortlistBulkMoveResponse,
)
from src.api.services.contact_resolver import ContactResolver
from src.api.services.crm_client import TwentyCrmClient
from src.api.services.crm_helpers import (
    author_summary,
    message_item,
    resolve_account,
    resolve_target_for_channel,
)
from src.api.services.communication_domain import (
    OPEN_DEAL_STAGES,
    CommunicationServiceError,
    create_channel,
    ensure_active_thread,
    ensure_legacy_thread,
    get_current_channel,
    lock_user,
    record_outgoing_message,
    record_stage_change,
    replace_channel,
    select_available_sender,
)
from src.api.services.dialog_quota import ensure_dialog_can_be_created
from src.db.database import Database
from src.db.models import (
    Account,
    Brand,
    ChannelIdentity,
    CreatorMessage,
    Deal,
    DealActivity,
    DealTask,
    EridRecord,
    SenderAccount,
    Thread,
    User,
    UserShortlist,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/deals", tags=["CRM Deals"])

FORBIDDEN_DEAL_FIELDS = {"id", "user_id", "account_id", "created_at"}
SHORTLIST_DEAL_STAGE = 7


def _deal_item(
    deal: Deal,
    unread_count: int = 0,
    last_message: CreatorMessageItem | None = None,
    account: Account | None = None,
    erid: str | None = None,
) -> DealItem:
    return DealItem(
        id=deal.id,
        user_id=deal.user_id,
        account_id=str(deal.account_id),
        title=deal.title,
        parent_deal_id=deal.parent_deal_id,
        stage=deal.stage,
        budget=deal.budget,
        type=deal.type,
        brand_name=deal.brand_name,
        pub_date=deal.pub_date,
        terms=deal.terms,
        created_at=deal.created_at,
        updated_at=deal.updated_at,
        author=author_summary(account if account is not None else deal.account),
        last_message=last_message,
        unread_count=unread_count,
        erid=erid,
        brand_id=deal.brand_id,
        communication_state=deal.communication_state,
        primary_thread_id=deal.primary_thread_id,
        last_contact_at=deal.last_contact_at,
        instagram_account_id=deal.instagram_account_id,
        instagram_deletion_archived_at=deal.instagram_deletion_archived_at,
    )


async def _deal_erid_code(session: AsyncSession, deal_id: int) -> str | None:
    stmt = (
        select(EridRecord.code)
        .where(EridRecord.deal_id == deal_id)
        .where(EridRecord.code.is_not(None))
        .order_by(EridRecord.created_at.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


@router.get("", response_model=list[DealItem])
async def list_deals(
    stage: int | None = None,
    search: str | None = None,
    current_user: User = Depends(get_current_user),
    db: Database = Depends(get_db),
) -> list[DealItem]:
    async with db.async_session() as session:
        if search:
            pattern = f"%{search}%"
            stmt = (
                select(Deal)
                .outerjoin(Deal.account)
                .options(joinedload(Deal.account))
                .where(Deal.user_id == current_user.id)
                .where(
                    or_(
                        Deal.title.ilike(pattern),
                        Account.title.ilike(pattern),
                        Account.username.ilike(pattern),
                    )
                )
            )
            if stage is not None:
                stmt = stmt.where(Deal.stage == stage)
        else:
            stmt = select(Deal).options(joinedload(Deal.account)).where(Deal.user_id == current_user.id)
            if stage is not None:
                stmt = stmt.where(Deal.stage == stage)
        stmt = stmt.order_by(Deal.updated_at.desc())
        result = await session.execute(stmt)
        deals = list(result.scalars().unique().all())
        deal_ids = [d.id for d in deals]
        unread_map: dict[int, int] = {}
        last_map: dict[int, CreatorMessageItem] = {}
        if deal_ids:
            unread_stmt = (
                select(CreatorMessage.deal_id, func.count(CreatorMessage.id))
                .where(CreatorMessage.deal_id.in_(deal_ids))
                .where(CreatorMessage.is_read.is_(False))
                .where(CreatorMessage.sender_type != "user")
                .group_by(CreatorMessage.deal_id)
            )
            unread_result = await session.execute(unread_stmt)
            for deal_id, count in unread_result.all():
                unread_map[deal_id] = count
            last_subq = (
                select(
                    CreatorMessage.id,
                    CreatorMessage.user_id,
                    CreatorMessage.account_id,
                    CreatorMessage.deal_id,
                    CreatorMessage.sender_type,
                    CreatorMessage.text,
                    CreatorMessage.is_read,
                    CreatorMessage.created_at,
                    CreatorMessage.media_url,
                    CreatorMessage.media_name,
                    CreatorMessage.media_type,
                    func.row_number()
                    .over(
                        partition_by=CreatorMessage.deal_id,
                        order_by=CreatorMessage.created_at.desc(),
                    )
                    .label("rn"),
                )
                .where(CreatorMessage.deal_id.in_(deal_ids))
                .subquery()
            )
            last_stmt = select(last_subq).where(last_subq.c.rn == 1)
            last_result = await session.execute(last_stmt)
            for row in last_result.all():
                last_map[row.deal_id] = CreatorMessageItem(
                    id=row.id,
                    user_id=row.user_id,
                    account_id=str(row.account_id),
                    deal_id=row.deal_id,
                    sender_type=row.sender_type,
                    text=row.text,
                    is_read=row.is_read,
                    created_at=row.created_at,
                    media_url=row.media_url,
                    media_name=row.media_name,
                    media_type=row.media_type,
                )
        erid_map: dict[int, str] = {}
        if deal_ids:
            erid_subq = (
                select(
                    EridRecord.deal_id,
                    EridRecord.code,
                    func.row_number()
                    .over(partition_by=EridRecord.deal_id, order_by=EridRecord.created_at.desc())
                    .label("rn"),
                )
                .where(EridRecord.deal_id.in_(deal_ids))
                .where(EridRecord.code.is_not(None))
                .subquery()
            )
            erid_rows = await session.execute(select(erid_subq).where(erid_subq.c.rn == 1))
            for row in erid_rows.all():
                erid_map[row.deal_id] = row.code
        return [
            _deal_item(deal, unread_map.get(deal.id, 0), last_map.get(deal.id), erid=erid_map.get(deal.id))
            for deal in deals
        ]


@router.post("", response_model=DealItem)
async def create_deal(
    payload: DealCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Database = Depends(get_db),
    crm_client: TwentyCrmClient = Depends(get_crm_client),
) -> DealItem:
    async with db.async_session() as session:
        account = await resolve_account(session, crm_client, str(payload.account_id).strip())
        if account is None:
            raise HTTPException(status_code=404, detail="Автор не найден")
        brand = None
        if payload.brand_name:
            brand = await session.scalar(
                select(Brand).where(Brand.user_id == current_user.id, Brand.name == payload.brand_name),
            )
        deal = Deal(
            user_id=current_user.id,
            account_id=account.id,
            title=payload.title,
            stage=1,
            budget=payload.budget,
            type=payload.type,
            brand_name=payload.brand_name,
            brand_id=brand.id if brand is not None else None,
            pub_date=payload.pub_date,
            terms=payload.terms,
        )
        session.add(deal)
        await session.flush()
        if payload.initial_message:
            resolution = ContactResolver.resolve(account.raw_metadata, account.username)
            channel_type = resolution.channel_type or (account.platform.lower() if account.platform else "instagram")
            await ensure_dialog_can_be_created(session, current_user.id, account.id, channel_type)
            msg = CreatorMessage(
                user_id=current_user.id,
                account_id=account.id,
                deal_id=deal.id,
                sender_type="user",
                text=payload.initial_message.strip(),
                channel_type=channel_type,
                channel_target=resolution.channel_target,
                external_message_id=None,
            )
            session.add(msg)
            await session.flush()
            if channel_type in {"instagram", "telegram"}:
                try:
                    channel, thread, sender = await ensure_active_thread(
                        session,
                        user_id=current_user.id,
                        author_account=account,
                        deal=deal,
                        platform=channel_type,
                    )
                except CommunicationServiceError as error:
                    raise HTTPException(
                        status_code=error.status_code,
                        detail={"code": error.code, "message": error.message},
                    ) from None
                if sender.platform == "instagram":
                    deal.instagram_account_id = sender.legacy_account_id
                msg.sender_instagram_account_id = sender.legacy_account_id
                await record_outgoing_message(
                    session,
                    message=msg,
                    channel=channel,
                    thread=thread,
                    sender=sender,
                    deal=deal,
                )
            last_message_item = message_item(msg)
        else:
            last_message_item = None
        await session.commit()
        await session.refresh(deal)
        item = _deal_item(deal, unread_count=0, last_message=last_message_item, account=account)
    try:
        creator_record = await crm_client.find_creator_by_account_id(str(payload.account_id))
        if creator_record is not None and "id" in creator_record:
            await crm_client.update_creator_status(creator_record["id"], "V_SDELKE")
    except Exception:
        logger.warning("Failed to update creator status in Twenty CRM", exc_info=True)
    return item


@router.post("/from-shortlist", response_model=ShortlistBulkMoveResponse)
async def move_shortlist_to_primary_contact(
    payload: ShortlistBulkMoveRequest,
    current_user: User = Depends(get_current_user),
    _admin: User = Depends(require_admin),
    db: Database = Depends(get_db),
) -> ShortlistBulkMoveResponse:
    """Move the complete shortlist in one transaction without per-author requests."""
    async with db.async_session() as session:
        async with session.begin():
            await lock_user(session, current_user.id)
            brand = await session.get(Brand, payload.brand_id) if payload.brand_id is not None else None
            if payload.brand_id is not None and (brand is None or brand.user_id != current_user.id):
                raise HTTPException(status_code=404, detail="Бренд не найден")
            rows = (await session.execute(
                select(UserShortlist.account_id, Account.username, Account.title)
                .join(Account, Account.id == UserShortlist.account_id)
                .where(
                    UserShortlist.user_id == current_user.id,
                    UserShortlist.is_shortlisted.is_(True),
                )
                .order_by(UserShortlist.created_at.asc(), UserShortlist.account_id.asc())
            )).all()
            account_ids = [row.account_id for row in rows]
            existing_deals = list((await session.execute(
                select(Deal).where(
                    Deal.user_id == current_user.id,
                    Deal.account_id.in_(account_ids),
                    Deal.stage.in_((*OPEN_DEAL_STAGES, SHORTLIST_DEAL_STAGE)),
                )
            )).scalars().all()) if account_ids else []
            shortlist_deals = list((await session.execute(
                select(Deal).where(
                    Deal.user_id == current_user.id,
                    Deal.stage == SHORTLIST_DEAL_STAGE,
                )
            )).scalars().all())
            existing_by_account: dict[int, Deal] = {}
            for deal in existing_deals:
                current = existing_by_account.get(deal.account_id)
                if current is None or deal.stage == SHORTLIST_DEAL_STAGE:
                    existing_by_account[deal.account_id] = deal
            moved_deal_ids: set[int] = set()
            now = datetime.now(timezone.utc)
            new_rows: list[dict[str, object]] = []
            moved_count = 0
            skipped_count = 0
            for row in rows:
                deal = existing_by_account.get(row.account_id)
                if deal is not None and deal.stage == SHORTLIST_DEAL_STAGE:
                    deal.stage = 1
                    deal.brand_id = brand.id if brand is not None else deal.brand_id
                    deal.brand_name = brand.name if brand is not None else deal.brand_name
                    deal.updated_at = now
                    moved_deal_ids.add(deal.id)
                    moved_count += 1
                elif deal is not None:
                    skipped_count += 1
                else:
                    title = row.title or row.username or str(row.account_id)
                    new_rows.append({
                        "user_id": current_user.id,
                        "account_id": row.account_id,
                        "title": f"{title} · интеграция"[:255],
                        "stage": 1,
                        "budget": 0,
                        "type": "Пост",
                        "brand_id": brand.id if brand is not None else None,
                        "brand_name": brand.name if brand is not None else None,
                        "created_at": now,
                        "updated_at": now,
                    })
            # Stage-7 deals are already shortlist cards even without a UserShortlist row.
            for deal in shortlist_deals:
                if deal.id in moved_deal_ids:
                    continue
                deal.stage = 1
                deal.brand_id = brand.id if brand is not None else deal.brand_id
                deal.brand_name = brand.name if brand is not None else deal.brand_name
                deal.updated_at = now
                moved_count += 1
            # Stay below PostgreSQL's 65,535-parameter limit for 30k rows.
            for offset in range(0, len(new_rows), 1000):
                await session.execute(pg_insert(Deal).values(new_rows[offset:offset + 1000]))
            if account_ids:
                await session.execute(
                    update(UserShortlist)
                    .where(
                        UserShortlist.user_id == current_user.id,
                        UserShortlist.account_id.in_(account_ids),
                    )
                    .values(is_shortlisted=False, updated_at=now)
                )
            return ShortlistBulkMoveResponse(
                total=len(new_rows) + moved_count + skipped_count,
                created_count=len(new_rows),
                moved_count=moved_count,
                skipped_count=skipped_count,
            )


@router.post("/from-verified-telegram", response_model=ShortlistBulkMoveResponse)
async def move_verified_telegram_to_primary_contact(
    payload: ShortlistBulkMoveRequest,
    current_user: User = Depends(get_current_user),
    _admin: User = Depends(require_admin),
    db: Database = Depends(get_db),
) -> ShortlistBulkMoveResponse:
    """Create or move deals for every verified Telegram author without duplicates."""
    async with db.async_session() as session:
        async with session.begin():
            await lock_user(session, current_user.id)
            brand = await session.get(Brand, payload.brand_id) if payload.brand_id is not None else None
            if payload.brand_id is not None and (brand is None or brand.user_id != current_user.id):
                raise HTTPException(status_code=404, detail="Бренд не найден")
            accounts = list((await session.execute(
                select(Account).where(
                    Account.platform == "INSTAGRAM",
                    Account.status == "verified",
                    Account.raw_metadata.has_key("telegram_verified_contacts"),
                ).order_by(Account.id.asc())
            )).scalars().all())
            accounts = [
                account for account in accounts
                if ContactResolver.resolve_channel_target(account.raw_metadata, account.username, "telegram")
            ]
            account_ids = [account.id for account in accounts]
            existing_deals = list((await session.execute(
                select(Deal).where(
                    Deal.user_id == current_user.id,
                    Deal.account_id.in_(account_ids),
                    Deal.stage.in_((*OPEN_DEAL_STAGES, SHORTLIST_DEAL_STAGE)),
                )
            )).scalars().all()) if account_ids else []
            existing_by_account = {deal.account_id: deal for deal in existing_deals}
            now = datetime.now(timezone.utc)
            new_rows: list[dict[str, object]] = []
            moved_count = 0
            skipped_count = 0
            for account in accounts:
                deal = existing_by_account.get(account.id)
                if deal is not None and deal.stage == SHORTLIST_DEAL_STAGE:
                    deal.stage = 1
                    deal.brand_id = brand.id if brand is not None else deal.brand_id
                    deal.brand_name = brand.name if brand is not None else deal.brand_name
                    deal.updated_at = now
                    moved_count += 1
                elif deal is not None:
                    skipped_count += 1
                else:
                    title = account.title or account.username or str(account.id)
                    new_rows.append({
                        "user_id": current_user.id,
                        "account_id": account.id,
                        "title": f"{title} · интеграция"[:255],
                        "stage": 1,
                        "budget": 0,
                        "type": "Пост",
                        "brand_id": brand.id if brand is not None else None,
                        "brand_name": brand.name if brand is not None else None,
                        "created_at": now,
                        "updated_at": now,
                    })
            for offset in range(0, len(new_rows), 1000):
                await session.execute(pg_insert(Deal).values(new_rows[offset:offset + 1000]))
            if account_ids:
                await session.execute(
                    update(UserShortlist)
                    .where(
                        UserShortlist.user_id == current_user.id,
                        UserShortlist.account_id.in_(account_ids),
                    )
                    .values(is_shortlisted=False, updated_at=now)
                )
            return ShortlistBulkMoveResponse(
                total=len(accounts),
                created_count=len(new_rows),
                moved_count=moved_count,
                skipped_count=skipped_count,
            )


@router.post("/primary-contact/to-shortlist", response_model=ShortlistBulkMoveResponse)
async def move_primary_contact_to_shortlist(
    current_user: User = Depends(get_current_user),
    _admin: User = Depends(require_admin),
    db: Database = Depends(get_db),
) -> ShortlistBulkMoveResponse:
    """Move every primary-contact deal to the shortlist column without duplicating cards."""
    async with db.async_session() as session:
        async with session.begin():
            await lock_user(session, current_user.id)
            deals = list((await session.execute(
                select(Deal)
                .where(Deal.user_id == current_user.id, Deal.stage == 1)
                .order_by(Deal.id.asc())
            )).scalars().all())
            now = datetime.now(timezone.utc)
            for deal in deals:
                deal.stage = SHORTLIST_DEAL_STAGE
                deal.updated_at = now
            return ShortlistBulkMoveResponse(
                total=len(deals),
                created_count=0,
                moved_count=len(deals),
                skipped_count=0,
            )


@router.post("/{deal_id}/repeat", response_model=DealItem)
async def repeat_deal(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    db: Database = Depends(get_db),
) -> DealItem:
    async with db.async_session() as session:
        source = await session.scalar(
            select(Deal).where(Deal.id == deal_id, Deal.user_id == current_user.id)
        )
        if source is None:
            raise HTTPException(status_code=404, detail="Сделка не найдена")
        if source.stage != 6:
            raise HTTPException(status_code=409, detail="Повторную сделку можно создать после завершения текущей")
        repeated = Deal(
            user_id=current_user.id,
            account_id=source.account_id,
            parent_deal_id=source.id,
            title=source.title,
            stage=3,
            budget=0,
            type=source.type,
            brand_name=source.brand_name,
            brand_id=source.brand_id,
            pub_date=None,
            terms=None,
        )
        session.add(repeated)
        await session.commit()
        await session.refresh(repeated)
        return _deal_item(repeated, account=source.account)


@router.get("/{deal_id}", response_model=DealItem)
async def get_deal(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    db: Database = Depends(get_db),
) -> DealItem:
    async with db.async_session() as session:
        stmt = select(Deal).options(joinedload(Deal.account)).where(Deal.id == deal_id, Deal.user_id == current_user.id)
        result = await session.execute(stmt)
        deal = result.scalar_one_or_none()
        if deal is None:
            raise HTTPException(status_code=404, detail="Сделка не найдена")
        unread_stmt = (
            select(func.count(CreatorMessage.id))
            .where(CreatorMessage.deal_id == deal.id)
            .where(CreatorMessage.is_read.is_(False))
            .where(CreatorMessage.sender_type != "user")
        )
        unread_result = await session.execute(unread_stmt)
        unread_count = unread_result.scalar() or 0
        last_stmt = (
            select(CreatorMessage)
            .where(CreatorMessage.deal_id == deal.id)
            .order_by(CreatorMessage.created_at.desc())
            .limit(1)
        )
        last_result = await session.execute(last_stmt)
        last_message = last_result.scalar_one_or_none()
        return _deal_item(
            deal,
            unread_count,
            message_item(last_message) if last_message is not None else None,
            erid=await _deal_erid_code(session, deal.id),
        )


@router.patch("/{deal_id}", response_model=DealItem)
async def update_deal(
    deal_id: int,
    payload: DealUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Database = Depends(get_db),
) -> DealItem:
    async with db.async_session() as session:
        stmt = select(Deal).options(joinedload(Deal.account)).where(Deal.id == deal_id, Deal.user_id == current_user.id)
        result = await session.execute(stmt)
        deal = result.scalar_one_or_none()
        if deal is None:
            raise HTTPException(status_code=404, detail="Сделка не найдена")
        account = deal.account
        from_stage = deal.stage
        updates = payload.model_dump(exclude_unset=True)
        for field, value in updates.items():
            if field in FORBIDDEN_DEAL_FIELDS:
                continue
            if value is not None:
                setattr(deal, field, value)
        if "brand_name" in updates:
            brand = await session.scalar(
                select(Brand).where(Brand.user_id == current_user.id, Brand.name == deal.brand_name),
            )
            deal.brand_id = brand.id if brand is not None else None
        deal.updated_at = datetime.now(timezone.utc)
        await record_stage_change(session, deal, from_stage, deal.stage)
        await session.commit()
        await session.refresh(deal)
        unread_stmt = (
            select(func.count(CreatorMessage.id))
            .where(CreatorMessage.deal_id == deal.id)
            .where(CreatorMessage.is_read.is_(False))
            .where(CreatorMessage.sender_type != "user")
        )
        unread_result = await session.execute(unread_stmt)
        unread_count = unread_result.scalar() or 0
        last_stmt = (
            select(CreatorMessage)
            .where(CreatorMessage.deal_id == deal.id)
            .order_by(CreatorMessage.created_at.desc())
            .limit(1)
        )
        last_result = await session.execute(last_stmt)
        last_message = last_result.scalar_one_or_none()
        item = _deal_item(
            deal,
            unread_count,
            message_item(last_message) if last_message is not None else None,
            account=account,
            erid=await _deal_erid_code(session, deal.id),
        )
    return item


@router.post("/{deal_id}/replace-channel", response_model=DealItem)
async def replace_deal_channel(
    deal_id: int,
    payload: ChannelReplaceRequest,
    current_user: User = Depends(get_current_user),
    db: Database = Depends(get_db),
) -> DealItem:
    async with db.async_session() as session:
        deal = await session.scalar(
            select(Deal)
            .options(joinedload(Deal.account))
            .where(Deal.id == deal_id, Deal.user_id == current_user.id),
        )
        if deal is None:
            raise HTTPException(status_code=404, detail="Сделка не найдена")
        await lock_user(session, current_user.id)
        current = await get_current_channel(session, current_user.id, deal.account_id, "telegram")
        excluded = frozenset({current.sender_account_id}) if current is not None else frozenset()
        if payload.sender_account_id is not None:
            sender = await session.get(SenderAccount, payload.sender_account_id)
            if (
                sender is None
                or sender.user_id != current_user.id
                or sender.platform != "telegram"
                or sender.provider != "telethon"
                or sender.status != "ok"
                or sender.deleted_at is not None
            ):
                raise HTTPException(status_code=409, detail="Выбранный Telegram-аккаунт недоступен")
            sender.last_assigned_at = datetime.now(timezone.utc)
        else:
            sender = await select_available_sender(session, current_user.id, "telegram", excluded)
        if sender is None:
            raise HTTPException(
                status_code=409,
                detail={"code": "telegram_account_required", "message": "Нет рабочего Telegram-аккаунта для замены канала"},
            )
        if current is not None and current.sender_account_id == sender.id and current.status == "active":
            return _deal_item(deal, account=deal.account)
        if current is not None:
            await replace_channel(session, old_channel=current, new_sender=sender, deal=deal)
        else:
            await create_channel(
                session,
                user_id=current_user.id,
                author_account_id=deal.account_id,
                sender=sender,
                deal=deal,
            )
        await session.commit()
        await session.refresh(deal)
        return _deal_item(deal, account=deal.account)


@router.get("/{deal_id}/timeline", response_model=list[DealActivityItem])
async def get_deal_timeline(
    deal_id: int,
    before_id: int | None = None,
    limit: int = 100,
    current_user: User = Depends(get_current_user),
    db: Database = Depends(get_db),
) -> list[DealActivityItem]:
    async with db.async_session() as session:
        deal = await session.scalar(select(Deal.id).where(Deal.id == deal_id, Deal.user_id == current_user.id))
        if deal is None:
            raise HTTPException(status_code=404, detail="Сделка не найдена")
        stmt = select(DealActivity).where(DealActivity.deal_id == deal_id)
        if before_id is not None:
            stmt = stmt.where(DealActivity.id < before_id)
        activities = list((await session.execute(
            stmt.order_by(DealActivity.id.desc()).limit(max(1, min(limit, 200))),
        )).scalars().all())
        return [
            DealActivityItem(
                id=item.id,
                event_type=item.event_type,
                description=item.description,
                thread_id=item.thread_id,
                channel_identity_id=item.channel_identity_id,
                message_id=item.message_id,
                from_stage=item.from_stage,
                to_stage=item.to_stage,
                created_at=item.created_at,
            )
            for item in activities
        ]


@router.get("/{deal_id}/channels", response_model=list[ChannelIdentityItem])
async def get_deal_channels(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    db: Database = Depends(get_db),
) -> list[ChannelIdentityItem]:
    async with db.async_session() as session:
        deal = await session.scalar(
            select(Deal).where(Deal.id == deal_id, Deal.user_id == current_user.id),
        )
        if deal is None:
            raise HTTPException(status_code=404, detail="Сделка не найдена")
        rows = (await session.execute(
            select(ChannelIdentity, SenderAccount.normalized_login)
            .join(SenderAccount, SenderAccount.id == ChannelIdentity.sender_account_id)
            .where(
                ChannelIdentity.user_id == current_user.id,
                ChannelIdentity.author_account_id == deal.account_id,
            )
            .order_by(ChannelIdentity.id.desc())
            .limit(200),
        )).all()
        return [
            ChannelIdentityItem(
                id=channel.id,
                sender_account_id=channel.sender_account_id,
                sender_login=login,
                platform=channel.platform,
                status=channel.status,
                replaced_by_id=channel.replaced_by_id,
                created_at=channel.created_at,
                updated_at=channel.updated_at,
            )
            for channel, login in rows
        ]


@router.get("/{deal_id}/tasks", response_model=list[DealTaskItem])
async def get_deal_tasks(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    db: Database = Depends(get_db),
) -> list[DealTaskItem]:
    async with db.async_session() as session:
        deal = await session.scalar(select(Deal.id).where(Deal.id == deal_id, Deal.user_id == current_user.id))
        if deal is None:
            raise HTTPException(status_code=404, detail="Сделка не найдена")
        tasks = list((await session.execute(
            select(DealTask)
            .where(DealTask.deal_id == deal_id)
            .order_by(DealTask.completed_at.is_(None).desc(), DealTask.id.desc())
            .limit(200),
        )).scalars().all())
        return [
            DealTaskItem(
                id=item.id,
                title=item.title,
                created_at=item.created_at,
                completed_at=item.completed_at,
            )
            for item in tasks
        ]


@router.delete("/{deal_id}")
async def delete_deal(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    db: Database = Depends(get_db),
) -> dict[str, object]:
    async with db.async_session() as session:
        stmt = select(Deal).where(Deal.id == deal_id, Deal.user_id == current_user.id)
        result = await session.execute(stmt)
        deal = result.scalar_one_or_none()
        if deal is None:
            raise HTTPException(status_code=404, detail="Сделка не найдена")
        account_id = deal.account_id
        deal.primary_thread_id = None
        await session.flush()
        await session.execute(update(Thread).where(Thread.deal_id == deal_id).values(deal_id=None))
        await session.execute(delete(DealActivity).where(DealActivity.deal_id == deal_id))
        await session.execute(delete(DealTask).where(DealTask.deal_id == deal_id))
        await session.delete(deal)
        await session.flush()
        remaining_deals = await session.scalar(
            select(func.count(Deal.id)).where(
                Deal.user_id == current_user.id,
                Deal.account_id == account_id,
            )
        )
        if not remaining_deals:
            now = datetime.now(timezone.utc)
            await session.execute(
                pg_insert(UserShortlist)
                .values(
                    user_id=current_user.id,
                    account_id=account_id,
                    status="Свободен",
                    created_at=now,
                    updated_at=now,
                )
                .on_conflict_do_update(
                    index_elements=["user_id", "account_id"],
                    set_={"is_shortlisted": True, "status": "Свободен", "updated_at": now},
                )
            )
        await session.commit()
    return {"status": "deleted", "deal_id": deal_id}


@router.get("/{deal_id}/messages", response_model=list[CreatorMessageItem])
async def get_deal_messages(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    db: Database = Depends(get_db),
) -> list[CreatorMessageItem]:
    async with db.async_session() as session:
        deal_stmt = select(Deal).where(Deal.id == deal_id, Deal.user_id == current_user.id)
        deal_result = await session.execute(deal_stmt)
        deal = deal_result.scalar_one_or_none()
        if deal is None:
            raise HTTPException(status_code=404, detail="Сделка не найдена")
        await ensure_legacy_thread(
            session,
            user_id=current_user.id,
            author_account_id=deal.account_id,
            deal=deal,
        )
        update_stmt = (
            update(CreatorMessage)
            .where(
                CreatorMessage.deal_id == deal.id,
                CreatorMessage.sender_type != "user",
                CreatorMessage.is_read.is_(False),
            )
            .values(is_read=True)
        )
        await session.execute(update_stmt)
        await session.commit()
        msg_stmt = (
            select(CreatorMessage)
            .where(CreatorMessage.deal_id == deal.id)
            .order_by(CreatorMessage.created_at.asc())
        )
        msg_result = await session.execute(msg_stmt)
        messages = list(msg_result.scalars().all())
        return [message_item(message) for message in messages]


@router.post("/{deal_id}/messages", response_model=CreatorMessageItem)
async def send_deal_message(
    deal_id: int,
    payload: CreatorSendMessageRequest,
    current_user: User = Depends(get_current_user),
    db: Database = Depends(get_db),
) -> CreatorMessageItem:
    if not (payload.text and payload.text.strip()) and not payload.media_url:
        raise HTTPException(status_code=400, detail="Сообщение не может быть пустым")
    async with db.async_session() as session:
        deal_stmt = select(Deal).where(Deal.id == deal_id, Deal.user_id == current_user.id)
        deal_result = await session.execute(deal_stmt)
        deal = deal_result.scalar_one_or_none()
        if deal is None:
            raise HTTPException(status_code=404, detail="Сделка не найдена")
        account_stmt = select(Account).where(Account.id == deal.account_id)
        account_result = await session.execute(account_stmt)
        account = account_result.scalar_one_or_none()
        if account is None:
            raise HTTPException(status_code=404, detail="Автор не найден")
        resolution = ContactResolver.resolve(account.raw_metadata, account.username)
        if payload.preferred_channel:
            target_channel = payload.preferred_channel
            target_handle = ContactResolver.resolve_channel_target(account.raw_metadata, account.username, target_channel)
        else:
            target_channel = resolution.channel_type or (account.platform.lower() if account.platform else "instagram")
            target_handle = resolution.channel_target
        target_channel = target_channel.lower()
        if target_channel == "telegram" and not target_handle:
            raise HTTPException(
                status_code=409,
                detail={"code": "telegram_profile_not_verified", "message": "Нет подтверждённого Telegram-профиля"},
            )
        await ensure_dialog_can_be_created(session, current_user.id, account.id, target_channel)
        message = CreatorMessage(
            user_id=deal.user_id,
            account_id=deal.account_id,
            deal_id=deal.id,
            sender_type="user",
            text=payload.text.strip() if payload.text else None,
            channel_type=target_channel,
            channel_target=target_handle,
            external_message_id=None,
            media_url=payload.media_url,
            media_name=payload.media_name,
            media_type=payload.media_type,
        )
        session.add(message)
        await session.flush()
        if target_channel in {"instagram", "telegram"}:
            try:
                channel, thread, sender = await ensure_active_thread(
                    session,
                    user_id=current_user.id,
                    author_account=account,
                    deal=deal,
                    platform=target_channel,
                )
            except CommunicationServiceError as error:
                raise HTTPException(
                    status_code=error.status_code,
                    detail={"code": error.code, "message": error.message},
                ) from None
            if sender.platform == "instagram":
                deal.instagram_account_id = sender.legacy_account_id
            message.sender_instagram_account_id = sender.legacy_account_id
            await record_outgoing_message(
                session,
                message=message,
                channel=channel,
                thread=thread,
                sender=sender,
                deal=deal,
            )
        else:
            deal.updated_at = datetime.now(timezone.utc)
        await session.commit()
        await session.refresh(message)
        return message_item(message)