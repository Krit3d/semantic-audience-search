import uuid
from pathlib import Path
from urllib.parse import quote

import aiofiles
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import Field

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


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8090)
