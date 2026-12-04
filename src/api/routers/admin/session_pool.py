from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile

from src.api.admin_session_schemas import (
    AdminSessionAssignProxiesRequest,
    AdminSessionAssignProxiesResponse,
    AdminSessionBulkCreateRequest,
    AdminSessionBulkCreateResponse,
    AdminSessionConfirmRequest,
    AdminSessionEnabledRequest,
    AdminSessionImportResponse,
    AdminSessionListResponse,
    AdminSessionMoveRequest,
    AdminSessionMutationResponse,
    AdminSessionResponse,
    AdminSessionUploadMetadata,
)
from src.api.dependencies import get_db, require_admin
from src.api.services.admin_session_pool import AdminSessionError, AdminSessionPoolService
from src.api.services.admin_session_files import MAX_CONFIG_BYTES, MAX_SESSION_BYTES
from src.db.database import Database
from src.db.models import User

router = APIRouter(prefix="/telegram-sessions", tags=["Admin Telegram Session Pool"])


def get_session_pool_service(request: Request, db: Database = Depends(get_db)) -> AdminSessionPoolService:
    return AdminSessionPoolService(db, request.app.state.settings)


def idempotency_key(value: str = Header(alias="Idempotency-Key")) -> str:
    normalized = value.strip()
    if not 8 <= len(normalized) <= 100:
        raise HTTPException(status_code=400, detail={"code": "invalid_idempotency_key", "message": "Idempotency-Key должен содержать от 8 до 100 символов"})
    return normalized


def raise_service_error(error: AdminSessionError) -> None:
    raise HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": error.message},
    ) from None


@router.get("", response_model=AdminSessionListResponse)
async def list_sessions(
    _: User = Depends(require_admin),
    service: AdminSessionPoolService = Depends(get_session_pool_service),
) -> AdminSessionListResponse:
    return await service.list()


@router.post("/register-existing", response_model=AdminSessionImportResponse)
async def register_existing_sessions(
    current_user: User = Depends(require_admin),
    service: AdminSessionPoolService = Depends(get_session_pool_service),
) -> AdminSessionImportResponse:
    try:
        return await service.register_existing(current_user.id)
    except AdminSessionError as error:
        raise_service_error(error)


@router.post("/upload", response_model=AdminSessionMutationResponse)
async def upload_session(
    session_file: UploadFile = File(...),
    config_file: UploadFile = File(...),
    alias: str = Form(...),
    phone: str = Form(...),
    location: str = Form("pool"),
    proxy_url: str | None = Form(None),
    current_user: User = Depends(require_admin),
    service: AdminSessionPoolService = Depends(get_session_pool_service),
    key: str = Depends(idempotency_key),
) -> AdminSessionMutationResponse:
    metadata = AdminSessionUploadMetadata(
        alias=alias,
        phone=phone,
        location=location,
        proxy_url=proxy_url,
    )
    session_content = await session_file.read(MAX_SESSION_BYTES + 1)
    config_content = await config_file.read(MAX_CONFIG_BYTES + 1)
    if len(session_content) > MAX_SESSION_BYTES or len(config_content) > MAX_CONFIG_BYTES:
        raise HTTPException(status_code=413, detail={"code": "file_too_large", "message": "Превышен допустимый размер файла"})
    try:
        return await service.upload(
            metadata=metadata.model_dump(),
            session_content=session_content,
            session_filename=session_file.filename or "upload.session",
            config_content=config_content,
            config_filename=config_file.filename or "upload.json",
            admin_id=current_user.id,
            key=key,
        )
    except AdminSessionError as error:
        raise_service_error(error)


@router.post("/assign-proxies", response_model=AdminSessionAssignProxiesResponse)
async def assign_proxies(
    payload: AdminSessionAssignProxiesRequest,
    current_user: User = Depends(require_admin),
    service: AdminSessionPoolService = Depends(get_session_pool_service),
) -> AdminSessionAssignProxiesResponse:
    try:
        return await service.assign_proxies(payload.session_ids, current_user.id)
    except AdminSessionError as error:
        raise_service_error(error)


@router.post("/bulk", response_model=AdminSessionBulkCreateResponse)
async def bulk_create_sessions(
    payload: AdminSessionBulkCreateRequest,
    current_user: User = Depends(require_admin),
    service: AdminSessionPoolService = Depends(get_session_pool_service),
) -> AdminSessionBulkCreateResponse:
    try:
        return await service.bulk_create(payload.phones, payload.location, current_user.id, payload.concurrency)
    except AdminSessionError as error:
        raise_service_error(error)


@router.post("/{session_id}/confirm", response_model=AdminSessionMutationResponse)
async def confirm_session(
    session_id: int,
    payload: AdminSessionConfirmRequest,
    current_user: User = Depends(require_admin),
    service: AdminSessionPoolService = Depends(get_session_pool_service),
) -> AdminSessionMutationResponse:
    try:
        return await service.confirm(session_id, payload.code, payload.password, current_user.id)
    except AdminSessionError as error:
        raise_service_error(error)


@router.post("/{session_id}/request-code", response_model=AdminSessionResponse)
async def request_session_code(
    session_id: int,
    current_user: User = Depends(require_admin),
    service: AdminSessionPoolService = Depends(get_session_pool_service),
) -> AdminSessionResponse:
    try:
        return await service.request_new_code(session_id, current_user.id)
    except AdminSessionError as error:
        raise_service_error(error)


@router.post("/{session_id}/move", response_model=AdminSessionMutationResponse)
async def move_session(
    session_id: int,
    payload: AdminSessionMoveRequest,
    current_user: User = Depends(require_admin),
    service: AdminSessionPoolService = Depends(get_session_pool_service),
    key: str = Depends(idempotency_key),
) -> AdminSessionMutationResponse:
    try:
        return await service.move(session_id, payload.destination, current_user.id, key)
    except AdminSessionError as error:
        raise_service_error(error)


@router.post("/{session_id}/enabled", response_model=AdminSessionMutationResponse)
async def set_session_enabled(
    session_id: int,
    payload: AdminSessionEnabledRequest,
    current_user: User = Depends(require_admin),
    service: AdminSessionPoolService = Depends(get_session_pool_service),
    key: str = Depends(idempotency_key),
) -> AdminSessionMutationResponse:
    try:
        return await service.set_enabled(session_id, payload.enabled, current_user.id, key)
    except AdminSessionError as error:
        raise_service_error(error)
