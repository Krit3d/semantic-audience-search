import uuid
from pathlib import Path
from urllib.parse import quote

import aiofiles
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from src.api.admin_session_schemas import (
    AdminSessionAssignProxiesRequest,
    AdminSessionAssignProxiesResponse,
    AdminSessionBulkCreateRequest,
    AdminSessionBulkCreateResponse,
    AdminSessionConfirmRequest,
    AdminSessionHeartbeatRequest,
    AdminSessionImportResponse,
    AdminSessionMoveRequest,
    AdminSessionMutationResponse,
    AdminSessionResponse,
    AdminSessionUploadMetadata,
)
from src.api.services.admin_session_auth import AdminSessionAuthService
from src.api.services.admin_session_files import MAX_CONFIG_BYTES, MAX_SESSION_BYTES
from src.api.services.admin_session_pool import AdminSessionError
from src.api.services.telegram_accounts import TelegramAccountService, TelegramAccountServiceError
from src.api.telegram_schemas import (
    TelegramAccountBulkRequest,
    TelegramAccountBulkResponse,
    TelegramAccountConfirmRequest,
    TelegramAccountCreateRequest,
    TelegramAccountDeleteResponse,
    TelegramAccountResponse,
    TelegramProxyImportRequest,
    TelegramProxyImportResponse,
    TelegramProxyPoolResponse,
)
from src.config.config import MEDIA_DIR, Settings
from src.db.database import Database

app = FastAPI(title="Media Bridge")

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm"}
ALLOWED_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS | {".pdf"}
MAX_UPLOAD_SIZE = 20 * 1024 * 1024


class TelegramBridgeCreateRequest(TelegramAccountCreateRequest):
    user_id: int = Field(strict=True, gt=0)


class TelegramBridgeConfirmRequest(TelegramAccountConfirmRequest):
    user_id: int = Field(strict=True, gt=0)


class TelegramBridgeBulkRequest(TelegramAccountBulkRequest):
    user_id: int = Field(strict=True, gt=0)


def _detect_media_type(extension: str, content_type: str | None) -> str:
    if extension in IMAGE_EXTENSIONS or (content_type or "").startswith("image/"):
        return "image"
    if extension in VIDEO_EXTENSIONS or (content_type or "").startswith("video/"):
        return "video"
    return "document"


def _check_secret(request: Request, settings: Settings) -> None:
    if not settings.media_bridge_secret or request.headers.get("X-Bridge-Secret") != settings.media_bridge_secret:
        raise HTTPException(status_code=403, detail="Forbidden")


def _telegram_service(request: Request) -> TelegramAccountService:
    settings = Settings()  # type: ignore[call-arg]
    _check_secret(request, settings)
    service = getattr(request.app.state, "telegram_account_service", None)
    if service is None:
        service = TelegramAccountService(Database(settings.db_url), settings)
        request.app.state.telegram_account_service = service
    return service


@app.exception_handler(TelegramAccountServiceError)
async def telegram_service_error_handler(_: Request, error: TelegramAccountServiceError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        content={"detail": {"code": error.code, "message": error.message, "field": error.field}},
    )


class SessionRegisterRequest(BaseModel):
    admin_id: int = Field(strict=True, gt=0)


class SessionMoveRequest(AdminSessionMoveRequest):
    admin_id: int = Field(strict=True, gt=0)


class SessionEnabledRequest(BaseModel):
    enabled: bool = Field(strict=True)
    admin_id: int = Field(strict=True, gt=0)


class SessionBulkCreateRequest(AdminSessionBulkCreateRequest):
    admin_id: int = Field(strict=True, gt=0)


class SessionAssignProxiesRequest(AdminSessionAssignProxiesRequest):
    admin_id: int = Field(strict=True, gt=0)


class SessionConfirmRequest(AdminSessionConfirmRequest):
    admin_id: int = Field(strict=True, gt=0)


def _session_pool_service(request: Request) -> AdminSessionAuthService:
    settings = Settings()  # type: ignore[call-arg]
    _check_secret(request, settings)
    service = getattr(request.app.state, "admin_session_file_service", None)
    if service is None:
        service = AdminSessionAuthService(Database(settings.db_url), settings)
        request.app.state.admin_session_file_service = service
    return service


def _idempotency_key(value: str = Header(alias="Idempotency-Key")) -> str:
    normalized = value.strip()
    if not 8 <= len(normalized) <= 100:
        raise HTTPException(status_code=400, detail={"code": "invalid_idempotency_key", "message": "Invalid Idempotency-Key"})
    return normalized


@app.exception_handler(AdminSessionError)
async def admin_session_error_handler(_: Request, error: AdminSessionError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        content={"detail": {"code": error.code, "message": error.message}},
    )


def _valid_signature(content: bytes, extension: str) -> bool:
    if extension in {".jpg", ".jpeg"}:
        return content.startswith(b"\xff\xd8\xff")
    if extension == ".png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if extension == ".gif":
        return content.startswith((b"GIF87a", b"GIF89a"))
    if extension == ".webp":
        return len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP"
    if extension == ".pdf":
        return content.startswith(b"%PDF-")
    if extension in {".mp4", ".mov", ".avi"}:
        return len(content) >= 12 and (content[4:8] == b"ftyp" or content[:4] == b"RIFF")
    if extension == ".webm":
        return content.startswith(b"\x1aE\xdf\xa3")
    if extension == ".mkv":
        return content.startswith(b"\x1aE\xdf\xa3")
    return False


@app.post("/upload")
async def upload(request: Request, file: UploadFile = File(...)) -> dict:
    settings = Settings()  # type: ignore[call-arg]
    _check_secret(request, settings)
    original_filename = file.filename or "file"
    extension = Path(original_filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=415, detail="Unsupported file type")
    safe_name = Path(original_filename.replace("\\", "/")).name
    if not safe_name or safe_name in {".", ".."}:
        raise HTTPException(status_code=400, detail="Invalid filename")
    unique_name = f"{uuid.uuid4().hex}_{safe_name}"
    media_type = _detect_media_type(extension, file.content_type)
    destination = MEDIA_DIR / unique_name
    content = await file.read(MAX_UPLOAD_SIZE + 1)
    if len(content) > MAX_UPLOAD_SIZE:
        raise HTTPException(status_code=413, detail="File too large")
    if not _valid_signature(content[:16], extension):
        raise HTTPException(status_code=415, detail="File content does not match its extension")
    destination.parent.mkdir(parents=True, exist_ok=True)
    async with aiofiles.open(destination, "wb") as buffer:
        await buffer.write(content)
    return {"url": f"/media/{quote(unique_name)}", "name": safe_name, "type": media_type}


@app.get("/media/{filename}")
async def get_media(filename: str) -> FileResponse:
    root = MEDIA_DIR.resolve()
    path = (root / filename).resolve()
    if not path.is_relative_to(root):
        raise HTTPException(status_code=404, detail="File not found")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path)


@app.get("/internal/telegram-accounts", response_model=list[TelegramAccountResponse])
async def bridge_list_telegram_accounts(
    request: Request,
    user_id: int = Query(gt=0),
) -> list[TelegramAccountResponse]:
    return await _telegram_service(request).list_accounts(user_id)


@app.post("/internal/telegram-accounts", response_model=TelegramAccountResponse)
async def bridge_add_telegram_account(
    payload: TelegramBridgeCreateRequest,
    request: Request,
) -> TelegramAccountResponse:
    return await _telegram_service(request).add_account(payload.user_id, payload.phone, payload.brand_id)


@app.post("/internal/telegram-accounts/bulk", response_model=TelegramAccountBulkResponse)
async def bridge_bulk_add_telegram_accounts(
    payload: TelegramBridgeBulkRequest,
    request: Request,
) -> TelegramAccountBulkResponse:
    return await _telegram_service(request).add_accounts(payload.user_id, payload.content, payload.brand_id)


@app.get("/internal/telegram-accounts/proxy-pool", response_model=TelegramProxyPoolResponse)
async def bridge_telegram_proxy_pool(request: Request) -> TelegramProxyPoolResponse:
    return await _telegram_service(request).proxy_pool()


@app.post("/internal/telegram-accounts/proxy-pool/import", response_model=TelegramProxyImportResponse)
async def bridge_import_telegram_proxies(
    payload: TelegramProxyImportRequest,
    request: Request,
) -> TelegramProxyImportResponse:
    return await _telegram_service(request).import_proxies(payload.content)


@app.get("/internal/telegram-accounts/{account_id}", response_model=TelegramAccountResponse)
async def bridge_get_telegram_account(
    account_id: int,
    request: Request,
    user_id: int = Query(gt=0),
) -> TelegramAccountResponse:
    return await _telegram_service(request).get_account(user_id, account_id)


@app.post("/internal/telegram-accounts/{account_id}/confirm", response_model=TelegramAccountResponse)
async def bridge_confirm_telegram_account(
    account_id: int,
    payload: TelegramBridgeConfirmRequest,
    request: Request,
) -> TelegramAccountResponse:
    return await _telegram_service(request).confirm_account(
        payload.user_id,
        account_id,
        payload.code,
        payload.password,
    )


@app.delete("/internal/telegram-accounts/{account_id}", response_model=TelegramAccountDeleteResponse)
async def bridge_delete_telegram_account(
    account_id: int,
    request: Request,
    user_id: int = Query(gt=0),
) -> TelegramAccountDeleteResponse:
    return await _telegram_service(request).delete_account(user_id, account_id)


@app.post("/internal/session-pool/register-existing", response_model=AdminSessionImportResponse)
async def bridge_register_sessions(payload: SessionRegisterRequest, request: Request) -> AdminSessionImportResponse:
    return await _session_pool_service(request).register_existing(payload.admin_id)


@app.post("/internal/session-pool/upload", response_model=AdminSessionMutationResponse)
async def bridge_upload_session(
    request: Request,
    session_file: UploadFile = File(...),
    config_file: UploadFile = File(...),
    metadata: str = Form(...),
    admin_id: int = Form(...),
    key: str = Depends(_idempotency_key),
) -> AdminSessionMutationResponse:
    parsed = AdminSessionUploadMetadata.model_validate_json(metadata)
    session_content = await session_file.read(MAX_SESSION_BYTES + 1)
    config_content = await config_file.read(MAX_CONFIG_BYTES + 1)
    if len(session_content) > MAX_SESSION_BYTES or len(config_content) > MAX_CONFIG_BYTES:
        raise HTTPException(status_code=413, detail={"code": "file_too_large", "message": "File too large"})
    return await _session_pool_service(request).upload(
        metadata={**parsed.model_dump(), "admin_id": admin_id},
        session_content=session_content,
        config_content=config_content,
        admin_id=admin_id,
        key=key,
    )


@app.post("/internal/session-pool/{session_id}/move", response_model=AdminSessionMutationResponse)
async def bridge_move_session(
    session_id: int,
    payload: SessionMoveRequest,
    request: Request,
    key: str = Depends(_idempotency_key),
) -> AdminSessionMutationResponse:
    return await _session_pool_service(request).move(
        session_id,
        payload.destination,
        payload.admin_id,
        key,
    )


@app.post("/internal/session-pool/{session_id}/enabled", response_model=AdminSessionMutationResponse)
async def bridge_set_session_enabled(
    session_id: int,
    payload: SessionEnabledRequest,
    request: Request,
    key: str = Depends(_idempotency_key),
) -> AdminSessionMutationResponse:
    return await _session_pool_service(request).set_enabled(
        session_id,
        payload.enabled,
        payload.admin_id,
        key,
    )


@app.post("/internal/session-pool/heartbeat", response_model=AdminSessionResponse)
async def bridge_session_heartbeat(
    payload: AdminSessionHeartbeatRequest,
    request: Request,
) -> AdminSessionResponse:
    return await _session_pool_service(request).heartbeat(payload.model_dump())


@app.post("/internal/session-pool/assign-proxies", response_model=AdminSessionAssignProxiesResponse)
async def bridge_assign_proxies(payload: SessionAssignProxiesRequest, request: Request) -> AdminSessionAssignProxiesResponse:
    return await _session_pool_service(request).assign_proxies(payload.session_ids, payload.admin_id)


@app.post("/internal/session-pool/bulk", response_model=AdminSessionBulkCreateResponse)
async def bridge_bulk_create_sessions(payload: SessionBulkCreateRequest, request: Request) -> AdminSessionBulkCreateResponse:
    return await _session_pool_service(request).bulk_create(payload.phones, payload.location, payload.admin_id)


@app.post("/internal/session-pool/{session_id}/request-code", response_model=AdminSessionResponse)
async def bridge_request_session_code(
    session_id: int,
    payload: SessionRegisterRequest,
    request: Request,
) -> AdminSessionResponse:
    return await _session_pool_service(request).request_new_code(session_id)


@app.post("/internal/session-pool/{session_id}/confirm", response_model=AdminSessionMutationResponse)
async def bridge_confirm_session(
    session_id: int,
    payload: SessionConfirmRequest,
    request: Request,
) -> AdminSessionMutationResponse:
    return await _session_pool_service(request).confirm(session_id, payload.code, payload.password)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8090)
