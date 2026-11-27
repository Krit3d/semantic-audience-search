from fastapi import APIRouter, Depends, HTTPException, Request

from src.api.dependencies import get_current_user, get_db
from src.api.services.telegram_accounts import TelegramAccountService, TelegramAccountServiceError
from src.api.services.telegram_accounts_bridge import TelegramAccountBridgeService
from src.api.telegram_schemas import (
    TelegramAccountConfirmRequest,
    TelegramAccountCreateRequest,
    TelegramAccountDeleteResponse,
    TelegramAccountResponse,
)
from src.db.database import Database
from src.db.models import User

router = APIRouter(prefix="/telegram-accounts", tags=["CRM Telegram Accounts"])

TelegramService = TelegramAccountService | TelegramAccountBridgeService


def get_telegram_account_service(request: Request, db: Database = Depends(get_db)) -> TelegramService:
    service = getattr(request.app.state, "telegram_account_service", None)
    if service is None:
        settings = request.app.state.settings
        if getattr(settings, "media_bridge_url", None):
            service = TelegramAccountBridgeService(settings)
        else:
            service = TelegramAccountService(db, settings)
        request.app.state.telegram_account_service = service
    return service


def raise_service_error(error: TelegramAccountServiceError) -> None:
    raise HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": error.message, "field": error.field},
    ) from None


@router.get("", response_model=list[TelegramAccountResponse])
async def list_telegram_accounts(
    current_user: User = Depends(get_current_user),
    service: TelegramService = Depends(get_telegram_account_service),
) -> list[TelegramAccountResponse]:
    try:
        return await service.list_accounts(current_user.id)
    except TelegramAccountServiceError as error:
        raise_service_error(error)


@router.post("", response_model=TelegramAccountResponse, status_code=201)
async def add_telegram_account(
    payload: TelegramAccountCreateRequest,
    current_user: User = Depends(get_current_user),
    service: TelegramService = Depends(get_telegram_account_service),
) -> TelegramAccountResponse:
    try:
        return await service.add_account(
            current_user.id,
            payload.phone,
            payload.brand_id,
        )
    except TelegramAccountServiceError as error:
        raise_service_error(error)


@router.get("/{account_id}", response_model=TelegramAccountResponse)
async def get_telegram_account(
    account_id: int,
    current_user: User = Depends(get_current_user),
    service: TelegramService = Depends(get_telegram_account_service),
) -> TelegramAccountResponse:
    try:
        return await service.get_account(current_user.id, account_id)
    except TelegramAccountServiceError as error:
        raise_service_error(error)


@router.post("/{account_id}/confirm", response_model=TelegramAccountResponse)
async def confirm_telegram_account(
    account_id: int,
    payload: TelegramAccountConfirmRequest,
    current_user: User = Depends(get_current_user),
    service: TelegramService = Depends(get_telegram_account_service),
) -> TelegramAccountResponse:
    try:
        return await service.confirm_account(
            current_user.id,
            account_id,
            payload.code,
            payload.password,
        )
    except TelegramAccountServiceError as error:
        raise_service_error(error)


@router.delete("/{account_id}", response_model=TelegramAccountDeleteResponse)
async def delete_telegram_account(
    account_id: int,
    current_user: User = Depends(get_current_user),
    service: TelegramService = Depends(get_telegram_account_service),
) -> TelegramAccountDeleteResponse:
    try:
        return await service.delete_account(current_user.id, account_id)
    except TelegramAccountServiceError as error:
        raise_service_error(error)
