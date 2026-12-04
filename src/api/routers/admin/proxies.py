from fastapi import APIRouter, Depends, HTTPException, Request

from src.api.admin_session_schemas import AdminProxyImportRequest, AdminProxyImportResponse, AdminProxyListResponse
from src.api.dependencies import get_db, require_admin
from src.api.services.admin_session_pool import AdminProxyService, AdminSessionError
from src.db.database import Database
from src.db.models import User

router = APIRouter(prefix="/telegram-proxies", tags=["Admin Telegram Proxy Pool"])


def get_proxy_service(request: Request, db: Database = Depends(get_db)) -> AdminProxyService:
    return AdminProxyService(db, request.app.state.settings)


@router.get("", response_model=AdminProxyListResponse)
async def list_proxies(
    _: User = Depends(require_admin),
    service: AdminProxyService = Depends(get_proxy_service),
) -> AdminProxyListResponse:
    return await service.list()


@router.post("/import", response_model=AdminProxyImportResponse)
async def import_proxies(
    payload: AdminProxyImportRequest,
    _: User = Depends(require_admin),
    service: AdminProxyService = Depends(get_proxy_service),
) -> AdminProxyImportResponse:
    try:
        return await service.import_proxies(payload.content)
    except AdminSessionError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": error.message},
        ) from None
