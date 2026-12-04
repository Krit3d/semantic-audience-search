from fastapi import APIRouter

from src.api.routers.admin import proxies, session_pool

router = APIRouter(prefix="/admin")
router.include_router(session_pool.router)
router.include_router(proxies.router)
